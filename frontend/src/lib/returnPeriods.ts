import type { NavAnalysisRange, ProductIntervalReturns } from "@/lib/api/product";

/** 区间收益窗口键：即产品详情七窗响应的字段名，新增窗口时标签表必须同步补齐。 */
export type ReturnWindowKey = keyof ProductIntervalReturns;

const RETURN_WINDOW_LABELS: Record<ReturnWindowKey, string> = {
  m1: "近1月",
  m3: "近3月",
  m6: "近6月",
  y1: "近1年",
  y3: "近3年",
  ytd: "今年以来",
  all: "成立以来",
};

/** 区间收益窗口标签单点（#1078）：窗口键 → 紧凑标签。 */
export function returnWindowLabel(key: ReturnWindowKey): string {
  return RETURN_WINDOW_LABELS[key];
}

/** 组合持仓产品业绩五档（#992）；标签仍走 returnWindowLabel 单点。 */
export const HOLDING_RETURN_WINDOWS = ["m1", "m3", "y1", "y3", "ytd"] as const satisfies readonly ReturnWindowKey[];

const NAV_RANGE_WINDOW: Record<NavAnalysisRange, ReturnWindowKey> = {
  "1m": "m1",
  "3m": "m3",
  "6m": "m6",
  "1y": "y1",
};

/** 净值曲线区间 Tab 标签：与同名窗口同标签（曲线按日历月过滤，锚点语义不同）。 */
export function navRangeLabel(range: NavAnalysisRange): string {
  return returnWindowLabel(NAV_RANGE_WINDOW[range]);
}
