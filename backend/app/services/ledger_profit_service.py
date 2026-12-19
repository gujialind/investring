"""台账稀疏估值按原子段串联，不伪造逐日净值。"""
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from app.models.ledger_entry import LedgerEntry
from app.models.ledger_flow import LedgerFlow
from app.models.portfolio import Portfolio
from app.services.exceptions import BusinessError, NotFoundError
from app.utils.quantize import quantize_amount, quantize_nav

ANNUALIZATION_MIN_DAYS = 90


def _get_portfolio(db: Session, code: str) -> Portfolio:
    portfolio = db.query(Portfolio).filter(Portfolio.code == code).first()
    if not portfolio:
        raise NotFoundError("NOT_FOUND", f"组合 {code} 不存在")
    return portfolio


def _signed_flow(flow: LedgerFlow) -> Decimal:
    amount = Decimal(str(flow.amount))
    return amount if flow.direction == "inflow" else -amount


def _value_at(entries: Sequence[LedgerEntry], as_of: date) -> Decimal:
    """每平台 ≤as_of 最近估值之和；不要求输入有序。"""
    latest = {}
    for entry in entries:
        previous = latest.get(entry.platform_code)
        if entry.value_date <= as_of and (previous is None or entry.value_date > previous.value_date):
            latest[entry.platform_code] = entry
    return sum((Decimal(str(entry.market_value)) for entry in latest.values()), Decimal("0"))


def _totals_from_rows(
    code: str, status: str, entries: Sequence[LedgerEntry], flows: Sequence[LedgerFlow],
    as_of_date: Optional[date] = None,
) -> dict:
    """上限只限制可选估值，实际截止日为 D；无估值不消费孤立流水。"""
    dates = [entry.value_date for entry in entries
             if as_of_date is None or entry.value_date <= as_of_date]
    D = max(dates) if dates and status != "draft" else None
    result = {
        "portfolio_code": code, "as_of_date": D,
        "total_value": None, "net_inflow": None, "total_profit": None, "warnings": [],
    }
    if status == "draft":
        return result
    total_value = quantize_nav(_value_at(entries, D)) if D is not None else Decimal("0")
    net = quantize_amount(sum((_signed_flow(flow) for flow in flows if flow.flow_date <= D),
                              Decimal("0"))) if D is not None else Decimal("0")
    result.update(total_value=float(total_value), net_inflow=float(net),
                  total_profit=float(quantize_nav(total_value - net)))
    if net < 0:
        result["warnings"].append("累计撤资已超过累计注资，收益基数异常，请核对进出记录")
    return result


def compute_ledger_totals(db: Session, code: str, as_of_date: Optional[date] = None) -> dict:
    """收益 = 最后估值日市值 − 截止该日净入金；显式日期仅为上限。"""
    portfolio = _get_portfolio(db, code)
    if portfolio.kind != "ledger":
        raise BusinessError(
            "PORTFOLIO_KIND_NOT_ALLOWED",
            f"组合 {code} 非平台市值台账型，不支持台账收益查询",
            details={"portfolio_code": code, "kind": portfolio.kind},
        )
    entries = db.query(LedgerEntry).filter(LedgerEntry.portfolio_code == code).all()
    flows = db.query(LedgerFlow).filter(LedgerFlow.portfolio_code == code).all()
    return _totals_from_rows(code, portfolio.status, entries, flows, as_of_date)


def compute_ledger_totals_batch(
    db: Session, codes: List[str], as_of_date: Optional[date] = None,
) -> dict:
    """固定三条查询（status/entries/flows），每组合各自最后估值日，同源但不循环标量入口。"""
    if not codes:
        return {}
    statuses = dict(db.query(Portfolio.code, Portfolio.status).filter(Portfolio.code.in_(codes)).all())
    entries = db.query(LedgerEntry).filter(LedgerEntry.portfolio_code.in_(codes)).all()
    flows = db.query(LedgerFlow).filter(LedgerFlow.portfolio_code.in_(codes)).all()
    entries_by_code = defaultdict(list)
    flows_by_code = defaultdict(list)
    for entry in entries:
        entries_by_code[entry.portfolio_code].append(entry)
    for flow in flows:
        flows_by_code[flow.portfolio_code].append(flow)
    return {
        code: _totals_from_rows(code, statuses.get(code, "draft"), entries_by_code[code],
                                flows_by_code[code], as_of_date)
        for code in codes
    }


def _dietz_return(
    start: date, end: date, bmv: Decimal, emv: Decimal, flows: Sequence[LedgerFlow],
) -> Tuple[Optional[Decimal], Optional[str]]:
    """纯单段计算，返回未量化的小数收益率；同日净流先合并。配对校验由调用方负责。"""
    T = (end - start).days
    if T <= 0 or bmv <= 0:
        return None, "invalid_base"
    daily_flows = defaultdict(lambda: Decimal("0"))
    for flow in flows:
        if start < flow.flow_date <= end:
            daily_flows[flow.flow_date] += _signed_flow(flow)
    cf_total = sum(daily_flows.values(), Decimal("0"))
    weighted = sum((Decimal((end - when).days) / Decimal(T) * cf
                    for when, cf in daily_flows.items()), Decimal("0"))
    denom = bmv + weighted
    if denom <= 0:
        return None, "invalid_base"
    return (emv - bmv - cf_total) / denom, None


