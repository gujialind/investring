import type { SubscriptionCreate } from "@/types/subscription";

/**
 * #994：命中 DUPLICATE_SUBSCRIPTION 后，用户确认“仍要提交”时构造重试 payload。
 * 保留原字段、只追加 allow_duplicate，避免页面自行重算金额/份额造成二次偏差。
 */
export function buildSubscriptionDuplicateRetryPayload(
  payload: SubscriptionCreate
): SubscriptionCreate {
  return { ...payload, allow_duplicate: true };
}
