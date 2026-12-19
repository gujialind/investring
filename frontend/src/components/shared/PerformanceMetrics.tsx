"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { AlertTriangle, Info } from "lucide-react";
import InfoTip from "@/components/shared/InfoTip";
import { cn, formatReturnRate, formatNav, getReturnColorClass } from "@/lib/utils";
import { returnWindowLabel } from "@/lib/returnPeriods";
import type { PortfolioPerformance } from "@/types/portfolio";

interface PerformanceMetricsProps {
  data?: PortfolioPerformance;
  variant?: "desktop" | "mobile";
  presentation?: "card" | "ledger";
}

/** 单个指标格：值 + 名称 + 可选说明气泡 */
function Metric({
  label,
  value,
  hint,
  colored = true,
  ledger = false,
}: {
  label: string;
  value: number | null | undefined;
  hint?: string;
  /** 是否按涨跌着色（回撤/波动率等非收益指标不着色） */
  colored?: boolean;
  ledger?: boolean;
}) {
  const hasValue = value !== null && value !== undefined;
  return (
    <div className={ledger ? "min-w-0 border-b border-border py-4" : "p-3 border rounded-lg"}>
      <div className="flex items-center gap-1 text-xs text-muted-foreground">
        {label}
        {hint && <InfoTip label={`查看${label}说明`} content={hint} />}
      </div>
      <div
        className={cn("mt-1 text-xl font-bold", ledger && "whitespace-nowrap", hasValue && colored ? getReturnColorClass(value) : "")}
      >
        {hasValue ? formatReturnRate(value, 2, colored) : "--"}
      </div>
    </div>
  );
}

/**
 * 组合绩效指标面板（issue #99）：6 项指标。
 *
 * 近6月/近1年/近3年（历史不足窗口期时为 null → “--”）、MWR 年化、最大回撤、
 * 年化波动率。后端仍返回 1m/3m/ytd/twr 等字段，仅 UI 不展示。
 * #944 Phase 7.2：桌面宿主改为通栏绩效段，lg 起三列、窄屏两列。
 */
export default function PerformanceMetrics({ data, variant = "desktop", presentation = "card" }: PerformanceMetricsProps) {
  const isLedger = presentation === "ledger";
  const gridCls = isLedger
    ? variant === "mobile"
      ? "grid grid-cols-2 gap-x-4"
      : "grid grid-cols-2 gap-x-6 lg:grid-cols-3"
    : variant === "mobile"
      ? "grid grid-cols-2 gap-2"
      : "grid grid-cols-2 gap-3 lg:grid-cols-3";
  const Container = isLedger ? "section" : Card;
  const Header = isLedger ? "div" : CardHeader;
  const Content = isLedger ? "div" : CardContent;

  return (
    <Container className={isLedger ? "min-w-0 border-t border-foreground/60 pt-4" : undefined}>
      <Header className={isLedger ? "mb-4 flex flex-col gap-1.5" : undefined}>
        <div className="flex items-center gap-1">
          <CardTitle>绩效指标</CardTitle>
          <InfoTip
            label="查看绩效指标说明"
            content="区间收益与风险指标，历史不足窗口期的区间收益不展示"
          />
        </div>
        {data?.holding_days !== null && data?.holding_days !== undefined && (
          <CardDescription>持有 {data.holding_days} 天</CardDescription>
        )}
      </Header>
      <Content className="space-y-3">
        {/* 净值序列自检失败：说明快照有断层或净值异常，指标可能不可信 */}
        {data?.nav_series_consistent === false && (
          <Alert variant="destructive">
            <AlertTriangle className="h-4 w-4" />
            <AlertDescription>
              净值序列一致性校验未通过（两种 TWR 算法结果不等），请检查快照是否存在断层或异常净值。
            </AlertDescription>
          </Alert>
        )}

        {/* 持有期过短：年化属大幅外推，MWR 尤其容易失真（短期大额申购可换算出数百％） */}
        {data && data.annualization_reliable === false && data.holding_days !== null && (
          <Alert>
            <Info className="h-4 w-4" />
            <AlertDescription>
              持有期仅 {data.holding_days} 天（不足 90 天），年化指标属于大幅外推，仅供参考；累计收益与回撤不受影响。
            </AlertDescription>
          </Alert>
        )}

        <div className={gridCls}>
          <Metric
            ledger={isLedger}
            label={returnWindowLabel("m6")}
            value={data?.return_6m}
            hint="以 6 个月前当日或之后首个快照净值为基准；组合成立不足 6 个月时不展示"
          />
          <Metric
            ledger={isLedger}
            label={returnWindowLabel("y1")}
            value={data?.return_1y}
            hint="以 1 年前当日或之后首个快照净值为基准；组合成立不足 1 年时不展示"
          />
          <Metric
            ledger={isLedger}
            label={returnWindowLabel("y3")}
            value={data?.return_3y}
            hint="以 3 年前当日或之后首个快照净值为基准；组合成立不足 3 年时不展示"
          />
          <Metric
            ledger={isLedger}
            label="MWR 年化"
            value={data?.mwr}
            hint="资金加权收益率（XIRR）：把每笔申赎按发生时点计入现金流求解年化回报，衡量实际投入的钱赚了多少；短期大额申购会使其大幅失真。"
          />
          <Metric
            ledger={isLedger}
            label="最大回撤"
            value={data?.max_drawdown === null || data?.max_drawdown === undefined ? null : -data.max_drawdown}
            hint={
              data?.max_drawdown_peak_date
                ? `历史最高净值到之后最低点的最大跌幅（${data.max_drawdown_peak_date} → ${data.max_drawdown_trough_date}）`
                : "历史最高净值到之后最低点的最大跌幅"
            }
          />
          <Metric
            ledger={isLedger}
            label="年化波动率"
            value={data?.annualized_volatility}
            colored={false}
            hint="日净值收益率的标准差按 252 交易日年化。数值越大净值波动越剧烈。"
          />
        </div>

        {(data?.initial_nav || data?.current_nav) && (
          <div className="flex flex-wrap gap-x-6 gap-y-1 text-xs text-muted-foreground">
            <span>期初净值 {formatNav(data.initial_nav)}</span>
            <span>当前净值 {formatNav(data.current_nav)}</span>
            <span>计入现金流 {data.cash_flow_count} 笔</span>
          </div>
        )}
      </Content>
    </Container>
  );
}
