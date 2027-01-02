import type { TradeConfirmParams } from "@/types/trade";
import type {
  ShareChangeEventConfirmSelection,
  ShareChangeEventEntitlementParams,
} from "@/types/share-change-event";

/**
 * react-query queryKey 统一工厂。
 *
 * 背景（审查报告 P1-17 / P2-7）：页面内联 mutation 手写 key 与 hooks 内的 key
 * 结构不一致（如 ["trades", code] vs ["trades", "list", params]），导致
 * invalidateQueries 失配、列表不刷新。所有新代码必须从此处取 key；
 * 存量 hooks 的字面量 key 与此处保持值相等，可渐进迁移。
 *
 * 约定：[域(复数小写/kebab-case), 子资源/操作, ...参数]
 */
/**
 * 交易确认预览的有效业务选项（#493）：从 `types/trade.ts::TradeConfirmParams`
 * 的 preview 子集派生（排除 confirm 端独占的 `sync_nav`），字段集与类型只有一份
 * 事实来源——新增预览输入时不会漏进 `previewWith` 的缓存键（漏了就是拿过期预览
 * 当确认值，即本文件约定块要防的事）。
 * 字段为 undefined 表示「交给后端取缺省值」，与显式传值不同 key。
 */
export type TradePreviewOptions = Pick<
  TradeConfirmParams,
  "confirm_date" | "price" | "cash_confirm_date" | "cash_platform_code"
>;

/**
 * 把「用户显式选择」归一为「是否要真的传参」（#493 约定⑤ → `previewWith` 分键的唯一性）：
 * 与**后端本次会用的缺省**同值时返回 undefined（= 不传、落 null 槽位），否则原样返回。
 *
 * 两个边界都是刻意的：
 * - 缺省未知（`backendDefault === undefined`，如 preview 尚未回来）**不归一**——宁可多一个
 *   缓存键，也不把用户的选择误当归一掉（少了参数就可能让后端取到另一个有效值）；
 * - 用户没选（`chosen === undefined`）恒为不传，与缺省无关。
 */
export function normalizePreviewOption<T>(
  chosen: T | undefined,
  backendDefault: T | undefined
): T | undefined {
  return chosen !== undefined && chosen !== backendDefault ? chosen : undefined;
}

export type SnapshotListRange = { startDate?: string; endDate?: string; limit?: number };

