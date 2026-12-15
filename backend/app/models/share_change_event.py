from sqlalchemy import Column, String, Text, Numeric, Date, DateTime, Integer, ForeignKey, ForeignKeyConstraint, UniqueConstraint, case, func
from sqlalchemy.ext.hybrid import hybrid_property
from app.models.base import Base


class ShareChangeEvent(Base):
    __tablename__ = "share_change_event"

    id = Column(Integer, primary_key=True, autoincrement=True)
    portfolio_code = Column(String(20), ForeignKey("portfolio.code"), nullable=False)
    product_code = Column(String(20), nullable=False)
    market = Column(String(20), nullable=False)
    event_type = Column(String(30), nullable=False)
    ex_date = Column(Date, nullable=False)
    entitlement_date = Column(Date, nullable=False)
    cash_pay_date = Column(Date, nullable=True)
    share_confirm_date = Column(Date, nullable=True)
    platform_code = Column(String(20), ForeignKey("platform.code"), nullable=True)
    parent_event_id = Column(Integer, ForeignKey("share_change_event.id"), nullable=True)
    event_source = Column(String(20), nullable=False)
    entitlement_shares = Column(Numeric(15, 2))
    shares_before = Column(Numeric(15, 2))
    shares_change = Column(Numeric(15, 2))
    shares_after = Column(Numeric(15, 2))
    ratio = Column(Numeric(10, 4))
    div_cash = Column(Numeric(10, 4))
    reinvest_nav = Column(Numeric(10, 4))
    cash_change = Column(Numeric(15, 4))
    cash_product_code = Column(String(20))
    status = Column(String(20), default="pending")
    # #997：仅顶层事件写 key；平台子事件、cancelled 与显式放行为 NULL。
    dedupe_key = Column(String(64), nullable=True)
    tushare_event_id = Column(String(50))
    notes = Column(Text)
    created_at = Column(DateTime, server_default=func.now())
    confirmed_at = Column(DateTime)

    @hybrid_property
    def cash_effective_date(self):
        if self.event_type == "cash_dividend" and self.cash_pay_date:
            return self.cash_pay_date
        return self.ex_date

    @cash_effective_date.expression
    def cash_effective_date(cls):
        return case(
            (cls.event_type == "cash_dividend", func.coalesce(cls.cash_pay_date, cls.ex_date)),
            else_=cls.ex_date,
        )

    @hybrid_property
    def share_effective_date(self):
        """份额生效日（#743）：再投资设了确认日则份额在确认日到账，否则回落除息日。

        与 `cash_effective_date` 对仗，是快照份额窗口与 pending 闸门（非现金分红）
        的单一口径。同日登记/除息（`entitlement_date == ex_date`）对再投资只有设了
        `share_confirm_date` 才合法，同日事件的份额必然落在确认日；对现金分红
        （#765）同日合法且必须携带严格晚于除息日的 `cash_pay_date`——现金分红
        不动份额，本属性回落 `ex_date`，闸门与自动确认改按 `cash_effective_date`
        判（见 snapshot_service `_check_share_change_events` /
        `auto_confirm_after_snapshot`）。
        """
        if self.event_type == "reinvest_dividend" and self.share_confirm_date:
            return self.share_confirm_date
        return self.ex_date

    @share_effective_date.expression
    def share_effective_date(cls):
        return case(
            (
                cls.event_type == "reinvest_dividend",
                func.coalesce(cls.share_confirm_date, cls.ex_date),
            ),
            else_=cls.ex_date,
        )

    __table_args__ = (
        ForeignKeyConstraint(
            ["product_code", "market"],
            ["product.code", "product.market"]
        ),
        UniqueConstraint("dedupe_key", name="uq_share_change_event_dedupe_key"),
    )
