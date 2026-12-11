"""区间窗口锚点单点（issue #1078）：30/90 自然日 vs 日历月/年边界。

ytd 的 clip 语义刻意留在调用方（产品级 clip_to_first、组合级不 clip），两侧已分别由
tests/integration/test_market_data_nav.py 与 tests/unit/test_performance_service.py 钉住。
"""

from datetime import date

import pytest

from app.constants.return_periods import window_start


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
