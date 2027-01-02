import { describe, it, expect } from "vitest";
import {
  PLATFORM_LEVEL_EVENT_TYPES,
  attachEntitlementShares,
  buildEntitlementQueryParams,
  isEntitlementResponseCurrent,
  isLegalIsoDate,
  parseEntitlementSharesInput,
} from "@/lib/shareEventEntitlement";
import type {
  EntitlementSharesResponse,
  ShareChangeEventCreate,
} from "@/types/share-change-event";

const baseForm = {
  portfolio_code: "P1",
  product_code: "000300.OF",
  market: "CN_OTC",
  event_type: "cash_dividend" as const,
  platform_code: "HBZQ",
  entitlement_date: "2026-01-15",
};

const baseResponse: EntitlementSharesResponse = {
  entitlement_date: "2026-01-15",
  as_of: "2026-01-15",
  entitlement_shares: 1234.56,
  snapshot_found: true,
  position_found: true,
  source: "snapshot",
  missing_reason: null,
  position_count: 1,
};

describe("isLegalIsoDate", () => {
  it("接受真实日历日期并拒绝滚动日期/非 ISO 串", () => {
    expect(isLegalIsoDate("2026-01-15")).toBe(true);
    expect(isLegalIsoDate("2024-02-29")).toBe(true);
    expect(isLegalIsoDate("2025-02-29")).toBe(false);
    expect(isLegalIsoDate("2025-02-30")).toBe(false);
    expect(isLegalIsoDate("2025-13-01")).toBe(false);
    expect(isLegalIsoDate("2025-1-1")).toBe(false);
    expect(isLegalIsoDate("")).toBe(false);
  });
});

describe("buildEntitlementQueryParams", () => {
  it("弹窗关闭或必填字段不齐备/日期非法时返回 null（不查询）", () => {
    expect(buildEntitlementQueryParams(baseForm, false)).toBeNull();
    expect(buildEntitlementQueryParams({ ...baseForm, product_code: "" }, true)).toBeNull();
    expect(buildEntitlementQueryParams({ ...baseForm, market: "" }, true)).toBeNull();
    expect(buildEntitlementQueryParams({ ...baseForm, portfolio_code: "" }, true)).toBeNull();
    expect(buildEntitlementQueryParams({ ...baseForm, entitlement_date: "2026-02-30" }, true)).toBeNull();
  });

  it("平台级事件缺平台不查询，齐备时携带 platform_code", () => {
    expect(buildEntitlementQueryParams({ ...baseForm, platform_code: "" }, true)).toBeNull();
    expect(PLATFORM_LEVEL_EVENT_TYPES).toContain("cash_dividend");
    expect(buildEntitlementQueryParams(baseForm, true)).toEqual({
      portfolio_code: "P1",
      product_code: "000300.OF",
      market: "CN_OTC",
      entitlement_date: "2026-01-15",
      event_type: "cash_dividend",
      platform_code: "HBZQ",
    });
  });

  it("dividend_pending 按平台级处理：缺平台不查询，带平台携带参数", () => {
    expect(PLATFORM_LEVEL_EVENT_TYPES).toContain("dividend_pending");
    expect(
      buildEntitlementQueryParams(
        { ...baseForm, event_type: "dividend_pending", platform_code: "" },
        true,
      ),
    ).toBeNull();
    expect(
      buildEntitlementQueryParams(
        { ...baseForm, event_type: "dividend_pending", platform_code: "HBZQ" },
        true,
      ),
    ).toEqual({
      portfolio_code: "P1",
      product_code: "000300.OF",
      market: "CN_OTC",
      entitlement_date: "2026-01-15",
      event_type: "dividend_pending",
      platform_code: "HBZQ",
    });
  });

  it("基金级事件不携带 platform_code", () => {
    const params = buildEntitlementQueryParams(
      { ...baseForm, event_type: "share_split" },
      true,
    );
    expect(params).toEqual({
      portfolio_code: "P1",
      product_code: "000300.OF",
      market: "CN_OTC",
      entitlement_date: "2026-01-15",
      event_type: "share_split",
    });
    expect(params).not.toHaveProperty("platform_code");
  });
});

describe("isEntitlementResponseCurrent", () => {
  it("仅当响应登记日与当前参数一致时视为当前响应", () => {
    const params = buildEntitlementQueryParams(baseForm, true);
    expect(isEntitlementResponseCurrent(baseResponse, params)).toBe(true);
    expect(
      isEntitlementResponseCurrent(
        { ...baseResponse, entitlement_date: "2026-01-16" },
        params,
      ),
    ).toBe(false);
    expect(isEntitlementResponseCurrent(undefined, params)).toBe(false);
    expect(isEntitlementResponseCurrent(baseResponse, null)).toBe(false);
  });
});

describe("parseEntitlementSharesInput", () => {
  it("空值按未提供处理，合法非负数可提交", () => {
    expect(parseEntitlementSharesInput("")).toEqual({ ok: true, value: null });
    expect(parseEntitlementSharesInput("   ")).toEqual({ ok: true, value: null });
    expect(parseEntitlementSharesInput("0")).toEqual({ ok: true, value: 0 });
    expect(parseEntitlementSharesInput("123.45")).toEqual({ ok: true, value: 123.45 });
  });

  it("负数、NaN、Infinity、非数字在前端拦截", () => {
    for (const raw of ["-1", "NaN", "Infinity", "-Infinity", "abc", "1e309"]) {
      const result = parseEntitlementSharesInput(raw);
      expect(result.ok, raw).toBe(false);
    }
    const negative = parseEntitlementSharesInput("-0.5");
    expect(negative.ok).toBe(false);
    if (!negative.ok) expect(negative.error).toContain("负数");
  });
});

describe("attachEntitlementShares", () => {
  const basePayload: ShareChangeEventCreate = {
    portfolio_code: "P1",
    event_type: "share_split",
    ex_date: "2026-01-16",
    entitlement_date: "2026-01-15",
    ratio: 2,
    entitlement_shares: 999,
  };

  it("未手改时剔除 entitlement_shares（自动带出值不冒充业务输入）", () => {
    const { payload, error } = attachEntitlementShares(basePayload, false, "123");
    expect(error).toBeNull();
    expect(payload).not.toHaveProperty("entitlement_shares");
  });

  it("手改合法值写入 payload；手改清空按未提供处理", () => {
    expect(attachEntitlementShares(basePayload, true, "123.45")).toEqual({
      payload: { ...basePayload, entitlement_shares: 123.45 },
      error: null,
    });
    const cleared = attachEntitlementShares(basePayload, true, "");
    expect(cleared.error).toBeNull();
    expect(cleared.payload).not.toHaveProperty("entitlement_shares");
  });

  it("手改非法值返回错误且不携带该字段", () => {
    const { payload, error } = attachEntitlementShares(basePayload, true, "-5");
    expect(error).toContain("负数");
    expect(payload).not.toHaveProperty("entitlement_shares");
  });
});
