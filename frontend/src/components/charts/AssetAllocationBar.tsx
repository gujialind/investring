"use client";

import type { AllocationItem } from "@/lib/allocation";
import { cn, formatCompactCurrency, formatCurrency } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";

interface AssetAllocationBarProps {
  items: AllocationItem[];
  variant?: "desktop" | "mobile";
  ledger?: boolean;
}

const ALLOCATION_GRID_COLUMNS = "grid-cols-[minmax(2.5rem,0.8fr)_minmax(1.5rem,1.2fr)_minmax(3rem,0.9fr)_minmax(4.5rem,1.3fr)]";

export default function AssetAllocationBar({ items, variant = "desktop", ledger = false }: AssetAllocationBarProps) {
  const mobile = variant === "mobile";
  const isLedger = ledger && !mobile;
  if (!items.length) {
    return (
      <div className="flex min-h-24 items-center justify-center text-sm text-muted-foreground">
        暂无持仓数据
      </div>
    );
  }

  return (
    <TooltipProvider delayDuration={200}>
      <div
        data-testid="asset-allocation-bar"
        className={cn(
          mobile && "grid grid-cols-[minmax(2.5rem,0.6fr)_minmax(1.5rem,1fr)_max-content] gap-x-2",
          isLedger && "grid grid-cols-[minmax(2.5rem,0.8fr)_minmax(1.5rem,1.2fr)_max-content_max-content] gap-x-3"
        )}
      >
        <div
          className={cn("mb-1 grid items-center text-xs text-muted-foreground", mobile
            ? "col-span-3 grid-cols-subgrid"
            : isLedger ? "col-span-4 grid-cols-subgrid" : `${ALLOCATION_GRID_COLUMNS} gap-0.5`)}
          aria-hidden="true"
        >
          <span>分类</span>
          <span className="flex min-w-6 justify-between">
            <span>0%</span>
            <span>100%</span>
          </span>
          {mobile ? (
            <span className="text-right">金额 / 占比</span>
          ) : (
            <>
              <span className="text-right">占比</span>
              <span className="text-right">金额</span>
            </>
          )}
        </div>
        <div className={mobile ? "col-span-3 grid grid-cols-subgrid gap-y-1" : isLedger ? "col-span-4 grid grid-cols-subgrid" : "space-y-1"}>
          {items.map((item) => {
            const percent = `${item.percent.toFixed(1)}%`;
            const amount = formatCurrency(item.value);
            const meterPercent = Math.min(100, Math.max(0, item.percent));
            const meterProps = {
              role: "meter",
              "aria-label": `${item.key}占比`,
              "aria-valuemin": 0,
              "aria-valuemax": 100,
              "aria-valuenow": meterPercent,
              "aria-valuetext": mobile ? `${item.key}，${percent}，${amount}` : `${percent}，${amount}`,
            };
            const track = (
              <span
                {...(mobile ? meterProps : { "aria-hidden": true })}
                data-testid="asset-allocation-track"
                className="h-2 min-w-6 overflow-hidden rounded-full bg-muted"
              >
                <span
                  data-testid="asset-allocation-fill"
                  className="block h-full rounded-full"
                  style={{ width: `${meterPercent}%`, backgroundColor: item.color }}
                />
              </span>
            );

            if (mobile) {
              return (
                <div
                  key={item.code}
                  data-testid="asset-allocation-row"
                  data-allocation-code={item.code}
                  className="col-span-3 grid grid-cols-subgrid items-center py-1 text-sm"
                >
                  <span className="min-w-0 truncate text-foreground-secondary">{item.key}</span>
                  {track}
                  <Popover>
                    <PopoverTrigger asChild>
                      <Button
                        variant="ghost"
                        className="h-auto min-h-11 min-w-11 flex-col items-end gap-1 p-0 font-normal tabular-nums"
                      >
                        <span className="sr-only">{item.key}，</span>
                        <span data-testid="asset-allocation-amount" className="block whitespace-nowrap underline decoration-dotted underline-offset-4">
                          <span className="min-[400px]:hidden">{formatCompactCurrency(item.value)}</span>
                          <span className="hidden min-[400px]:inline">{amount}</span>
                        </span>
                        <span data-testid="asset-allocation-percent" className="block whitespace-nowrap font-semibold">{percent}</span>
                        <span className="sr-only">，查看完整金额</span>
                      </Button>
                    </PopoverTrigger>
                    <PopoverContent align="end" side="top" aria-label={`${item.key}金额与占比`} className="max-w-[calc(100vw-2rem)]">
                      <div className="font-medium">{item.key}</div>
                      <div className="mt-1 tabular-nums">{amount} · {percent}</div>
                    </PopoverContent>
                  </Popover>
                </div>
              );
            }

            return (
              <Tooltip key={item.code}>
                <TooltipTrigger asChild>
                  <div
                    tabIndex={0}
                    {...meterProps}
                    data-testid="asset-allocation-row"
                    data-allocation-code={item.code}
                    className={cn(
                      "grid w-full items-center py-2 text-sm outline-none transition-colors hover:bg-muted/50 focus-visible:bg-muted/50 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
                      isLedger
                        ? "col-span-4 grid-cols-subgrid border-b border-border last:border-b-0 focus-visible:ring-offset-background"
                        : `${ALLOCATION_GRID_COLUMNS} gap-0.5 rounded-sm focus-visible:ring-offset-card`
                    )}
                  >
                    <span className={cn("min-w-0 text-foreground-secondary", isLedger ? "break-words" : "truncate")}>{item.key}</span>
                    {track}
                    <span data-testid="asset-allocation-percent" className={cn("text-right font-semibold tabular-nums", isLedger && "whitespace-nowrap")}>{percent}</span>
                    <span data-testid="asset-allocation-amount" className={cn("text-right tabular-nums", isLedger ? "whitespace-nowrap" : "min-w-0 truncate")}>{amount}</span>
                  </div>
                </TooltipTrigger>
                <TooltipContent side="top">
                  <div className="font-medium">{item.key}</div>
                  <div className="mt-1 tabular-nums">{amount} · {percent}</div>
                </TooltipContent>
              </Tooltip>
            );
          })}
        </div>
      </div>
    </TooltipProvider>
  );
}
