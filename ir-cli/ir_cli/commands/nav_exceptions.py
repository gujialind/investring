"""取价例外管理命令组（#1198）：产品级非披露日例外的登记、确认、驳回与撤销。"""
from typing import Optional

import typer

from ir_cli.client import APIClient
from ir_cli.output import success
from ir_cli.utils import SUMMARY_FIELDS, build_body, resolve_body, run_list

app = typer.Typer(no_args_is_help=True)


@app.command("list")
def list_exceptions(
    status: Optional[str] = typer.Option(
        None, "--status",
        help="状态过滤: candidate / confirmed / rejected / revoked",
    ),
    product_code: Optional[str] = typer.Option(None, "--product-code", help="产品代码"),
    market: Optional[str] = typer.Option(None, "--market", help="市场类型"),
    page: int = typer.Option(1, "--page", help="页码"),
    page_size: int = typer.Option(20, "--page-size", help="每页大小"),
    all_pages: bool = typer.Option(False, "--all", help="自动翻页获取全部记录"),
    fields: Optional[str] = typer.Option(None, "--fields", help="仅输出指定字段(逗号分隔)"),
    full: bool = typer.Option(False, "--full", help="输出全字段(默认摘要字段)"),
):
    """获取取价例外列表（按名义取价日降序）"""
    client = APIClient.from_config()
    params = build_body(status=status, product_code=product_code, market=market)
    run_list(
        client, "/api/nav-exceptions", params, page=page, page_size=page_size,
        all_pages=all_pages, fields=fields, full=full,
        default_fields=SUMMARY_FIELDS["nav_exception"],
    )


@app.command("discover")
def discover_exceptions(
    portfolio_code: Optional[str] = typer.Option(
        None, "--portfolio-code", help="组合代码(必填)",
    ),
    target_date: Optional[str] = typer.Option(
        None, "--target-date", help="目标快照日 YYYY-MM-DD(必填)",
    ),
    recheck_upstream: bool = typer.Option(
        False, "--recheck-upstream",
        help="对每条明细补一次上游复查（外部请求，慢）",
    ),
    json_body: Optional[str] = typer.Option(
        None, "--json", help="完整 JSON 请求体，优先于逐项参数",
    ),
):
    """显式扫描候选例外并幂等登记（不确认、不生效）

    \b
    示例:
      ir nav-exception discover --portfolio-code PORT005 --target-date 2026-12-28
    """
    client = APIClient.from_config()
    body = resolve_body(
        json_body,
        required=("portfolio_code", "target_date"),
        portfolio_code=portfolio_code,
        target_date=target_date,
        recheck_upstream=recheck_upstream,
    )
    result = client.post("/api/nav-exceptions/discover", json_data=body)
    success(data=result["data"])


@app.command("create")
def create_exception(
    product_code: Optional[str] = typer.Option(None, "--product-code", help="产品代码(必填)"),
    market: Optional[str] = typer.Option(None, "--market", help="市场类型(必填)"),
    price_date: Optional[str] = typer.Option(
        None, "--price-date", help="名义取价日 YYYY-MM-DD(必填)",
    ),
    reason: Optional[str] = typer.Option(
        None, "--reason", help="依据：基金合同 / 管理人公告(必填)",
    ),
    source_ref: Optional[str] = typer.Option(
        None, "--source-ref", help="依据出处（公告链接等）",
    ),
    json_body: Optional[str] = typer.Option(
        None, "--json", help="完整 JSON 请求体，优先于逐项参数",
    ),
):
    """人工登记产品级非披露日例外（登记即生效）

    \b
    示例:
      ir nav-exception create --product-code 007204.OF --market CN_OTC --price-date 2026-12-25 --reason "基金合同非披露日（银华公告 2026-12-22）"
    """
    client = APIClient.from_config()
    body = resolve_body(
        json_body,
        required=("product_code", "market", "price_date", "reason"),
        product_code=product_code,
        market=market,
        price_date=price_date,
        reason=reason,
        source_ref=source_ref,
    )
    result = client.post("/api/nav-exceptions", json_data=body)
    success(data=result["data"])


@app.command("confirm")
def confirm_exception(
    exception_id: int = typer.Argument(..., help="例外 ID"),
    reason: Optional[str] = typer.Option(None, "--reason", help="依据(必填)"),
    source_ref: Optional[str] = typer.Option(
        None, "--source-ref", help="依据出处；不传则保留原值",
    ),
    json_body: Optional[str] = typer.Option(
        None, "--json", help="完整 JSON 请求体，优先于逐项参数",
    ),
):
    """确认例外生效（候选确认，或已驳回 / 已撤销的重新登记）"""
    client = APIClient.from_config()
    body = resolve_body(
        json_body, required=("reason",), reason=reason, source_ref=source_ref,
    )
    result = client.post(f"/api/nav-exceptions/{exception_id}/confirm", json_data=body)
    success(data=result["data"])


@app.command("reject")
def reject_exception(exception_id: int = typer.Argument(..., help="例外 ID")):
    """驳回候选例外（判为数据源问题，不沿用）"""
    client = APIClient.from_config()
    result = client.post(f"/api/nav-exceptions/{exception_id}/reject")
    success(data=result["data"])


@app.command("revoke")
def revoke_exception(exception_id: int = typer.Argument(..., help="例外 ID")):
    """撤销已确认例外（撤销后需重算受影响快照才回到严格取价）"""
    client = APIClient.from_config()
    result = client.post(f"/api/nav-exceptions/{exception_id}/revoke")
    success(data=result["data"])
