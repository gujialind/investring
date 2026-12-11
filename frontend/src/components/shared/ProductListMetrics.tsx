"use client";

import { Badge } from "@/components/ui/badge";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { DIMENSION_LABELS, RULE_DIMENSIONS } from "@/lib/dimensions";
import { productReturnBasisLabel, productReturnReasonLabel } from "@/lib/navBasis";
import { returnWindowLabel } from "@/lib/returnPeriods";
import { cn, formatDate, formatNav, formatReturnRate, getNumberCellClass, getReturnColorClass } from "@/lib/utils";
import type { AssetClassificationItem } from "@/types/asset-classification";
import type { Product, ProductReturnPeriod } from "@/types/product";

export const PRODUCT_RETURN_PERIODS: { value: ProductReturnPeriod; label: string }[] = [
  { value: "m3", label: returnWindowLabel("m3") },
  { value: "y1", label: returnWindowLabel("y1") },
  { value: "y3", label: returnWindowLabel("y3") },
];

export function ProductClassificationChips({ product, items }: {
  product: Product;
  items: AssetClassificationItem[];
}) {
  const dimensions = ["asset_class", ...RULE_DIMENSIONS] as const;
  const tags = dimensions.flatMap((dimension) => {
    const code = product[`${dimension}_code`];
    if (!code) return [];
    return [{ dimension, name: items.find((item) => item.code === code)?.name ?? "分类待加载" }];
  });
  return (
    <div className="flex flex-wrap gap-1" data-testid="product-classification-chips">
      {tags.length ? tags.map(({ dimension, name }) => (
        <Badge key={dimension} variant="neutral" className="px-1.5 py-0 font-normal" aria-label={`${DIMENSION_LABELS[dimension]}：${name}`}>
          {name}
        </Badge>
      )) : <span className="text-xs text-muted-foreground">未分类</span>}
    </div>
  );
}

export function ProductLatestValue({ product, mobile = false }: { product: Product; mobile?: boolean }) {
  const summary = product.market_summary;
  const virtual = ["CASH", "IN_TRANSIT"].includes(product.product_type);
  if (virtual) return <span className="text-xs text-muted-foreground">不适用</span>;
  const price = summary?.value_basis === "price";
  const date = summary?.latest_value_date;
  const shortDate = date ? formatDate(date).slice(5).replace("-", "/") : "暂无行情";
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          className={cn("rounded-sm text-right focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring", mobile && "inline-flex min-h-11 flex-wrap items-baseline gap-x-2 text-left")}
          aria-label={`查看${product.name}最新行情日期与口径`}
          data-testid="product-latest-value"
        >
          <span className={cn(getNumberCellClass(), "block whitespace-nowrap", mobile && "text-left text-lg")}>{formatNav(summary?.latest_value)}</span>
          <span className="block whitespace-nowrap text-xs text-muted-foreground">
            {date && price && !mobile ? `收盘价 · ${shortDate}` : shortDate}
          </span>
        </button>
      </PopoverTrigger>
      <PopoverContent className="w-80 max-w-[calc(100vw-2rem)] space-y-2 text-sm leading-5.5" data-testid="product-value-info">
        <p className="font-medium">{product.name}</p>
        <p>最新{price ? "收盘价" : "单位净值"}：{formatNav(summary?.latest_value)}</p>
        <p>行情日期：{date ? formatDate(date) : "暂无行情"}</p>
        {price && <p className="text-xs text-muted-foreground">二级市场收盘价，含折溢价，不是基金净值。</p>}
      </PopoverContent>
    </Popover>
  );
}

export function ProductIntervalReturn({ product, period, mobile = false }: {
  product: Product;
  period: ProductReturnPeriod;
  mobile?: boolean;
}) {
  const summary = product.market_summary;
  const virtual = ["CASH", "IN_TRANSIT"].includes(product.product_type);
  if (virtual) return <span className="text-xs text-muted-foreground">不适用</span>;
  const value = summary?.interval_returns[period];
  const reason = value == null ? productReturnReasonLabel(summary?.return_reasons[period] ?? "missing") : null;
  const label = PRODUCT_RETURN_PERIODS.find((item) => item.value === period)?.label;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          className={cn("rounded-sm text-right focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring", mobile && "min-h-11")}
          aria-label={`查看${product.name}${label}收益口径与截止日期`}
          data-testid="product-interval-return"
        >
          <span className={cn(getNumberCellClass(), getReturnColorClass(value), "block whitespace-nowrap", mobile && "text-lg")}>{formatReturnRate(value)}</span>
          {reason && <span className="block text-xs text-muted-foreground">{reason}</span>}
        </button>
      </PopoverTrigger>
      <PopoverContent className="w-80 max-w-[calc(100vw-2rem)] space-y-2 text-sm leading-5.5" data-testid="product-return-info">
        <p className="font-medium">{product.name}</p>
        <p>{label}：{formatReturnRate(value)}</p>
        <p>计算口径：{productReturnBasisLabel(summary?.return_basis)}</p>
        <p>收益截止日：{summary?.return_as_of ? formatDate(summary.return_as_of) : "暂无行情"}</p>
        <p>最新行情日：{summary?.latest_value_date ? formatDate(summary.latest_value_date) : "暂无行情"}</p>
        {reason && <p>{reason}{reason === "历史不足" ? "，不以成立以来收益替代完整区间。" : ""}</p>}
        <p className="text-xs text-muted-foreground">非年化、非组合收益；按所示口径的期末与期初比值计算，不是严格分红再投资总回报，不同口径不宜直接视作等价。</p>
      </PopoverContent>
    </Popover>
  );
}
