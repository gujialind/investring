import type {
  CashFlowRow,
  CashFlowStatusFilter,
  CashFlowType,
} from "@/types/cash-flow";
import { CHART_COLORS, chartPalette, type ChartTheme } from "@/lib/colors";
import {
  formatCurrency,
  formatNumber,
  formatSignedCurrency,
  getStatusBadgeVariant,
  type StatusBadgeVariant,
} from "@/lib/utils";

/**
 * 现金流水展示层纯函数（issue #725）。只吃后端行、吐展示值，无副作用、可单测。
 *
 * 方向口径以**后端 `flow_type_label` 与带符号 `amount`** 为准（申购=注资入账 正、
 * 赎回=支付 负），账本口径见业务规则 rule-cash（反向标注会与余额列不闭合）；
 * 本文件不重算方向、不重造标签。dot 色一律从带符号 amount + settled + is_override
 * 派生，与具体 flow_type 解耦，故修正方向后自动正确。
 */

/** flow_type 筛选下拉取值域（label 与后端 FLOW_TYPE_LABELS 逐字一致） */
export const CASH_FLOW_TYPE_OPTIONS: { value: CashFlowType; label: string }[] = [
  { value: "rebal_buy", label: "调仓 · 买入扣款" },
  { value: "rebal_sell", label: "调仓 · 卖出到账" },
  { value: "sub_buy", label: "申购 · 注资入账" },
  { value: "redeem", label: "赎回 · 支付" },
  { value: "dividend", label: "现金分红" },
  { value: "transfer", label: "平台间转移" },
  { value: "revalue", label: "现金重估" },
];

/** status 筛选下拉取值域（映射派生 settled 两值，不透出 raw trade.status） */
export const CASH_FLOW_STATUS_OPTIONS: { value: CashFlowStatusFilter; label: string }[] = [
  { value: "settled", label: "已生效" },
  { value: "in_transit", label: "在途" },
];

export function cashFlowStatusBadgeVariant(
  row: Pick<CashFlowRow, "flow_type" | "settled">,
): StatusBadgeVariant {
  if (row.flow_type === "revalue" && !row.settled) {
    return getStatusBadgeVariant("revalue_pending");
  }
  return getStatusBadgeVariant(row.settled ? "settled" : "in_transit");
}

/**
 * 区间流量列唯一文案源（#976）：页头四卡、构成表头、移动 KvLine 共用，
 * 只改一处即可全页同步，避免同页并存「本期 / 区间」两套术语。
 */
export const CASH_FLOW_INFLOW_LABEL = "区间流入";
export const CASH_FLOW_OUTFLOW_LABEL = "区间流出";

/**
 * 构成弹窗统计区间标题（#976）：日期直接取筛选器（YYYY-MM-DD），不使用「本期/近一年」。
 * - 起止都有：`统计区间 2025-11-30 至 2026-11-30`
 * - 上界开放（默认）：`统计区间 2025-11-30 至今`
 * - 无起点：`统计区间 全部日期`
 */
export function cashFlowRangeCaption(
  fromDate?: string | null,
  toDate?: string | null,
): string {
  if (fromDate && toDate) return `统计区间 ${fromDate} 至 ${toDate}`;
  if (fromDate) return `统计区间 ${fromDate} 至今`;
  return "统计区间 全部日期";
}

/** dot 色板：C1 靛蓝=流入 / C6 赭橙=流出 / C3 天蓝=在途 / C7 灰蓝=重估（非流量） */
export const CASH_FLOW_DOT_COLORS = {
  inflow: CHART_COLORS[0],
  outflow: CHART_COLORS[5],
  inTransit: CHART_COLORS[2],
  neutral: CHART_COLORS[6],
} as const;

/** Decimal 字符串 → number；空值/非法一律 0（余额缺位时不参与运算） */
export function toAmount(value: string | number | null | undefined): number {
  if (value === null || value === undefined || value === "") return 0;
  const n = typeof value === "number" ? value : parseFloat(value);
  return Number.isNaN(n) ? 0 : n;
}

