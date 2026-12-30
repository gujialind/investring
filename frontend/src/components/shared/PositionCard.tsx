"use client";

import { Card, CardContent } from "@/components/ui/card";
import { formatCurrency, formatNav, formatProductCodeLabel, formatReturnRate, formatSharesUnit, getReturnColorClass } from "@/lib/utils";
import CarryForwardMark from "@/components/shared/CarryForwardMark";

interface PositionCardProps {
  productCode: string;
  /** 后端派生显示码（#705）；缺位时按 market 剥后缀兜底 */
  displayCode?: string | null;
  productName?: string;
  market?: string;
  shares?: number;
  costPrice?: number;
  currentPrice?: number;
  marketValue?: number;
  profitLoss?: number;
  profitLossPercent?: number;
  /** #1198：价格沿用名义取价日之前最近已入库净值时为 true */
  carriedForward?: boolean;
  /** #1198：被沿用的实际取价日（仅沿用行非空） */
  actualPriceDate?: string | null;
  onClick?: () => void;
}

export default function PositionCard({
  productCode,
  displayCode,
  productName,
  market,
  shares,
  costPrice,
  currentPrice,
  marketValue,
  profitLoss,
  profitLossPercent,
  carriedForward,
  actualPriceDate,
  onClick,
}: PositionCardProps) {
  // #705 展示用显示码；港互认双码并列（onClick 跳转仍由调用方用原始码）
  const codeLabel = formatProductCodeLabel(displayCode, productCode, market);
  return (
    <Card className="cursor-pointer hover:shadow-md transition-shadow" onClick={onClick}>
      <CardContent className="p-4 space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <p className="font-medium">{productName || codeLabel}</p>
            <p className="text-xs text-muted-foreground">
              {codeLabel}
              {market ? ` | ${market}` : ""}
            </p>
          </div>
          {profitLoss !== undefined && profitLoss !== null && (
            <span
              className={`text-sm font-medium ${
                getReturnColorClass(profitLoss)
              }`}
            >
              {profitLoss >= 0 ? "+" : ""}
              {formatReturnRate(profitLossPercent ?? 0)}
            </span>
          )}
        </div>

        <div className="grid grid-cols-2 gap-2 text-sm">
          {shares !== undefined && (
            <>
              <span className="text-muted-foreground">份额</span>
              <span className="number-cell">{formatSharesUnit(shares)}</span>
            </>
          )}
          {costPrice !== undefined && (
            <>
              <span className="text-muted-foreground">成本价</span>
              <span className="number-cell">{formatNav(costPrice)}</span>
            </>
          )}
          {currentPrice !== undefined && (
            <>
              <span className="text-muted-foreground">当前价</span>
              <span className="number-cell">{formatNav(currentPrice)}</span>
            </>
          )}
          {marketValue !== undefined && (
            <>
              <span className="text-muted-foreground">市值</span>
              <span className="number-cell font-medium">{formatCurrency(marketValue)}</span>
            </>
          )}
          {carriedForward && (
            <>
              <span className="text-muted-foreground">实际取价日</span>
              <span className="number-cell">
                <CarryForwardMark actualPriceDate={actualPriceDate} />
              </span>
            </>
          )}
        </div>
      </CardContent>
    </Card>
  );
}