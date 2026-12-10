import type { NavBasis } from "@/lib/api/product";
import type { ProductMarketSummary, ProductReturnReason } from "@/types/product";

export interface NavBasisLabels {
  curveTitle: string;
  returnsTitle: string;
  note: string | null;
}

const ACCUMULATED_LABELS: NavBasisLabels = {
  curveTitle: "累计净值走势",
  returnsTitle: "区间收益率",
  note: "按累计净值比值计算，非严格分红再投资总回报；区间收益非年化",
};

export function navBasisLabels(
  basis: NavBasis | undefined,
  market: string | undefined
): NavBasisLabels {
  if (basis !== "unit") {
    return basis === undefined ? { ...ACCUMULATED_LABELS, note: null } : ACCUMULATED_LABELS;
  }
  if (market === "CN_EXCHANGE") {
    return {
      curveTitle: "收盘价走势（市价）",
      returnsTitle: "区间收益率（市价）",
      note: "按二级市场收盘价比值计算，含折溢价、不含分红再投资；区间收益非年化",
    };
  }
  return {
    curveTitle: "单位净值走势",
    returnsTitle: "区间收益率",
    note: "按单位净值比值计算，不含分红再投资；区间收益非年化",
  };
}

export function productReturnBasisLabel(basis: ProductMarketSummary["return_basis"] | undefined): string {
  switch (basis) {
    case "accumulated": return "累计净值";
    case "unit": return "单位净值（不含分红再投资）";
    case "price": return "收盘价（市价，含折溢价，不含分红再投资）";
    default: return "暂无可用收益口径";
  }
}

export function productReturnReasonLabel(reason: ProductReturnReason | null): string | null {
  switch (reason) {
    case "missing": return "暂无行情";
    case "history_insufficient": return "历史不足";
    case "not_applicable": return "不适用";
    case "invalid_base": return "基准无效";
    default: return null;
  }
}