/** (平台, 现金日期) 合并键——余额列与日期·平台组列共用同一 rowSpan 段 */
export function cashFlowGroupKey(row: CashFlowRow): string {
  return `${row.platform_code}|${row.cash_date}`;
}

/**
 * 余额列 / 日期·平台组列的 rowSpan 段（照 mockup data.js `balanceSpans`）：
 * 连续的同 (平台, 现金日期) 行合并成一格。返回与 rows 等长的数组，值 = 该格向下
 * 跨的行数，`-1` 表示被前面那格的 rowspan 覆盖、本行不再输出该单元格。
 * 段按**在屏行**算——筛掉邻居后自然退化为单格。排序保证同组连续（后端 cash_date
 * desc → platform asc → id asc），故只需线性扫连续段，无需全局分桶。
 */
export function balanceSpans(rows: CashFlowRow[]): number[] {
  const spans = new Array<number>(rows.length).fill(1);
  for (let i = 0; i < rows.length; i++) {
    if (spans[i] === -1) continue;
    const key = cashFlowGroupKey(rows[i]);
    let n = 1;
    while (i + n < rows.length && cashFlowGroupKey(rows[i + n]) === key) n++;
    spans[i] = n;
    for (let k = 1; k < n; k++) spans[i + k] = -1;
  }
  return spans;
}

/**
 * 「当日该平台另有 N 笔」的 N = 同 (平台, 现金日期) 解除类型筛选后的总笔数
 * （后端 `group_total_count`）− 当前在屏的同组行数（含本行）。
 * N=0 时调用方不渲染次行（桌面合并格 / 移动相邻卡片已把同组行摆明，次行冗余）。
 */
export function sameDayOthersCount(row: CashFlowRow, rows: CashFlowRow[]): number {
  const key = cashFlowGroupKey(row);
  const onScreen = rows.filter((r) => cashFlowGroupKey(r) === key).length;
  return Math.max(0, (row.group_total_count ?? 1) - onScreen);
}

/**
 * dot 色（从带符号 amount + settled + is_override 派生，与 flow_type 解耦）：
 * 重估（is_override）= 灰蓝非流量；未生效 = 天蓝在途；已生效按金额正负取靛蓝/赭橙。
 * theme 默认 light（与 CASH_FLOW_DOT_COLORS 全等）；PR2 由组件传 resolvedTheme（#872）。
 */
export function cashFlowDotColor(row: CashFlowRow, theme: ChartTheme = "light"): string {
  // 序位与 CASH_FLOW_DOT_COLORS 一致：C7 重估 / C3 在途 / C6 流出 / C1 流入
  const palette = chartPalette(theme);
  if (row.is_override) return palette[6];
  if (!row.settled) return palette[2];
  return toAmount(row.amount) < 0 ? palette[5] : palette[0];
}

/**
 * 金额旁的语义注记（前端派生，非后端字段）：
 * 重估行是绝对值不是增量 → 「绝对值 · 非流水」；未生效行不进余额 → 「不计入余额」。
 * 已生效增量行无注记（返回 null）。
 */
export function amountNote(row: CashFlowRow): string | null {
  if (row.is_override) return "绝对值 · 非流水";
  if (!row.settled) return "不计入余额";
  return null;
}

/**
 * 详情弹窗「预计到账后余额」投影值（前端推算，非后端 calculate_available_cash 结果）：
 * 当前平台日终余额 + 本笔带符号金额。调用方须显式标注「前端推算」。
 *
 * **仅对「在途未入账」的 pending 转入腿返回非 null**，其余一律 null：
 * - 已生效行、重估（绝对值覆盖）行本就不该投影；
 * - **confirmed 但到账日在未来的行**（调仓卖出到账腿 A>C 窗口、未来 cash_pay_date 分红）：
 *   后端 `platform_end_of_day_balance = calculate_available_cash(as_of=cash_date)` 已把本笔
 *   计入（confirmed buy 按 confirm_date<=as_of 收口，而 as_of 恰为 cash_date），余额列本身
 *   即「到账后余额」，再 +本笔会**重复计**。故这些行不投影（余额列已表达）。
 *
 * pending 转入腿是唯一「余额不含本笔」的形态（calculate_available_cash 从不计 pending buy），
 * 其 `action.kind` 恒为 `"confirm"`（后端：trade_status=pending 且 flow_type=transfer），
 * 以此作为「余额不含本笔」的前端判据（读侧口径见业务规则 rule-cash）。
 */
