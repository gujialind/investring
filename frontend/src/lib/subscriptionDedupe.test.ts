import { describe, it, expect } from "vitest";
import { buildSubscriptionDuplicateRetryPayload } from "./subscriptionDedupe";
import type { SubscriptionCreate } from "@/types/subscription";

describe("buildSubscriptionDuplicateRetryPayload", () => {
  it("保留原字段并显式追加 allow_duplicate", () => {
    const payload: SubscriptionCreate = {
      portfolio_code: "P001",
      investor_code: "I001",
      platform_code: "MYCF",
      sub_type: "subscribe",
      apply_date: "2026-12-01",
      amount: 1000,
    };

    const retried = buildSubscriptionDuplicateRetryPayload(payload);

    expect(retried).toEqual({ ...payload, allow_duplicate: true });
    expect(payload.allow_duplicate).toBeUndefined();
  });

  it("不修改赎回的份额口径", () => {
    const payload: SubscriptionCreate = {
      portfolio_code: "P001",
      investor_code: "I001",
      platform_code: "MYCF",
      sub_type: "redeem",
      apply_date: "2026-12-01",
      shares: 123.45,
    };

    expect(buildSubscriptionDuplicateRetryPayload(payload)).toEqual({
      ...payload,
      allow_duplicate: true,
    });
  });
});
