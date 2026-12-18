"use client";

import { Card, CardContent } from "@/components/ui/card";
import { CalendarDays, Coins, TrendingUp, Wallet } from "lucide-react";
import { formatNav, formatNumber, formatReturnRate, getReturnColorClass, getReturnBgClass, getReturnSoftTextClass, getNumberCellClass, cn } from "@/lib/utils";

interface PortfolioStatsCardsProps {
  /** 总资产（元）：最新快照 total_value，无快照（draft）传 null */
  totalValue: number | null;
  /** 组合净值：最新快照 unit_price，无快照传 null */
  unitPrice: number | null;
  /** 累计收益（元，红涨绿跌）：总资产 − 净投入，无快照传 null */
  totalProfit: number | null;
  /** 运行天数：首末快照间隔，无快照传 null */
  holdingDays: number | null;
  /** 累计收益率（%）：总资产卡涨跌 soft chip（#904 P0b，双端同增 §6）；无快照传 null */
  cumulativeReturn?: number | null;
  /** 最新快照相对前序快照的日涨跌率（%）；无有效连续基准传 null */
  dailyReturn?: number | null;
  /** desktop: 标题左/图标右的大卡片；mobile: 2×2 紧凑卡片 */
  variant?: "desktop" | "mobile";
  presentation?: "card" | "ledger";
}

function formatProfitAmount(value: number | null): string {
  if (value === null || value === undefined) return "--";
  const sign = value > 0 ? "+" : "";
  return `${sign}${formatNumber(value)}`;
}

/**
 * 组合详情页 4 项统计卡片（issue #99）：
 * 总资产（元）/ 净值 / 累计收益（元，红涨绿跌）/ 运行天数。
 * 桌面端与移动端共用同一数据源，仅布局通过 variant 区分。
 */