export const queryKeys = {
  dashboard: {
    root: ["dashboard"] as const,
    summary: ["dashboard", "summary"] as const,
  },
  investors: {
    root: ["investors"] as const,
    list: (params?: unknown) => ["investors", "list", params] as const,
    detail: (code: string) => ["investors", code] as const,
  },
  portfolios: {
    root: ["portfolios"] as const,
    list: (params?: unknown) => ["portfolios", "list", params] as const,
    detail: (code: string) => ["portfolios", code] as const,
    /** 快照汇总须挂在组合详情前缀下，申赎/份额事件失效 detail 时才能同步刷新。 */
    snapshotSummary: (code: string) => ["portfolios", code, "snapshots", "summary"] as const,
    /** 组合投资人列表（#693 收敛自 usePortfolio 字面量，值逐元素相等）；
     * 与全局投资人 CRUD 的 investors 域（root ["investors"]）无关 */
    investorsByPortfolio: (code: string) => ["portfolios", code, "investors"] as const,
  },
  positions: {
    root: ["positions"] as const,
    byPortfolio: (portfolioCode: string) => ["positions", portfolioCode] as const,
    list: (portfolioCode: string, params?: unknown) =>
      ["positions", portfolioCode, "list", params] as const,
  },
  trades: {
    root: ["trades"] as const,
    list: () => ["trades", "list"] as const,
    detail: (id: number) => ["trades", id] as const,
    preview: (id: number) => ["trades", id, "preview"] as const,
    /**
     * 确认预览（#248）按**有效业务选项**分键（#493 §3.4.3）：确认日/价格/到账日/
     * 到账平台任一变化即换 key → 触发重新预览，绝不拿过期预览当确认值。
     * 调用方按「显式值 + 缺省下沉后端」整理 options，避免同一有效选项产出两个 key。
     */
    previewWith: (id: number, options?: TradePreviewOptions) =>
      [
        "trades",
        id,
        "preview",
        options?.confirm_date ?? null,
        options?.price ?? null,
        options?.cash_confirm_date ?? null,
        options?.cash_platform_code ?? null,
      ] as const,
  },
  subscriptions: {
    root: ["subscriptions"] as const,
    list: () => ["subscriptions", "list"] as const,
    detail: (id: number) => ["subscriptions", id] as const,
    preview: (id: number) => ["subscriptions", id, "preview"] as const,
  },
  products: {
    root: ["products"] as const,
    list: (params?: unknown) => ["products", "list", params] as const,
    detail: (code: string, market?: string) => ["products", code, market] as const,
    prices: (code?: string, market?: string) =>
      ["products", "prices", code, market] as const,
  },
  platforms: {
    root: ["platforms"] as const,
    list: (params?: unknown) => ["platforms", "list", params] as const,
    detail: (code: string) => ["platforms", code] as const,
  },
  snapshots: {
    root: ["snapshots"] as const,
    status: (portfolioCode: string) => ["snapshots", "status", portfolioCode] as const,
    list: (portfolioCode: string, range?: SnapshotListRange) =>
      [
        "snapshots",
        "list",
        portfolioCode,
        range?.startDate,
        range?.endDate,
        range?.limit,
      ] as const,
  },
  shareChangeEvents: {
    root: ["share-change-events"] as const,
    byPortfolio: (portfolioCode: string) => ["share-change-events", portfolioCode] as const,
    list: (portfolioCode: string, params?: unknown) =>
      ["share-change-events", portfolioCode, params] as const,
    // 确认预览（#424，同 trades/subscriptions 口径）
    preview: (id: number) => ["share-change-events", id, "preview"] as const,
    // #775：完整候选与「沿用记录」分键；日期缺省/null 同义，调用方先归一有效输入。
    previewWith: (id: number, selection?: ShareChangeEventConfirmSelection) =>
      [
        "share-change-events",
        id,
        "preview",
        selection?.event_type ?? null,
        selection?.cash_pay_date ?? null,
        selection?.share_confirm_date ?? null,
      ] as const,
    // #999 登记日权益份额只读查询：全部参数参与分键，参数变化即换 key / 取消旧请求
    entitlementRoot: ["share-change-events", "entitlement"] as const,
    entitlement: (params?: ShareChangeEventEntitlementParams) =>
      [
        "share-change-events",
        "entitlement",
        params?.portfolio_code ?? null,
        params?.product_code ?? null,
        params?.market ?? null,
        params?.entitlement_date ?? null,
        params?.event_type ?? null,
        params?.platform_code ?? null,
      ] as const,
  },
  cashTransfers: {
    root: ["cash-transfers"] as const,
    list: (portfolioCode: string, params?: unknown) =>
      ["cash-transfers", "list", portfolioCode, params] as const,
  },
  cashFlows: {
    root: ["cash-flows"] as const,
    list: (portfolioCode: string, params?: unknown) =>
      ["cash-flows", "list", portfolioCode, params] as const,
    breakdown: (portfolioCode: string, params?: unknown) =>
      ["cash-flows", "breakdown", portfolioCode, params] as const,
  },
  tasks: {
    root: ["tasks"] as const,
    executions: (params?: unknown) => ["tasks", "executions", params] as const,
    execution: (id: number | null) => ["tasks", "execution", id] as const,
    /** 首页任务状态卡（#998）：与执行历史分键，两套 staleTime/轮询口径互不覆盖 */
    latestExecution: (taskCode: string) => ["tasks", "latest-execution", taskCode] as const,
  },
  logs: {
    root: ["logs"] as const,
    login: (params?: unknown) => ["logs", "login", params] as const,
    audit: (params?: unknown) => ["logs", "audit", params] as const,
    error: (params?: unknown) => ["logs", "error", params] as const,
  },
  tradingCalendar: {
    root: ["trading-calendar"] as const,
    byYear: (year: number) => ["trading-calendar", year] as const,
  },
  dataSources: {
    config: () => ["data-source-config"] as const,
  },
  dividendConfigs: {
    root: ["dividend-configs"] as const,
    list: (key: unknown) => ["dividend-configs", "list", key] as const,
    resolve: (key: unknown, entitlementDate: string) =>
      ["dividend-configs", "resolve", key, entitlementDate] as const,
  },
  // 平台市值台账型组合（issue #905 PR3）：entries/flows/totals 按组合分键。
  // 写侧 mutation 失效 byPortfolio(code) 整段 + 组合详情/列表（台账收益喂详情 total_value/total_profit 与仪表盘）。
  ledger: {
    root: ["ledger"] as const,
    byPortfolio: (code: string) => ["ledger", code] as const,
    entries: (code: string, params?: unknown) => ["ledger", code, "entries", params] as const,
    flows: (code: string, params?: unknown) => ["ledger", code, "flows", params] as const,
    totals: (code: string, asOfDate?: string) => ["ledger", code, "totals", asOfDate ?? null] as const,
  },
  // 取价例外待办（#1198 PR2）：候选由快照任务编排层与显式 discover 产生，写侧 mutation 失效整段。
  navExceptions: {
    root: ["nav-exceptions"] as const,
    candidates: () => ["nav-exceptions", "candidates"] as const,
  },
};
