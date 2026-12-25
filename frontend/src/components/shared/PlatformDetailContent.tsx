"use client";

import PageHeader from "@/components/shared/PageHeader";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Settings2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import LoadingState from "@/components/shared/LoadingState";
import EmptyState from "@/components/shared/EmptyState";
import QueryErrorState from "@/components/shared/QueryErrorState";
import HoldingProductCard from "./HoldingProductCard";
import DividendConfigDialog from "./DividendConfigDialog";
import RowActionButton from "./RowActionButton";
import { tradeDirectionColors } from "@/lib/colors";
import { useChartTheme } from "@/hooks/useChartTheme";
import { CASH_PRODUCT_CODE } from "@/lib/allocation";
import { formatHoldingProfit, holdingSnapshotMmdd } from "@/lib/holdings";
import {
  groupTradeRows,
  cashRowLabel,
  cashSubMeta,
  cashLegArrived,
  isCashLeg,
  tradeCardDetailLine,
} from "@/lib/tradePairs";
import {
  cn,
  formatCurrency,
  formatDate,
  formatProductCodeLabel,
  formatSignedCurrency,
  getNumberCellClass,
  getReturnColorClass,
  getStatusBadgeVariant,
  getTradeStatusLabel,
  largestRemainderPercents,
} from "@/lib/utils";
import { useHoldingsByProduct, useHoldingsByPlatform } from "@/hooks/usePosition";
import { usePortfolio } from "@/hooks/usePortfolio";
import { useTradeList } from "@/hooks/useTrade";
import { usePlatformList } from "@/hooks/usePlatform";
import type { Trade } from "@/types/trade";

const TRADE_TYPE_LABELS: Record<string, string> = { buy: "买入", sell: "卖出" };

interface PlatformDetailContentProps {
  basePath: string;
  variant: "desktop" | "mobile";
}

/**
 * #595 步骤④ 平台详情页（M4/D4，双端共享）：
 * 概览 → 操作行（买入/卖出/事件，trades 平台预填）→ 持仓明细（该平台产品行 + 现金行）→ 交易记录。
 * 数据源：holdings/by-product（按 platforms 含本平台过滤）+ holdings/by-platform（概览指标）+
 * trades 列表 platform_code 过滤。
 * 交易记录经 groupTradeRows 结对展示（CASH 腿折叠为子行，与 TradesContent 同口径）。
 */
