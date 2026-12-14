"""区间收益率的区间键、窗口锚点与空值原因码（issue #1078）。

单一事实来源：产品列表 / 产品详情 / 组合绩效（净值型与台账型）四处消费本模块，
区间键、锚点偏移与原因码不再在消费处写字面量。

**窗口锚点口径**（此前单点只在产品侧 `market_data_service._window_start`，组合侧两份
内联副本靠注释约定对齐，#905 因此写出与实现矛盾的注释）：

- m1/m3 = 锚点日往前 30/90 **自然日**；m6/y1/y3 = relativedelta 日历月/年。产品级与
  组合级的同名固定窗口因此语义一致、数字可互证（#637 L2 S2）；ytd（下方 clip 分叉）
  与 `all`（首条基准）不在互证范围内。
- ytd = 锚点日所在年份的 1 月 1 日；**是否 clip 到首条记录由调用方决定**——产品级
  clip_to_first（#637 L2 评审 S3：本年新成立产品的「今年以来」不得显示占位），组合级
  不 clip，刻意分叉。
- `all`（成立以来）的基准是首条记录日，不是锚点偏移，**不经 `window_start`**。
- 曲线区间（`NAV_CURVE_RANGE_MONTHS`）按日历月过滤，与同名窗口锚点刻意不同（评审 Nit1）。
- 产品级可能回退到单位净值口径（#703），那时与组合级的互证不成立，前端已明示。
"""

from datetime import date, timedelta
from typing import Literal

from dateutil.relativedelta import relativedelta

# ---- 区间键 ----

# 固定长度窗口（锚点可算）
FIXED_INTERVAL_KEYS = ("m1", "m3", "m6", "y1", "y3")
# 产品列表三窗（`GET /api/products` 的 return_period 取值集）
SUMMARY_INTERVAL_KEYS = ("m3", "y1", "y3")
# 组合持仓产品业绩五档（#992）：复用同一窗口锚点，不另立词汇表。
HOLDING_RETURN_KEYS = ("m1", "m3", "y1", "y3", "ytd")

# ---- 路由 / 响应枚举 ----
# Literal 必须写字面量参数（不能由上面的元组构造），FastAPI 才能生成与改动前逐字一致的 enum。

SummaryReturnPeriod = Literal["m3", "y1", "y3"]
HoldingReturnPeriod = Literal["m1", "m3", "y1", "y3", "ytd"]
NavCurveRange = Literal["1m", "3m", "6m", "1y"]
ReturnMissingReason = Literal["missing", "history_insufficient", "not_applicable", "invalid_base"]

# ---- 空值原因码（`return_reasons` 的取值）----

REASON_MISSING = "missing"
REASON_HISTORY_INSUFFICIENT = "history_insufficient"
REASON_NOT_APPLICABLE = "not_applicable"
REASON_INVALID_BASE = "invalid_base"

# ---- 曲线区间 → 日历月数（曲线画什么，前端区间 Tab 的直观语义）----

NAV_CURVE_RANGE_MONTHS = {"1m": 1, "3m": 3, "6m": 6, "1y": 12}


def window_start(anchor: date, key: str) -> date:
    """窗口起点：锚点日往前推一个区间。`all` 的基准是首条记录日，不经本函数。"""
    if key == "m1":
        return anchor - timedelta(days=30)
    if key == "m3":
        return anchor - timedelta(days=90)
    if key == "m6":
        return anchor - relativedelta(months=6)
    if key in ("y1", "y3"):
        return anchor - relativedelta(years=1 if key == "y1" else 3)
    if key == "ytd":
        return date(anchor.year, 1, 1)
    raise ValueError(f"未知窗口: {key}")
