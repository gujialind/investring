import { describe, it, expect } from "vitest";
import { buildDuplicateRetryPayload } from "./dedupeRetry";
import type { SubscriptionCreate } from "@/types/subscription";
import type { ShareChangeEventCreate } from "@/types/share-change-event";

describe("buildDuplicateRetryPayload", () => {
  it("申赎：保留原字段并显式追加 allow_duplicate", () => {
    const payload: SubscriptionCreate = {
      portfolio_code: "P001",
      investor_code: "I001",
      platform_code: "MYCF",
      sub_type: "subscribe",
      apply_date: "2026-12-01",
      amount: 1000,
    };

    const retried = buildDuplicateRetryPayload(payload);

    expect(retried).toEqual({ ...payload, allow_duplicate: true });
    expect(payload.allow_duplicate).toBeUndefined();
  });

  it("申赎：不修改赎回的份额口径", () => {
    const payload: SubscriptionCreate = {
      portfolio_code: "P001",
      investor_code: "I001",
      platform_code: "MYCF",
      sub_type: "redeem",
      apply_date: "2026-12-01",
      shares: 123.45,
    };

    expect(buildDuplicateRetryPayload(payload)).toEqual({
      ...payload,
      allow_duplicate: true,
    });
  });

  it("份额事件：保留 force_cover 之外的业务字段，不改原对象", () => {
    const payload: ShareChangeEventCreate = {
      portfolio_code: "P001",
      event_type: "cash_dividend",
      ex_date: "2026-12-01",
      entitlement_date: "2026-11-30",
      product_code: "000001",
      market: "CN_OTC",
      platform_code: "MYCF",
      div_cash: 0.05,
    };

    const retried = buildDuplicateRetryPayload(payload);

    expect(retried).toEqual({ ...payload, allow_duplicate: true });
    expect(payload.allow_duplicate).toBeUndefined();
  });
});