export function projectedBalance(row: CashFlowRow): number | null {
  if (row.settled || row.is_override) return null;
  if (row.action.kind !== "confirm") return null;
  if (row.platform_end_of_day_balance === null || row.platform_end_of_day_balance === undefined) {
    return null;
  }
  return toAmount(row.platform_end_of_day_balance) + toAmount(row.amount);
}

/**
 * 展示层把后端 4 位小数的裸数字文本收敛为 2 位货币（不改后端契约）：
 * 重估行 `source_sub` = 「当日可用现金（更新前） 92400.0000」→「…¥92,400.00」，
 * 与 mockup 视觉基线一致。只匹配带小数点的数字串（日期用连字符、代码无小数点，均不误伤）。
 */
export function normalizeMoneyText(text: string | null | undefined): string {
  if (!text) return "";
  return text.replace(/-?\d+\.\d+/g, (m) => formatBalanceCurrency(m));
}

/**
 * 时点余额金额（可用现金 / 在途资金 / 平台日终余额 / 对账块期初期末）：符号在 ¥ 前、
 * 非负不补 +。formatCurrency 会把负数渲染成「¥-1,234.00」（符号分居 ¥ 两侧，违
 * visual-spec §12），故余额一律走本函数得到「-¥1,234.00」；正值不带 + 是刻意的——
 * 余额是存量事实，不是流量增减（流量用 formatSignedCurrency 带 ± ）。
 * 空值/非法值 fallback `--`（§12 空值占位；`prev_day_balance` 在交易日历覆盖不足时
 * 为 null，#727 S4）——真 0 仍显示 ¥0.00，不走 fallback。
 */
export function formatBalanceCurrency(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "" || Number.isNaN(Number(value))) {
    return "--";
  }
  const n = Number(value);
  return `${n < 0 ? "-" : ""}${formatCurrency(Math.abs(n))}`;
}

/**
 * 行金额上屏文本（列表 / 卡片 / 弹窗金额行共用，#727 N3）：
 * 重估行是**绝对值**不是流量——带 ± 会读成流入/流出（`+¥5,000.00` 像流入），故走
 * 存量档 formatBalanceCurrency（正数不补 +）；其余行走流量档 formatSignedCurrency。
 */
export function cashFlowAmountText(row: CashFlowRow): string {
  return row.is_override ? formatBalanceCurrency(row.amount) : formatSignedCurrency(row.amount);
}

/**
 * 对账块明细行的裸数字（不带 ¥、带 ± ）——与弹窗内合计/余额的 ¥ 形态分层，
 * 照 mockup `fmtNumber`（§12 概览大字例外同源：紧凑、不与表格内 ¥ 争层级）。
 */
export function formatBareSigned(value: string | number | null | undefined): string {
  const n = toAmount(value);
  const sign = n < 0 ? "-" : n > 0 ? "+" : "";
  return `${sign}${formatNumber(Math.abs(n), 2)}`;
}

/**
 * 弹窗内同日查询的三态判序（#727 L2 S3）：**失败优先于「有缓存」**——`error` 时整块
 * 换成失败态 + 重试，即使 `hasData` 为真也不渲染旧的对账块与「共 N 笔」。理由：写入口
 * 失效触发的重取若失败，缓存里是**改动前**的日终余额，继续渲染等于把旧对账当成当前
 * 结果（本页读侧判序同 `CashFlowsContent` 的 #683C「失败不并入空态」与主列表
 * `isError ? QueryErrorState : …`）。`loading` = 首次取数未落地，同样不得用单行数据兜底。
 */
export function dayQueryNotice(isError: boolean, hasData: boolean): "error" | "loading" | null {
  if (isError) return "error";
  return hasData ? null : "loading";
}
