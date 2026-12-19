"use client";

import { useState } from "react";
import AssetAllocationBar from "@/components/charts/AssetAllocationBar";
import AssetAllocationPie from "@/components/charts/AssetAllocationPie";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { useChartTheme } from "@/hooks/useChartTheme";
import { sortAllocationItems, type AllocationItem } from "@/lib/allocation";
import { cn } from "@/lib/utils";

interface AssetCompositionCardProps {
  items: AllocationItem[];
  variant?: "desktop" | "mobile";
  presentation?: "card" | "ledger";
  forceColumn?: boolean;
  pieHeight?: number;
}

export default function AssetCompositionCard({
  items,
  variant = "desktop",
  presentation = "card",
  forceColumn = false,
  pieHeight = 180,
}: AssetCompositionCardProps) {
  const [view, setView] = useState<"bar" | "pie">("bar");
  const theme = useChartTheme();
  const presentationItems = sortAllocationItems(items, theme);
  const mobile = variant === "mobile";
  const isLedger = presentation === "ledger";
  // 移动保留胶囊分段控件（visual-spec §6 操作收纳差异），下划线式仅桌面账本。
  const underlineTabs = isLedger && !mobile;
  const Container = isLedger ? "section" : Card;
  const Content = isLedger ? "div" : CardContent;

  return (
    <Container
      data-testid="asset-composition-card"
      className={isLedger ? "min-w-0 border-t border-foreground/60 pt-4" : undefined}
    >
      <Content className={isLedger ? undefined : mobile ? "p-4" : "pt-6"}>
        <div className={cn("mb-4 flex items-center justify-between gap-3", isLedger && "flex-wrap")}>
          <h3 className={isLedger ? "text-base font-semibold leading-6" : "text-sm font-medium"}>资产分布</h3>
          <div
            role="group"
            aria-label="资产构成视图"
            className={cn("flex shrink-0", underlineTabs ? "gap-1" : "rounded-md bg-muted p-0.5")}
          >
            <Button
              type="button"
              variant="ghost"
              aria-pressed={view === "bar"}
              data-testid="asset-composition-view-bar"
              onClick={() => setView("bar")}
              className={cn(
                "px-2 text-xs",
                mobile ? "h-9" : "h-8",
                isLedger && !mobile && "rounded-none border-b-2 border-transparent text-muted-foreground",
                view === "bar" && (underlineTabs ? "border-primary text-primary hover:text-primary" : "bg-card text-foreground")
              )}
            >
              条形图
            </Button>
            <Button
              type="button"
              variant="ghost"
              aria-pressed={view === "pie"}
              data-testid="asset-composition-view-pie"
              onClick={() => setView("pie")}
              className={cn(
                "px-2 text-xs",
                mobile ? "h-9" : "h-8",
                isLedger && !mobile && "rounded-none border-b-2 border-transparent text-muted-foreground",
                view === "pie" && (underlineTabs ? "border-primary text-primary hover:text-primary" : "bg-card text-foreground")
              )}
            >
              饼图
            </Button>
          </div>
        </div>
        {view === "bar" ? (
          <AssetAllocationBar items={presentationItems} variant={variant} ledger={isLedger} />
        ) : (
          <AssetAllocationPie
            items={presentationItems}
            height={pieHeight}
            forceColumn={forceColumn || mobile}
          />
        )}
      </Content>
    </Container>
  );
}
