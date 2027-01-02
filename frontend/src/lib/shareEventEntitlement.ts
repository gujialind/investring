/**
 * 新建份额变动事件弹窗：登记日权益份额只读带出纯函数（#999）。
 *
 * 口径约束：
 * - 仅在组合/产品/市场/事件类型/平台（平台级必填）齐备且登记日合法时查询；
 * - 前端只校验手填值（有限且 >= 0），不改变后端确认口径；
 * - 未手改时即使展示自动带出值也不把 entitlement_shares 放入 POST。
 */
import type { EventType } from "@/types/common";
import type {
  EntitlementSharesResponse,
  ShareChangeEventCreate,
  ShareChangeEventEntitlementParams,
} from "@/types/share-change-event";

export const PLATFORM_LEVEL_EVENT_TYPES: EventType[] = [
  "cash_dividend",
  "reinvest_dividend",
  "dividend_pending",
  "forced_adjustment",
];

const ISO_DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const NUMERIC_RE = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/;

/** 校验 YYYY-MM-DD 是真实日历日期（拦截 2025-02-30 这类会滚动的日期） */
export function isLegalIsoDate(value: string): boolean {
  const match = ISO_DATE_RE.exec(value);
  if (!match) return false;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const date = new Date(Date.UTC(year, month - 1, day));
  return (
    date.getUTCFullYear() === year &&
    date.getUTCMonth() === month - 1 &&
    date.getUTCDate() === day
  );
}

export interface EntitlementFormInput {
  portfolio_code: string;
  product_code?: string;
  market?: string;
  event_type: EventType;
  platform_code?: string;
  entitlement_date: string;
}

/**
 * 组装查询参数；条件不齐备（含平台级缺平台、日期非法）返回 null 表示不查询。
 * 基金级事件不携带 platform_code（避免后端 PLATFORM_NOT_ALLOWED）。
 */
export function buildEntitlementQueryParams(
  form: EntitlementFormInput,
  enabled: boolean,
): ShareChangeEventEntitlementParams | null {
  if (!enabled) return null;
  if (!form.portfolio_code || !form.product_code || !form.market) return null;
  if (!isLegalIsoDate(form.entitlement_date)) return null;
  const platformLevel = PLATFORM_LEVEL_EVENT_TYPES.includes(form.event_type);
  if (platformLevel && !form.platform_code) return null;
  const params: ShareChangeEventEntitlementParams = {
    portfolio_code: form.portfolio_code,
    product_code: form.product_code,
    market: form.market,
    entitlement_date: form.entitlement_date,
    event_type: form.event_type,
  };
  if (platformLevel && form.platform_code) params.platform_code = form.platform_code;
  return params;
}

/** 当前响应仍匹配当前表单参数（防止旧日期/旧产品响应覆盖新表单） */
export function isEntitlementResponseCurrent(
  response: EntitlementSharesResponse | undefined,
  params: ShareChangeEventEntitlementParams | null,
): response is EntitlementSharesResponse {
  return !!response && !!params && response.entitlement_date === params.entitlement_date;
}

export type EntitlementInputParse =
  | { ok: true; value: number | null }
  | { ok: false; error: string };

/** 手填权益份额校验：空值=未提供；非法/非有限/负数在前端拦截 */
export function parseEntitlementSharesInput(raw: string): EntitlementInputParse {
  const trimmed = raw.trim();
  if (!trimmed) return { ok: true, value: null };
  if (!NUMERIC_RE.test(trimmed)) {
    return { ok: false, error: "权益份额必须是有效数字" };
  }
  const value = Number(trimmed);
  if (!Number.isFinite(value)) {
    return { ok: false, error: "权益份额必须是有效数字" };
  }
  if (value < 0) {
    return { ok: false, error: "权益份额不能为负数" };
  }
  return { ok: true, value };
}

/**
 * 构造 POST payload 的 entitlement_shares 规则：
 * - 未手改：剔除该字段（自动带出值只展示，不冒充用户业务输入）；
 * - 手改且合法非空：写入手改值；手改清空：按未提供处理；
 * - 手改非法：返回 error 供字段级提示，调用方不得发送 POST。
 */
export function attachEntitlementShares(
  payload: ShareChangeEventCreate,
  touched: boolean,
  rawInput: string,
): { payload: ShareChangeEventCreate; error: string | null } {
  const next: ShareChangeEventCreate = { ...payload };
  delete next.entitlement_shares;
  if (!touched) return { payload: next, error: null };
  const parsed = parseEntitlementSharesInput(rawInput);
  if (!parsed.ok) return { payload: next, error: parsed.error };
  if (parsed.value !== null) next.entitlement_shares = parsed.value;
  return { payload: next, error: null };
}
