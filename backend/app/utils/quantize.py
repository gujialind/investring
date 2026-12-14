"""Decimal 量化 helper（份额 / 金额 / 净值·估值）。

`quantize_shares`、`quantize_amount`、`quantize_nav` 分别绑定本模块的标度常量，
统一使用 ROUND_HALF_UP；负数按绝对值对称舍入、远离零进位，`None` 原样透传。
各函数 docstring 持有参数示例与局部注意事项；精度体系、历史决策与跨模块口径见
`docs/rules/rule-precision.md`。

跨模块量化产生点、读取/累加/校验口径及「列标度不是收口点」由
`docs/rules/rule-precision.md` 持有；分红再投资的 #425 金额→份额顺序
由 `docs/rules/rule-event-dividend.md` 持有。本模块注释不维护产生点清单；
产生点不得绕过 helper，守卫范围与读侧豁免见 `backend/agents/quantize.md`。
"""
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, Union

SHARES_QUANT = Decimal("0.01")
AMOUNT_QUANT = Decimal("0.01")
# 净值/市值/成本价的列标度（4 位）。抽成常量 + helper 的理由见 quantize_nav docstring。
NAV_QUANT = Decimal("0.0001")


def quantize_shares(value: Optional[Union[Decimal, float, int, str]]) -> Optional[Decimal]:
    """将份额量化为 2 位小数（ROUND_HALF_UP，四舍五入）。

    负数语义：与正数对称，按绝对值四舍五入、远离零进位
    （如 1.235 → 1.24，-1.235 → -1.24，-1.234 → -1.23）。

    None 原样返回，方便可空字段直接透传。
    """
    if value is None:
        return None
    return Decimal(str(value)).quantize(SHARES_QUANT, rounding=ROUND_HALF_UP)


def quantize_amount(value: Optional[Union[Decimal, float, int, str]]) -> Optional[Decimal]:
    """将金额量化为 2 位小数（ROUND_HALF_UP，四舍五入）。

    金额口径与真实交易平台一致（分），量化误差（< 0.005）计入基金财产。
    负数语义与 quantize_shares 相同：按绝对值四舍五入、远离零进位
    （如 7537.43952 → 7537.44，-1.235 → -1.24）。

    None 原样返回，方便可空字段直接透传。
    """
    if value is None:
        return None
    return Decimal(str(value)).quantize(AMOUNT_QUANT, rounding=ROUND_HALF_UP)


def quantize_nav(value: Optional[Union[Decimal, float, int, str]]) -> Optional[Decimal]:
    """将净值/市值/成本价量化为 4 位小数（ROUND_HALF_UP，四舍五入）。

    **为什么需要这个 helper**（#428）：4 位是估值/展示口径，此前 7 处调用点各自写
    `Decimal("0.0001")` 且不传 `rounding=`，实际走的是 Decimal 上下文缺省的
    ROUND_HALF_EVEN（银行家舍入）——与本模块声称的 HALF_UP 在「恰好第 5 位为 5」
    的边界值上结果不同（如 1.23445 → HALF_UP 1.2345 / HALF_EVEN 1.2344）。抽成与
    2 位 helper 对称的单一入口后，口径由本模块一处定义，第 8 个站点不会再凭缺省
    行为漂移。

    负数语义与 quantize_shares / quantize_amount 相同：按绝对值四舍五入、远离零进位
    （如 -1.23445 → -1.2345）。

    None 原样返回，方便可空字段直接透传。
    """
    if value is None:
        return None
    return Decimal(str(value)).quantize(NAV_QUANT, rounding=ROUND_HALF_UP)