export default function PlatformDetailContent({ basePath, variant }: PlatformDetailContentProps) {
  const theme = useChartTheme();
  const params = useParams();
  const portfolioCode = params.code as string;
  const platformCode = params.platformCode as string;
  const {
    data: portfolio,
    isLoading: portfolioLoading,
    isError: portfolioError,
    error: portfolioErr,
    refetch: refetchPortfolio,
  } = usePortfolio(portfolioCode);
  const isMobile = variant === "mobile";

  // #887：CN_OTC 持仓行分红方式配置入口（A14/R10：仅 CN_OTC 出现，HK/场内无入口）
  const [configTarget, setConfigTarget] = useState<
    { productCode: string; market: string; productName?: string } | null
  >(null);

  const { data: productData, isLoading: productLoading, isError: productError, error: productErr, refetch: refetchProduct } =
    useHoldingsByProduct(portfolioCode);
  const { data: platformData, isLoading: platformLoading, isError: platformError, error: platformErr, refetch: refetchPlatform } =
    useHoldingsByPlatform(portfolioCode);

  const platform = platformData?.platforms.find(
    (p) => p.platform_code === platformCode
  );

  // 过滤出包含本平台的非现金产品
  const platformProducts = useMemo(() => {
    if (!productData) return [];
    return productData.products.filter((p) => {
      if (p.product_code === CASH_PRODUCT_CODE) return false;
      return p.platforms.some((s) => s.platform_code === platformCode);
    });
  }, [productData, platformCode]);

  // 本平台现金切片
  const cashProduct = useMemo(() => {
    if (!productData) return null;
    const cash = productData.products.find((p) => p.product_code === CASH_PRODUCT_CODE);
    if (!cash) return null;
    const slice = cash.platforms.find((s) => s.platform_code === platformCode);
    return slice ? { ...cash, _slice: slice } : null;
  }, [productData, platformCode]);

  // 行级占比（最大余数法，§4）
  const productPercents = useMemo(() => {
    const values = platformProducts.map((p) => {
      const slice = p.platforms.find((s) => s.platform_code === platformCode);
      return slice?.market_value ?? 0;
    });
    if (cashProduct?._slice) values.push(cashProduct._slice.market_value);
    return largestRemainderPercents(values);
  }, [platformProducts, cashProduct, platformCode]);

  const {
    data: tradesData,
    isError: tradesError,
    error: tradesErr,
    refetch: refetchTrades,
  } = useTradeList({
    portfolio_code: portfolioCode,
    platform_code: platformCode,
    page: 1,
    page_size: 5,
  });

  // 对手平台名（#719）：平台间转移的现金腿只在本平台出现，副行要说清「转到哪个平台」，
  // 而本平台页拿不到对手平台的名字 → 与 ProductDetailContent 同口径按 code→name 映射，
  // 映射缺失时由 tradeCardDetailLine 内部的对手腿文案回退显示平台码
  const { data: platformsData } = usePlatformList({ page_size: 100 });
  const platformNameMap = useMemo(
    () => new Map((platformsData?.items ?? []).map((p) => [p.code, p.name])),
    [platformsData?.items]
  );

  if (portfolioError) {
    return <QueryErrorState error={portfolioErr} onRetry={refetchPortfolio} />;
  }
  if (portfolioLoading || !portfolio) {
    return <LoadingState />;
  }

  const isLoading = productLoading || platformLoading;
  const isError = productError || platformError;

  if (isLoading) return <LoadingState />;
  if (isError) {
    return (
      <QueryErrorState
        error={productErr ?? platformErr}
        onRetry={() => {
          refetchProduct();
          refetchPlatform();
        }}
      />
    );
  }
  if (!platform) {
    return (
      <EmptyState
        message="未找到该平台持仓"
        description="平台可能无持仓或不属于当前组合"
      />
    );
  }

  const snapshotDate = productData?.snapshot_date ?? platformData?.snapshot_date;
  const snapshotMmdd = holdingSnapshotMmdd(snapshotDate);
  const tradesLink = `${basePath}/${portfolioCode}/trades?platform=${encodeURIComponent(platformCode)}`;
  // #646：操作行「事件」落事件录入页（原 href 是不带参数的裸 tradesLink，与「查看全部」
  // 完全相同，跳到没有事件录入的调仓列表）
  const eventsLink = `${basePath}/${portfolioCode}/share-change-events?platform=${encodeURIComponent(platformCode)}&action=create`;

  // 在途资金口径披露（#641 恢复首轮 S5）：概览市值含本平台在途、下方持仓明细
  // 不含——数字取本平台平台卡的 in_transit_market_value，不得借组合级字段
  //（PR #639 B2 教训：组合级的数会把 A 平台的在途写到 B 平台名下）
  const inTransitValue = platform.in_transit_market_value ?? 0;

  const overview = (
    <section data-testid="platform-overview-card" className="border-b border-foreground/20 pb-3">
      <div>
        <div className="flex items-center justify-between text-sm text-muted-foreground">
          <span>持仓市值</span>
          <span>最新快照 {snapshotDate ? formatDate(snapshotDate) : "--"}</span>
        </div>
        {/* 统计卡主数值与标签同侧左对齐（visual-spec §5，#729）：helper 供数字形态，
            text-left 经 twMerge 覆盖其表格专用右对齐；不直接挂自带 text-right 的 number-cell utility */}
        <div
          data-testid="overview-market-value"
          className={cn(getNumberCellClass(), "text-left whitespace-nowrap font-semibold text-2xl mt-1")}
        >
          {formatCurrency(platform.market_value)}
        </div>
        <div className={cn(
          "mt-3 grid [&>div]:min-w-0 [&>div]:border-foreground/15 [&>div]:p-3",
          isMobile
            ? "grid-cols-2 [&>div:nth-child(even)]:border-l [&>div:nth-child(n+3)]:border-t [&>div:nth-child(odd)]:pl-0"
            : "grid-cols-4 [&>div+div]:border-l [&>div:first-child]:pl-0",
        )}>
          <div>
            <div className="text-sm text-muted-foreground">持有收益</div>
            <div className={`text-sm font-medium tabular-nums ${getReturnColorClass(platform.holding_profit)}`}>
              {formatSignedCurrency(platform.holding_profit)}
            </div>
          </div>
          <div>
            <div className="text-sm text-muted-foreground">最新快照现金</div>
            <div className="text-sm font-medium tabular-nums">
              {formatCurrency(platform.cash_balance)}
            </div>
          </div>
          <div>
            <div className="text-sm text-muted-foreground">持仓产品数</div>
            <div className="text-sm font-medium tabular-nums">
              {platform.product_count}
            </div>
          </div>
          <div>
            <div className="text-sm text-muted-foreground">占组合比</div>
            <div className="text-sm font-medium tabular-nums">
              {platform.ratio !== null && platform.ratio !== undefined
                ? `${(platform.ratio * 100).toFixed(1)}%`
                : "--"}
            </div>
          </div>
        </div>
      </div>
    </section>
  );

  const actionRow = (
    <div className="flex gap-2" data-testid="platform-action-row">
      <Button asChild className="flex-1">
        <Link href={`${tradesLink}&trade_type=buy&action=create`}>买入</Link>
      </Button>
      <Button asChild variant="outline" className="flex-1">
        <Link href={`${tradesLink}&trade_type=sell&action=create`}>卖出</Link>
      </Button>
      <Button asChild variant="outline" className="flex-1">
        <Link href={eventsLink}>事件</Link>
      </Button>
    </div>
  );

  const holdingsSection = (
    <section data-testid="platform-holdings-section" className="border-t-2 border-foreground pt-4">
      <h3 className="text-base font-semibold leading-6">持仓明细</h3>
      {platformProducts.length === 0 && !cashProduct ? (
        <p className="mt-3 text-sm text-muted-foreground">暂无持仓</p>
      ) : (
        <>
          <div className="mt-2 divide-y divide-border">
            {platformProducts.map((p, i) => {
              const slice = p.platforms.find((s) => s.platform_code === platformCode)!;
              // N1：slice 由 filter 保证存在，直接取切片字段（null 交给格式化函数 → "--"）
              const cardProduct = {
                ...p,
                market_value: slice.market_value,
                shares: slice.shares,
                holding_profit: slice.holding_profit,
                cumulative_profit: slice.cumulative_profit,
                daily_profit: slice.daily_profit,
              };
              return (
                <div key={`${p.product_code}-${p.market}`} className="space-y-1">
                  <HoldingProductCard
                    surface="row"
                    product={cardProduct}
                    percent={productPercents[i] ?? 0}
                    snapshotDate={snapshotDate}
                    href={`${basePath}/${portfolioCode}/platforms/${platformCode}/products/${encodeURIComponent(p.product_code)}?market=${encodeURIComponent(p.market)}`}
                  />
                  {p.market === "CN_OTC" && (
                    <RowActionButton
                      icon={Settings2}
                      label="分红方式"
                      testId={`dividend-config-entry-${p.product_code}`}
                      onClick={() => setConfigTarget({ productCode: p.product_code, market: p.market, productName: p.product_name ?? undefined })}
                    />
                  )}
                </div>
              );
            })}
            {cashProduct && (
              <Link
                href={`${basePath}/${portfolioCode}/platforms/${platformCode}/products/${CASH_PRODUCT_CODE}?market=`}
                className="block hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <div
                  data-testid="platform-cash-card"
                  className="py-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-semibold">现金</span>
                    <span className="text-xs number-cell text-muted-foreground">
                      {productPercents[platformProducts.length]?.toFixed(1) ?? "0.0"}%
                    </span>
                  </div>
                  <div
                    data-testid="platform-cash-balance-row"
                    className="mt-2 flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5"
                  >
                    <span className="text-xs text-muted-foreground whitespace-nowrap">最新快照现金</span>
                    <span
                      data-testid="platform-cash-balance-value"
                      className="ml-auto text-lg font-bold number-cell text-foreground"
                    >
                      {formatCurrency(cashProduct._slice.cash_amount ?? cashProduct._slice.market_value)}
                    </span>
                  </div>
                  <div className="mt-2.5 flex border-t border-border pt-2.5">
                    <div className="flex-1 min-w-0">
                      <div className="flex h-11 items-center text-xs text-muted-foreground">累计收益</div>
                      <div
                        data-testid="total-profit-value"
                        className={`mt-0.5 text-sm font-bold tabular-nums whitespace-nowrap ${getReturnColorClass(
                          cashProduct._slice.cumulative_profit
                        )}`}
                      >
                        {formatHoldingProfit(cashProduct._slice.cumulative_profit)}
                      </div>
                    </div>
                    <div className="flex-1 min-w-0">
                      <div className="flex h-11 items-center text-xs text-muted-foreground">
                        最新收益{snapshotMmdd ? `(${snapshotMmdd})` : ""}
                      </div>
                      <div
                        data-testid="daily-profit-value"
                        className={`mt-0.5 text-sm font-bold tabular-nums whitespace-nowrap ${getReturnColorClass(
                          cashProduct._slice.daily_profit
                        )}`}
                      >
                        {formatHoldingProfit(cashProduct._slice.daily_profit)}
                      </div>
                    </div>
                  </div>
                </div>
              </Link>
            )}
          </div>
          {/* S5/#641：在途资金口径说明——概览市值含在途，明细卡片不含。
              testid 供 E2E 按元素断言（#654 L2 S2：整段 toContainText 将来可能变松） */}
          {inTransitValue > 0 && (
            <p data-testid="platform-in-transit-note" className="mt-2 text-xs text-muted-foreground">
              *持仓市值含在途资金 ¥{formatCurrency(inTransitValue).replace("¥", "")}，上方持仓不含在途
            </p>
          )}
        </>
      )}
    </section>
  );

  const tradeRows = groupTradeRows(tradesData?.items ?? []);

  // R4-N2：主行 JSX 提取为局部函数，pair 主行与 single 行共用（同 TradesContent renderMainRow 模式）
  const renderTradeMainRow = (trade: Trade) => (
    <div className="flex items-center justify-between gap-2">
      <div className="min-w-0">
        <div className="flex items-center gap-1.5 text-sm">
          <span
            className="h-1.5 w-1.5 shrink-0 rounded-full"
            style={{ background: tradeDirectionColors(theme)[trade.trade_type === "buy" ? "buy" : "sell"] }}
          />
          <span className="truncate">
            {/* 现金行走资金流向标注（#719）：本页取数只按平台，平台名恒等于页头，
                故不带平台后缀；来源口径（cashOrphanLabel）留给列表主行 */}
            {isCashLeg(trade)
              ? cashRowLabel(trade)
              : `${TRADE_TYPE_LABELS[trade.trade_type] ?? trade.trade_type} · ${trade.product_name ?? formatProductCodeLabel(trade.display_code, trade.product_code, trade.market)}`}
          </span>
        </div>
        <div className="truncate text-xs text-muted-foreground tabular-nums">
          {tradeCardDetailLine(trade, platformNameMap)}
        </div>
      </div>
      <div className="flex shrink-0 flex-col items-end gap-0.5">
        <span className="text-sm font-medium number-cell">
          {formatCurrency(trade.amount)}
        </span>
        <Badge variant={getStatusBadgeVariant(trade.status)}>
          {getTradeStatusLabel(trade.status)}
        </Badge>
      </div>
    </div>
  );

  const tradesCard = (
    <section className="border-t border-foreground/20 pt-4" data-testid="platform-trades-card">
      <div className="flex items-center justify-between">
        <h3 className="text-base font-semibold leading-6">交易记录</h3>
        <Link href={tradesLink} className="text-sm text-primary hover:underline">
          查看全部
        </Link>
      </div>
      {tradesError ? (
        <QueryErrorState error={tradesErr} onRetry={refetchTrades} className="mt-3" />
      ) : tradeRows.length === 0 ? (
        <p className="mt-3 text-sm text-muted-foreground">暂无交易记录</p>
      ) : (
        <ul className="mt-2">
          {tradeRows.map((row) => {
            const trade = row.kind === "pair" ? row.main : row.trade;
            // 结对子行只渲**现金**子行（配对腿的资金流向）。对手腿是基金腿时不另起一行——
            // 现金主行的副行已由 tradeCardDetailLine 带出「↳ 对手腿」（#719 卡片形态：一行读完来源与去处）
            const cashSub = row.kind === "pair" && isCashLeg(row.sub) ? row.sub : null;
            const meta = cashSub ? cashSubMeta(trade, { arrived: cashLegArrived(cashSub) }) : null;
            return (
              <li
                key={trade.id}
                data-testid="platform-trade-row"
                className="border-t border-border py-2 first:border-t-0"
              >
                {renderTradeMainRow(trade)}
                {cashSub && meta && (
                  /* 子行（配对现金腿） */
                  <div className="mt-1 flex items-center justify-between gap-2 pl-3">
                    <span className="text-xs text-muted-foreground">
                      {meta.label}{meta.sign === "+" ? ` +${formatCurrency(cashSub.amount ?? 0)}` : ` -${formatCurrency(cashSub.amount ?? 0)}`}
                      {cashSub.confirm_date ? ` · ${formatDate(cashSub.confirm_date)}` : ""}
                    </span>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );

  return (
    <div className={isMobile ? "space-y-4 py-3" : "mx-auto w-full max-w-[1088px] space-y-6 p-6"}>
      <PageHeader
        variant={variant}
        crumbs={[
          { href: basePath, label: "组合", ariaLabel: "返回组合列表" },
          { href: `${basePath}/${portfolioCode}`, label: portfolio.name, ariaLabel: "返回组合详情" },
        ]}
        title={platform.platform_name || platform.platform_code || "--"}
        truncateTitle
        meta={`${platform.platform_code}${platform.platform_type ? ` · ${platform.platform_type}` : ""}`}
      />

      {overview}
      {actionRow}

      {isMobile ? (
        <>
          {holdingsSection}
          {tradesCard}
        </>
      ) : (
        <div className="@container">
          <div className="grid grid-cols-1 gap-4 @min-[800px]:grid-cols-[minmax(0,1fr)_360px]">
            <div className="min-w-0 space-y-6">
              {holdingsSection}
            </div>
            <div className="min-w-0 space-y-6">
              {tradesCard}
            </div>
          </div>
        </div>
      )}

      <DividendConfigDialog
        open={configTarget !== null}
        onOpenChange={(o) => !o && setConfigTarget(null)}
        portfolioCode={portfolioCode}
        platformCode={platformCode}
        productCode={configTarget?.productCode ?? ""}
        market={configTarget?.market ?? ""}
        productName={configTarget?.productName}
      />
    </div>
  );
}
