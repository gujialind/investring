"use client";

import PageHeader from "@/components/shared/PageHeader";

import { useState } from "react";
import { useParams } from "next/navigation";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { formatCurrency, formatSignedCurrency, getReturnColorClass } from "@/lib/utils";
import { RefreshCw } from "lucide-react";
import Link from "next/link";
import { usePositionList } from "@/hooks/usePosition";
import { usePortfolio } from "@/hooks/usePortfolio";
import PositionCard from "@/components/shared/PositionCard";
import LoadingState from "@/components/shared/LoadingState";
import QueryErrorState from "@/components/shared/QueryErrorState";
import CashMarketValueUpdateDialog from "@/components/shared/dialogs/CashMarketValueUpdateDialog";
import type { Position } from "@/types/position";

export default function MobilePositionsPage() {
  const params = useParams();
  const code = params.code as string;

  const {
    data: portfolio,
    isLoading: portfolioLoading,
    isError: portfolioError,
    error: portfolioErr,
    refetch: refetchPortfolio,
  } = usePortfolio(code);
  const {
    data: positionsData,
    isLoading,
    isError: positionsError,
    error: positionsErr,
    refetch: refetchPositions,
  } = usePositionList(code);
  const positions: Position[] = positionsData?.items || [];

  // #595 §4.5：现金市值更新 Dialog 开关
  const [isCashUpdateOpen, setIsCashUpdateOpen] = useState(false);

  const totalMarketValue = positions.reduce((sum, p) => sum + (p.market_value || 0), 0);
  const totalCost = positions.reduce((sum, p) => sum + ((p.shares || 0) * (p.cost_price || 0)), 0);
  const totalProfitLoss = totalMarketValue - totalCost;

  if (portfolioError || positionsError) {
    return (
      <QueryErrorState
        error={portfolioErr ?? positionsErr}
        onRetry={() => {
          refetchPortfolio();
          refetchPositions();
        }}
      />
    );
  }

  if (portfolioLoading || isLoading || !portfolio) {
    return <LoadingState />;
  }

  return (
    <div className="space-y-4 py-4">
      {/* Header */}
      <PageHeader
        variant="mobile"
        crumbs={[
          { href: "/m/portfolio", label: "组合", ariaLabel: "返回组合列表" },
          { href: `/m/portfolio/${code}`, label: portfolio.name, ariaLabel: "返回组合详情" },
        ]}
        title="持仓管理"
        meta={code}
        actions={
        <Button
          variant="outline"
          size="sm"
          data-testid="cash-update-trigger"
          onClick={() => setIsCashUpdateOpen(true)}
        >
          <RefreshCw className="h-4 w-4" />
        </Button>
        }
      />

      {/* Summary Cards */}
      <div className="grid grid-cols-3 gap-2" data-testid="positions-summary">
        <Card>
          <CardContent className="px-1.5 py-3 text-center">
            <div className="text-sm font-bold tabular-nums whitespace-nowrap">{formatCurrency(totalMarketValue)}</div>
            <p className="text-xs text-muted-foreground mt-1">总市值</p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="px-1.5 py-3 text-center">
            <div className="text-sm font-bold tabular-nums whitespace-nowrap">{formatCurrency(totalCost)}</div>
            <p className="text-xs text-muted-foreground mt-1">总成本</p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="px-1.5 py-3 text-center">
            <div className={`text-sm font-bold tabular-nums whitespace-nowrap ${getReturnColorClass(totalProfitLoss)}`}>
              {formatSignedCurrency(totalProfitLoss)}
            </div>
            <p className="text-xs text-muted-foreground mt-1">总收益</p>
          </CardContent>
        </Card>
      </div>

      {/* Positions List */}
      <div className="space-y-3" data-testid="positions-list">
        {positions.length === 0 ? (
          <Card>
            <CardContent className="p-8 text-center text-muted-foreground">
              暂无持仓数据
            </CardContent>
          </Card>
        ) : (
          positions.map((position) => (
            <PositionCard
              key={position.id}
              productCode={position.product_code}
              displayCode={position.display_code}
              productName={position.product_name}
              market={position.market}
              shares={position.shares}
              costPrice={position.cost_price}
              currentPrice={position.unit_price}
              marketValue={position.market_value}
              profitLoss={position.profit_loss}
              profitLossPercent={position.profit_loss_percent}
              carriedForward={position.carried_forward}
              actualPriceDate={position.actual_price_date}
            />
          ))
        )}
      </div>

      {/* Action Buttons */}
      <div className="space-y-2">
        <Link href={`/m/portfolio/${code}/trades`}>
          <Button className="w-full">
            调仓交易
          </Button>
        </Link>
      </div>

      {/* #595 §4.5：现金市值更新共享 Dialog */}
      <CashMarketValueUpdateDialog
        portfolioCode={code}
        open={isCashUpdateOpen}
        onOpenChange={setIsCashUpdateOpen}
      />
    </div>
  );
}