def ledger_entry_returns(
    entries: Sequence[LedgerEntry], flows: Sequence[LedgerFlow],
) -> dict:
    """每行与严格更早的同平台估值比较；现金优先不适用，历史流水必须真实同日配对。"""
    entries_by_platform = defaultdict(list)
    flows_by_platform = defaultdict(list)
    valuation_keys = {(entry.platform_code, entry.value_date) for entry in entries}
    for entry in entries:
        entries_by_platform[entry.platform_code].append(entry)
    for flow in flows:
        flows_by_platform[flow.platform_code].append(flow)
    result = {}
    for platform, rows in entries_by_platform.items():
        previous = None
        for entry in sorted(rows, key=lambda row: row.value_date):
            value = None
            prev_date = previous.value_date if previous is not None else None
            if entry.asset_kind == "cash":
                reason = "not_applicable"
            elif previous is None:
                reason = "first_record"
            else:
                segment_flows = [flow for flow in flows_by_platform[platform]
                                 if prev_date < flow.flow_date <= entry.value_date]
                if any((flow.platform_code, flow.flow_date) not in valuation_keys for flow in segment_flows):
                    reason = "missing_valuation"
                else:
                    rate, reason = _dietz_return(prev_date, entry.value_date,
                                                Decimal(str(previous.market_value)),
                                                Decimal(str(entry.market_value)), segment_flows)
                    if rate is not None:
                        value = float(quantize_nav(rate * 100))
            result[entry.id] = {
                "prev_return": value, "prev_value_date": prev_date, "prev_return_reason": reason,
            }
            previous = entry
    return result


def ledger_chained_return(
    entries: Sequence[LedgerEntry], flows: Sequence[LedgerFlow],
) -> Tuple[Optional[float], Optional[str]]:
    """所有估值日形成原子链；稀疏无流可桥接，未配对流水/无效基数使整条链失效。"""
    dates = sorted({entry.value_date for entry in entries})
    if len(dates) < 2:
        return None, "insufficient_history"
    valuation_keys = {(entry.platform_code, entry.value_date) for entry in entries}
    # 首估值日及以前为期初投入，末估值日以后的流尚无终值，均不参与链式收益。
    segment_flows = [flow for flow in flows if dates[0] < flow.flow_date <= dates[-1]]
    if any((flow.platform_code, flow.flow_date) not in valuation_keys for flow in segment_flows):
        return None, "missing_valuation"
    entries_by_date = defaultdict(list)
    flows_by_date = defaultdict(list)
    for entry in entries:
        entries_by_date[entry.value_date].append(entry)
    for flow in segment_flows:
        flows_by_date[flow.flow_date].append(flow)
    latest = {}
    growth = Decimal("1")
    bmv = Decimal("0")
    for index, end in enumerate(dates):
        for entry in entries_by_date[end]:
            latest[entry.platform_code] = Decimal(str(entry.market_value))
        emv = sum(latest.values(), Decimal("0"))
        if index:
            # 通过配对校验的段内流必在估值日，原子段只含 end 当日流水。
            rate, reason = _dietz_return(dates[index - 1], end, bmv, emv, flows_by_date[end])
            if reason:
                return None, reason
            growth *= 1 + rate
        bmv = emv
    return float(quantize_nav((growth - 1) * 100)), None


def ledger_xirr_flows(
    ledger_flow_rows: Sequence[LedgerFlow], end_date: date, end_value: float | Decimal,
) -> List[Tuple[date, float]]:
    """台账 XIRR 流，仅消费 ≤最后估值日的本金，正期末值追加为正流。"""
    flows = [
        (row.flow_date, -float(row.amount) if row.direction == "inflow" else float(row.amount))
        for row in ledger_flow_rows if row.flow_date <= end_date
    ]
    if end_value > 0:
        flows.append((end_date, float(end_value)))
    return flows


def compute_ledger_performance(db: Session, code: str) -> dict:
    """台账原子链式收益与 MWR；净值型/六窗口指标不伪算。"""
    from app.services.performance_service import _xirr

    portfolio = _get_portfolio(db, code)
    result = {
        "portfolio_code": code, "as_of_date": None, "twr_chained_reason": "insufficient_history",
        "twr": None, "twr_chained": None, "annualized_twr": None,
        "mwr": None, "initial_nav": None, "current_nav": None, "holding_days": None,
        "return_1m": None, "return_3m": None, "return_6m": None,
        "return_ytd": None, "return_1y": None, "return_3y": None,
        "max_drawdown": None, "max_drawdown_peak_date": None, "max_drawdown_trough_date": None,
        "annualized_volatility": None, "cash_flow_count": 0,
        "nav_series_consistent": None, "annualization_reliable": False,
    }
    if portfolio.status == "draft":
        return result
    entries = db.query(LedgerEntry).filter(LedgerEntry.portfolio_code == code).all()
    flows = db.query(LedgerFlow).filter(LedgerFlow.portfolio_code == code).all()
    if not entries:
        return result
    D = max(entry.value_date for entry in entries)
    flows = [flow for flow in flows if flow.flow_date <= D]
    holding_days = (D - min(entry.value_date for entry in entries)).days
    result.update(as_of_date=D, cash_flow_count=len(flows), holding_days=holding_days,
                  annualization_reliable=holding_days >= ANNUALIZATION_MIN_DAYS)
    result["twr_chained"], result["twr_chained_reason"] = ledger_chained_return(entries, flows)
    end_value = _value_at(entries, D)
    if flows and end_value > 0:
        rate = _xirr(ledger_xirr_flows(flows, D, end_value))
        if rate is not None:
            result["mwr"] = float(quantize_nav(Decimal(str(rate)) * 100))
    return result
