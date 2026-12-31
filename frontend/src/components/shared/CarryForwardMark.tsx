import { Badge } from "@/components/ui/badge";
import { formatDate } from "@/lib/utils";

interface CarryForwardMarkProps {
  /** 被沿用的实际取价日（`portfolio_position.actual_price_date`，仅沿用行非空） */
  actualPriceDate?: string | null;
}

/**
 * 沿用标记（#1198）：该持仓行的价格不是名义取价日的净值，而是沿用之前最近一个已入库净值。
 *
 * 只在 `carried_forward` 为真时由调用方渲染；双端共用同一文案与日期格式，避免桌面表格与
 * 移动卡片各写一份（visual-spec §19.10 双端同语义）。徽章取 `warning`：沿用是「需关注」的
 * 口径警示而非失败（visual-spec §1.3），不占涨跌色。
 */
export default function CarryForwardMark({ actualPriceDate }: CarryForwardMarkProps) {
  return (
    <span
      data-testid="carry-forward-mark"
      className="inline-flex items-center gap-1 whitespace-nowrap text-xs text-muted-foreground"
    >
      <Badge variant="warning">沿用</Badge>
      {formatDate(actualPriceDate ?? "")}
    </span>
  );
}
