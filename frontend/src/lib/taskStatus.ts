import { formatDateTime } from "@/lib/utils";

/**
 * 执行记录状态文案单点（#998）：首页任务状态卡与设置页执行历史共用，避免对同一后端
 * 枚举各写一份而漂移。徽章配色仍由 getStatusBadgeVariant 单点决定。
 */
export const EXECUTION_STATUS_LABELS: Record<string, string> = {
  pending: "排队中",
  running: "执行中",
  success: "成功",
  failed: "失败",
  partial_success: "部分成功",
  interrupted: "已中断",
};

/** 失败摘要上屏长度上限（#998 A3）；超出部分走 title 与展开态。 */
export const ERROR_SUMMARY_MAX = 120;

export interface ExecutionErrorSummary {
  /** 上屏摘要：首行、首个 " | " 段，截断到 ERROR_SUMMARY_MAX */
  text: string;
  /** 未截断的同口径原文，供 title 与展开态使用 */
  full: string;
}

/** 失败摘要归一（#998 A3）：取首行、首个 " | " 段，trim 后截断；不消费 error_stack。 */
export function summarizeExecutionError(
  message: string | undefined | null,
): ExecutionErrorSummary | null {
  if (!message) return null;
  const full = message.split(/\r?\n/)[0].split(" | ")[0].trim();
  if (!full) return null;
  return {
    text: full.length > ERROR_SUMMARY_MAX ? `${full.slice(0, ERROR_SUMMARY_MAX)}…` : full,
    full,
  };
}

/** 耗时上屏（秒，1 位小数）；缺失走占位符，不在 JSX 里手写（visual-spec §12）。 */
export function formatDurationMs(ms: number | undefined | null): string {
  return ms === undefined || ms === null ? "--" : `${(ms / 1000).toFixed(1)}s`;
}

/** 执行时间上屏：后端字段可空，缺省交给 formatDateTime 的占位符。 */
export function formatExecutionTime(value: string | undefined | null): string {
  return value ? formatDateTime(value) : "--";
}

export interface AutoSnapshotScope {
  enabled: number;
  disabled: number;
}

/**
 * 自动快照范围计数（#998 A4）：只统计 kind='nav'；active 由列表接口的 status 过滤，
 * 不在此重复判状态——组合列表是 get_current_user，卡片靠 admin gate 才不向 viewer 发请求。
 */
export function countAutoSnapshotScope(
  portfolios: readonly { kind?: string; auto_snapshot_enabled?: boolean }[],
): AutoSnapshotScope {
  const scope: AutoSnapshotScope = { enabled: 0, disabled: 0 };
  for (const portfolio of portfolios) {
    if (portfolio.kind !== "nav") continue;
    if (portfolio.auto_snapshot_enabled) scope.enabled += 1;
    else scope.disabled += 1;
  }
  return scope;
}
