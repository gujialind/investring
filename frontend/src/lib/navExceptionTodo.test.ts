import { describe, it, expect } from "vitest";
import {
  buildEvidenceLines,
  describeExceptionKey,
  describeUpstreamRecheck,
} from "@/lib/navExceptionTodo";
import type { NavPriceException } from "@/types/nav-exception";

function exception(overrides: Partial<NavPriceException> = {}): NavPriceException {
  return {
    id: 1,
    product_code: "007204.OF",
    market: "CN_OTC",
    price_date: "2026-12-25",
    treatment: "carry_forward",
    status: "candidate",
    source: "auto",
    evidence: {
      portfolio_code: "PORT005",
      target_date: "2026-12-28",
      nav_rule: "T-1",
      reason: "no_exception",
      prior_price_date: "2026-12-24",
      prior_unit_price: 1.063,
      next_price_date: "2026-12-28",
      next_unit_price: 1.0632,
      has_later_nav: true,
      sync_window_start: "2026-12-10",
      sync_lookback_covered: true,
      upstream_recheck: null,
    },
    ...overrides,
  };
}

describe("describeExceptionKey", () => {
  it("例外键是名义取价日，不与实际取价日混用", () => {
    expect(describeExceptionKey(exception())).toBe(
      "007204.OF(CN_OTC) 名义取价日 2026-12-25",
    );
  });
});

describe("describeUpstreamRecheck", () => {
  it("未复查与复查失败分开表述", () => {
    expect(describeUpstreamRecheck(null)).toBe("上游复查：未执行");
    expect(describeUpstreamRecheck(undefined)).toBe("上游复查：未执行");
  });

  it("失败分类码翻成中文，不上屏内部标识", () => {
    expect(
      describeUpstreamRecheck({
        checked: false,
        has_nav: null,
        data_source: "tushare",
        error: "unreachable",
      }),
    ).toBe("上游复查失败：数据源暂时不可达");
    expect(
      describeUpstreamRecheck({
        checked: false,
        has_nav: null,
        data_source: "tushare",
        error: "auth_error",
      }),
    ).toBe("上游复查失败：数据源鉴权失败");
  });

  it("未知分类码不编造文案", () => {
    expect(
      describeUpstreamRecheck({
        checked: false,
        has_nav: null,
        data_source: "tushare",
        error: "something_new",
      }),
    ).toBe("上游复查失败");
  });

  it("复查结论区分上游有无该日净值", () => {
    expect(
      describeUpstreamRecheck({
        checked: true,
        has_nav: true,
        data_source: "tushare",
        error: null,
      }),
    ).toBe("上游复查：该日上游有净值");
    expect(
      describeUpstreamRecheck({
        checked: true,
        has_nav: false,
        data_source: "tushare",
        error: null,
      }),
    ).toBe("上游复查：该日上游无净值");
  });
});

describe("buildEvidenceLines", () => {
  it("人工登记行无证据 → 空数组", () => {
    expect(buildEvidenceLines(exception({ evidence: null }))).toEqual([]);
  });

  it("完整证据逐条上屏，净值保留 4 位小数", () => {
    expect(buildEvidenceLines(exception())).toEqual([
      "组合 PORT005 · 目标快照日 2026-12-28",
      "最近可用净值 2026-12-24 · 1.0630",
      "其后已有净值 2026-12-28 · 1.0632",
      "同步回看窗已覆盖该日仍无记录",
      "上游复查：未执行",
    ]);
  });

  it("无前置净值与无后继净值都如实表述，不折成 0", () => {
    const lines = buildEvidenceLines(
      exception({
        evidence: {
          portfolio_code: "PORT005",
          target_date: "2026-12-28",
          prior_price_date: null,
          prior_unit_price: null,
          next_price_date: null,
          next_unit_price: null,
          has_later_nav: false,
          sync_lookback_covered: false,
          upstream_recheck: null,
        },
      }),
    );

    expect(lines).toContain("名义日之前无已入库净值");
    expect(lines).toContain("其后日期尚无净值（需人工排除清盘 / 停更）");
    expect(lines).toContain("同步回看窗未覆盖该日（缺记录不能证明上游没有）");
  });

  it("组合与目标日缺失时仍给占位符，不渲染 undefined", () => {
    const lines = buildEvidenceLines(
      exception({
        evidence: {
          prior_price_date: "2026-12-24",
          prior_unit_price: 1.063,
          has_later_nav: true,
          next_price_date: null,
          next_unit_price: null,
          sync_lookback_covered: true,
          upstream_recheck: null,
        },
      }),
    );

    expect(lines[0]).toBe("组合 -- · 目标快照日 --");
    expect(lines[2]).toBe("其后已有净值 -- · --");
  });
});