export default function PortfolioStatsCards({
  totalValue,
  unitPrice,
  totalProfit,
  holdingDays,
  cumulativeReturn = null,
  dailyReturn = null,
  variant = "desktop",
  presentation = "card",
}: PortfolioStatsCardsProps) {
  const items = [
    {
      key: "总资产",
      id: "total_value",
      unit: "元",
      icon: Wallet,
      value: totalValue === null ? "--" : formatNumber(totalValue),
      valueCls: "",
      chip: cumulativeReturn,
      chipTestId: "portfolio-stat-return-chip",
      chipLabel: "累计收益率",
    },
    {
      key: "净值",
      id: "nav",
      icon: TrendingUp,
      value: unitPrice === null ? "--" : formatNav(unitPrice),
      valueCls: "",
      chip: dailyReturn,
      chipTestId: "portfolio-stat-daily-return-chip",
      chipLabel: "快照日涨跌率",
    },
    {
      key: "累计收益",
      id: "profit",
      unit: "元",
      icon: Coins,
      value: formatProfitAmount(totalProfit),
      valueCls: totalProfit === null ? "" : getReturnColorClass(totalProfit),
      chip: null as number | null,
      chipTestId: null,
      chipLabel: null,
    },
    {
      key: "运行天数",
      id: "holding_days",
      icon: CalendarDays,
      value: holdingDays === null ? "--" : `${formatNumber(holdingDays, 0)} 天`,
      valueCls: "",
      chip: null as number | null,
      chipTestId: null,
      chipLabel: null,
    },
  ];

  const chipOf = (chip: number | null, testId?: string | null, label?: string | null) =>
    chip === null || chip === undefined ? null : (
      <span
        data-testid={testId ?? undefined}
        role="img"
        aria-label={label ? `${label} ${formatReturnRate(chip)}` : formatReturnRate(chip)}
        className={cn(
          "inline-flex items-center rounded-full px-2 text-xs font-medium",
          getReturnBgClass(chip),
          getReturnSoftTextClass(chip),
        )}
      >
        {formatReturnRate(chip)}
      </span>
    );

  if (variant === "mobile" && presentation !== "ledger") {
    // 移动维持登记档（text-lg font-bold tabular-nums，#725/#730）：mono 化需连带
    // wideValue 串长降列逻辑（现金流水页先例），留 P0b 后续批，避免窄卡溢出回归。
    return (
      <div className="grid grid-cols-2 gap-3" data-testid="portfolio-stat-grid">
        {items.map((item) => (
          <Card key={item.key}>
            <CardContent className="p-3">
              <div className="mb-1 flex items-center gap-2">
                <item.icon className="h-4 w-4 text-muted-foreground" />
                <span className="text-xs text-muted-foreground">{item.key}</span>
              </div>
              <div className="flex flex-col items-start gap-1">
                <div
                  className={`text-lg font-bold tabular-nums ${item.valueCls}`}
                  data-testid={`portfolio-stat-${item.id}`}
                >
                  {item.value}
                </div>
                {chipOf(item.chip, item.chipTestId, item.chipLabel)}
              </div>
            </CardContent>
          </Card>
        ))}
      </div>
    );
  }

  if (variant === "mobile") {
    // 移动账本条带（#1141）：2×2 固定列，金额保持移动登记档（text-lg），不升桌面 text-2xl。
    // 值→flex-col→格 三层嵌套是 regression measureStatGrid 的取盒契约，不得改层级。
    return (
      <section className="min-w-0 border-t border-foreground/60 pt-4">
        <h3 className="mb-3 text-base font-semibold leading-6">组合摘要</h3>
        <div
          className="grid grid-cols-2 border-b border-foreground/60"
          data-testid="portfolio-stat-grid"
        >
          {items.map((item) => (
            <div
              key={item.key}
              className="min-w-0 border-border px-3 py-3 even:border-l [&:nth-child(n+3)]:border-t"
            >
              <div className="flex items-center justify-between pb-2">
                <span className="text-xs text-muted-foreground">{item.key}{item.unit && `（${item.unit}）`}</span>
                <item.icon className="h-4 w-4 text-muted-foreground" />
              </div>
              <div className="flex flex-col items-start gap-1">
                <div
                  className={`text-lg font-bold tabular-nums ${item.valueCls}`}
                  data-testid={`portfolio-stat-${item.id}`}
                >
                  {item.value}
                </div>
                {chipOf(item.chip, item.chipTestId, item.chipLabel)}
              </div>
            </div>
          ))}
        </div>
      </section>
    );
  }

  if (presentation === "ledger") {
    return (
      <section className="@container min-w-0 border-t border-foreground/60 pt-4">
        <h3 className="mb-4 text-base font-semibold leading-6">组合摘要</h3>
        <div
          className="grid gap-x-4 border-b border-foreground/60 md:grid-cols-2 @min-[928px]:grid-cols-4"
          data-testid="portfolio-stat-grid"
        >
          {items.map((item) => (
            <div
              key={item.key}
              className="min-w-0 border-border px-4 py-4 md:even:border-l @min-[928px]:[&:not(:first-child)]:border-l"
            >
              <div className="flex items-center justify-between pb-2">
                <span className="text-xs text-muted-foreground">{item.key}{item.unit && `（${item.unit}）`}</span>
                <item.icon className="h-4 w-4 text-muted-foreground" />
              </div>
              <div className="flex flex-col items-start gap-1">
                <div
                  className={cn(getNumberCellClass(), "text-left whitespace-nowrap text-2xl font-semibold", item.valueCls)}
                  data-testid={`portfolio-stat-${item.id}`}
                >
                  {item.value}
                </div>
                {chipOf(item.chip, item.chipTestId, item.chipLabel)}
              </div>
            </div>
          ))}
        </div>
      </section>
    );
  }

  return (
    // 桌面列数按**容器宽**取（#774，口径同 #772 的现金流水页概览卡）：主数值是不在串内断行的
    // 单行墨迹（#904 P0b 起走 font-mono，15 字符实测 216.05px，与现金流水页同墨迹），
    // 而 grid 轨道 minmax(0,1fr) 可被压到墨迹之下 → 邻卡数字相碰。
    // 同排墨迹间隙 = 轨道 + gap-4 − 墨迹（卡自带的边框与 p-6 在相邻两侧相消），
    // 故四列不相碰要求容器 ≥ 4×(216.05 − 16) + 3×16 ≈ 848：与现金流水页同阈值。
    // @container 须挂在栅格的**父**元素上：容器查询按最近祖先容器求值，挂在栅格自身不生效。
    <div className="@container">
      <div
        className="grid gap-4 md:grid-cols-2 @min-[848px]:grid-cols-4"
        data-testid="portfolio-stat-grid"
      >
        {items.map((item) => (
          <Card key={item.key}>
            <CardContent className="pt-6">
              <div className="flex flex-row items-center justify-between pb-2">
                <span className="text-xs text-muted-foreground">{item.key}</span>
                <item.icon className="h-4 w-4 text-muted-foreground" />
              </div>
              <div className="flex flex-col items-start gap-1">
                <div
                  className={cn(getNumberCellClass(), "text-left whitespace-nowrap text-2xl font-semibold", item.valueCls)}
                  data-testid={`portfolio-stat-${item.id}`}
                >
                  {item.value}
                </div>
                {chipOf(item.chip, item.chipTestId, item.chipLabel)}
              </div>
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}
