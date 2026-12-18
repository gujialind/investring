"use client";

import { differenceInCalendarDays } from "date-fns";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Info } from "lucide-react";
import { formatDate, formatReturnRate, getReturnColorClass, parseDateOnly } from "@/lib/utils";
import type { PortfolioPerformance } from "@/types/portfolio";

interface LedgerPerformanceProps {
  data?: PortfolioPerformance;
  variant?: "desktop" | "mobile";
}

function Metric({ label, value, hint, testId }: {
  label: string;
  value: number | null | undefined;
  hint: string;
  testId: string;
}) {
  const hasValue = value != null && Number.isFinite(value);
  return (
    <div className="space-y-1 rounded-lg border p-3">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div data-testid={testId} className={`text-xl font-bold tabular-nums ${getReturnColorClass(hasValue ? value : null)}`}>
        {hasValue ? formatReturnRate(value) : "--"}
      </div>
      <p className="text-xs text-muted-foreground">{hint}</p>
    </div>
  );
}

const TWR_REASONS: Record<string, string> = {
  first_record: "首次估值，尚无前序记录，无法计算累计 TWR。",
  insufficient_history: "估值历史不足，无法计算累计 TWR。",
  invalid_base: "计算基准无效，无法计算累计 TWR。",
  missing_valuation: "计算范围内资金进出缺少同平台同日估值，请核对历史记录。",
  not_applicable: "现金类不适用累计 TWR。",
};

/** 台账只展示 MWR 年化与累计 TWR；不把稀疏估值日理解成零收益日。 */
export default function LedgerPerformance({ data, variant = "desktop" }: LedgerPerformanceProps) {
  const asOf = data?.as_of_date ? parseDateOnly(data.as_of_date) : undefined;
  const age = asOf ? differenceInCalendarDays(new Date(), asOf) : null;
  const twrHint = data?.twr_chained == null
    ? TWR_REASONS[data?.twr_chained_reason ?? ""] ?? (asOf ? "暂无可计算的累计 TWR。" : "暂无估值记录。")
    : "按估值区间串联，扣除本金进出影响；无资金进出的稀疏估值可跨日计算，不补造每日零收益。";

  return (
    <Card data-testid="ledger-performance">
      <CardHeader>
        <CardTitle>台账绩效</CardTitle>
        <CardDescription>
          按实际市值与本金进出计算，不展示净值、波动率或回撤。
          {data?.holding_days != null ? `持有 ${data.holding_days} 天。` : ""}
        </CardDescription>
        <p data-testid="ledger-performance-as-of" className="text-xs text-muted-foreground">
          截至 {asOf ? formatDate(asOf) : "--"}
          {age !== null ? age >= 0 ? ` · ${age}天前更新` : " · 估值日期在未来" : ""}
        </p>
      </CardHeader>
      <CardContent className="space-y-3">
        {data && data.annualization_reliable === false && data.holding_days !== null && (
          <Alert>
            <Info className="h-4 w-4" />
            <AlertDescription>
              持有期仅 {data.holding_days} 天（不足 90 天），年化指标属于大幅外推，仅供参考。
            </AlertDescription>
          </Alert>
        )}
        <div className={variant === "mobile" ? "grid grid-cols-2 gap-2" : "grid grid-cols-2 gap-3"}>
          <Metric
            label="MWR 年化"
            value={data?.mwr}
            testId="ledger-performance-mwr"
            hint="资金加权收益率（XIRR）：按每笔本金进出时点与期末市值求解，衡量实际投入资金的年化回报。"
          />
          <Metric label="累计 TWR" value={data?.twr_chained} testId="ledger-performance-twr" hint={twrHint} />
        </div>
        {data && <p className="text-xs text-muted-foreground">计入本金进出 {data.cash_flow_count} 笔</p>}
      </CardContent>
    </Card>
  );
}
