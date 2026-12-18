"use client";

import Link from "next/link";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import QueryErrorState from "@/components/shared/QueryErrorState";
import { EVENT_TYPE_LABELS } from "@/components/shared/event-confirm-dialog";
import { useSubscriptionList, useTradeList } from "@/hooks/useTrade";
import { useShareChangeEventList } from "@/hooks/useShareChangeEvent";
import { cashRowLabel, isCashLeg } from "@/lib/tradePairs";
import {
  formatCurrency,
  formatDate,
  formatNumber,
  formatProductCodeLabel,
  formatSharesUnit,
} from "@/lib/utils";

const PENDING_PAGE_SIZE = 5;

export default function PortfolioPendingTransactions({
  portfolioCode,
  basePath = "",
  variant = "desktop",
}: {
  portfolioCode: string;
  /** 分端路由前缀（#658 类型契约）：移动传 "/m"，子页链接随之带前缀 */
  basePath?: "" | "/m";
  variant?: "desktop" | "mobile";
}) {
  const params = { portfolio_code: portfolioCode, status: "pending", page: 1, page_size: PENDING_PAGE_SIZE };
  const subscriptionsQuery = useSubscriptionList(params);
  const tradesQuery = useTradeList(params);
  const eventsQuery = useShareChangeEventList(portfolioCode, params);
  const queries = [subscriptionsQuery, tradesQuery, eventsQuery];
  const isLoading = queries.some((query) => query.isPending);
  const isFetching = queries.some((query) => query.isFetching);
  const failedQuery = queries.find((query) => query.isError);
  const subscriptions = subscriptionsQuery.data?.items ?? [];
  const trades = tradesQuery.data?.items ?? [];
  const events = eventsQuery.data?.items ?? [];
  const pageBase = `${basePath}/portfolio/${portfolioCode}`;
  const subscriptionHref = `${pageBase}/subscriptions?status=pending`;
  const tradeHref = `${pageBase}/trades?status=pending`;
  const eventHref = `${pageBase}/share-change-events?status=pending`;
  const total = (subscriptionsQuery.data?.total ?? 0) + (tradesQuery.data?.total ?? 0) + (eventsQuery.data?.total ?? 0);
  const entries = [
    ...subscriptions.map((item) => ({
      key: `subscription-${item.id}`,
      kind: "subscription",
      date: item.apply_date,
      dateLabel: "申请日期",
      title: item.sub_type === "subscribe" ? "申购" : "赎回",
      summary: `投资人 ${item.investor_code} · 平台 ${item.platform_code}`,
      value: item.sub_type === "subscribe" ? formatCurrency(item.amount) : formatSharesUnit(item.shares),
      href: subscriptionHref,
    })),
    ...trades.map((item) => ({
      key: `trade-${item.id}`,
      kind: "trade",
      date: isCashLeg(item) ? item.confirm_date ?? item.trade_date : item.trade_date,
      dateLabel: isCashLeg(item) && item.confirm_date ? "预计确认" : "交易日期",
      title: isCashLeg(item) ? cashRowLabel(item) : `调仓 · ${item.trade_type === "buy" ? "买入" : "卖出"}`,
      summary: [
        item.product_name,
        formatProductCodeLabel(item.display_code, item.product_code, item.market),
        item.platform_code ? `平台 ${item.platform_code}` : undefined,
      ].filter(Boolean).join(" · "),
      value: isCashLeg(item) || item.trade_type === "buy" ? formatCurrency(item.amount) : formatSharesUnit(item.shares),
      href: tradeHref,
    })),
    ...events.map((item) => ({
      key: `event-${item.id}`,
      kind: "event",
      date: item.ex_date,
      dateLabel: "事件日期",
      title: `份额事件 · ${EVENT_TYPE_LABELS[item.event_type] || item.event_type}`,
      summary: [
        item.product_name,
        item.product_code ? formatProductCodeLabel(item.display_code, item.product_code, item.market) : undefined,
        item.platform_code ? `平台 ${item.platform_code}` : undefined,
      ].filter(Boolean).join(" · "),
      value: formatNumber(null),
      href: eventHref,
    })),
  ].sort((a, b) => b.date.localeCompare(a.date) || a.key.localeCompare(b.key));
  const remaining = [
    { kind: "申赎", count: (subscriptionsQuery.data?.total ?? 0) - subscriptions.length, href: subscriptionHref },
    { kind: "调仓", count: (tradesQuery.data?.total ?? 0) - trades.length, href: tradeHref },
    { kind: "份额事件", count: (eventsQuery.data?.total ?? 0) - events.length, href: eventHref },
  ].filter((item) => item.count > 0);

  return (
    <section
      data-testid="portfolio-pending-transactions"
      aria-busy={isFetching}
      className="min-w-0 border-t border-foreground/60 pt-4"
    >
      <div className="mb-4 flex items-center justify-between gap-4">
        <h3 className="text-base font-semibold leading-6">待确认事务</h3>
        {!isLoading && !failedQuery && (
          <span className="text-xs text-muted-foreground">共 {formatNumber(total, 0)} 条</span>
        )}
      </div>
      {failedQuery ? (
        <QueryErrorState
          error={failedQuery.error}
          onRetry={() => { void Promise.all(queries.map((query) => query.refetch())); }}
        />
      ) : isLoading ? (
        <div role="status" className="flex items-center justify-center gap-2 py-8 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" />
          正在加载待确认事务
        </div>
      ) : entries.length === 0 ? (
        <p className="py-8 text-center text-sm text-muted-foreground">暂无待确认事务</p>
      ) : (
        <>
          <ul className="divide-y divide-border">
            {entries.map((entry) => {
              const goHandle = (
                <Button asChild variant="outline" size="sm">
                  <Link href={entry.href} aria-label={`${entry.title}，${entry.date}，去处理`}>去处理</Link>
                </Button>
              );
              return (
                <li
                  key={entry.key}
                  data-testid="portfolio-pending-transaction"
                  data-kind={entry.kind}
                  className={
                    variant === "mobile"
                      ? "flex items-start justify-between gap-3 py-3"
                      : "grid grid-cols-[96px_minmax(0,1fr)_max-content_auto] items-center gap-4 py-3"
                  }
                >
                  {variant === "mobile" ? (
                    <>
                      {/* 移动堆叠行（#1141）：字段与桌面一致不删列，日期并入左列末行 */}
                      <div className="min-w-0 flex-1">
                        <p className="text-sm font-medium">{entry.title}</p>
                        <p className="mt-1 break-words text-xs text-muted-foreground">{entry.summary}</p>
                        <p className="mt-1 text-xs text-muted-foreground">
                          <time dateTime={entry.date}>{formatDate(entry.date)}</time> · {entry.dateLabel}
                        </p>
                      </div>
                      <div className="flex shrink-0 flex-col items-end gap-2">
                        <span className="number-cell text-sm">{entry.value}</span>
                        {goHandle}
                      </div>
                    </>
                  ) : (
                    <>
                      <div className="text-xs text-muted-foreground">
                        <time dateTime={entry.date}>{formatDate(entry.date)}</time>
                        <p className="mt-1">{entry.dateLabel}</p>
                      </div>
                      <div className="min-w-0">
                        <p className="text-sm font-medium">{entry.title}</p>
                        <p className="mt-1 break-words text-xs text-muted-foreground">{entry.summary}</p>
                      </div>
                      <span className="number-cell text-sm">{entry.value}</span>
                      {goHandle}
                    </>
                  )}
                </li>
              );
            })}
          </ul>
          {remaining.length > 0 && (
            <div className="mt-3 border-t border-border pt-3 text-xs text-muted-foreground">
              <p>仅展示各类待确认记录的第一页，其余事务请进入对应页面处理。</p>
              <div className="mt-2 flex flex-wrap gap-x-4 gap-y-2">
                {remaining.map((item) => (
                  <Link key={item.kind} href={item.href} className="font-medium text-primary hover:underline">
                    查看其余 {formatNumber(item.count, 0)} 条{item.kind}
                  </Link>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}
