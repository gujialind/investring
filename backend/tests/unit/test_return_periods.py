"""区间窗口锚点单点（issue #1078）：30/90 自然日 vs 日历月/年边界。

ytd 的 clip 语义刻意留在调用方（产品级 clip_to_first、组合级不 clip），两侧已分别由
tests/integration/test_market_data_nav.py 与 tests/unit/test_performance_service.py 钉住。
"""

from datetime import date
from typing import get_args

import pytest

from app.constants.return_periods import (
    FIXED_INTERVAL_KEYS,
    NAV_CURVE_RANGE_MONTHS,
    SUMMARY_INTERVAL_KEYS,
    NavCurveRange,
    SummaryReturnPeriod,
    window_start,
)


class TestWindowStart:
    def test_m1_m3_are_natural_days_not_calendar_months(self):
        # 3/31 往前 1 个日历月是 2/28，30 自然日是 3/1——锚点必须是后者
        assert window_start(date(2026, 3, 31), "m1") == date(2026, 3, 1)
        # 5/31 往前 3 个日历月是 2/28，90 自然日是 3/2
        assert window_start(date(2026, 5, 31), "m3") == date(2026, 3, 2)
        # 2 月只有 28 天：30 自然日反而比 1 个日历月更早
        assert window_start(date(2026, 3, 10), "m1") == date(2026, 2, 8)

    def test_m6_y1_y3_are_calendar_months_and_years(self):
        assert window_start(date(2026, 3, 31), "m6") == date(2025, 9, 30)
        assert window_start(date(2026, 3, 31), "y1") == date(2025, 3, 31)
        assert window_start(date(2026, 3, 31), "y3") == date(2023, 3, 31)

    def test_leap_day_anchor_clamps_to_month_end(self):
        assert window_start(date(2024, 2, 29), "y1") == date(2023, 2, 28)
        assert window_start(date(2024, 2, 29), "y3") == date(2021, 2, 28)

    def test_ytd_is_year_start_of_anchor(self):
        assert window_start(date(2026, 3, 31), "ytd") == date(2026, 1, 1)
        assert window_start(date(2026, 1, 1), "ytd") == date(2026, 1, 1)

    def test_all_is_not_an_anchor_window(self):
        """「成立以来」基准是首条记录日，不是锚点偏移——经本函数只会拿到误导性起点。"""
        with pytest.raises(ValueError):
            window_start(date(2026, 3, 31), "all")

    def test_unknown_window_raises(self):
        with pytest.raises(ValueError):
            window_start(date(2026, 3, 31), "m2")


class TestKeySetsStayInSync:
    """路由枚举与消费侧键集合必须同批改：只改一边会静默缺口或 500。"""

    def test_summary_enum_matches_summary_keys(self):
        # 只改枚举 ⇒ return_period 接受该窗口但响应不给字段；只改键集合 ⇒ 枚举拒收、字段白给
        assert set(get_args(SummaryReturnPeriod)) == set(SUMMARY_INTERVAL_KEYS)

    def test_curve_range_enum_matches_curve_months(self):
        # 只改枚举 ⇒ NAV_CURVE_RANGE_MONTHS[range_code] 抛 KeyError（500）
        assert set(get_args(NavCurveRange)) == set(NAV_CURVE_RANGE_MONTHS)

    def test_fixed_keys_all_have_anchors(self):
        for key in FIXED_INTERVAL_KEYS:
            assert window_start(date(2026, 3, 31), key) < date(2026, 3, 31)
