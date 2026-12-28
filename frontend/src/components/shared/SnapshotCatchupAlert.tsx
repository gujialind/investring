"use client";

import { AlertTriangle, Info } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { useSnapshotStatus } from "@/hooks/useSnapshot";

/**
 * 快照停更可见提示（issue #906 SPEC §4，#998 按自动快照开关分流，双端共享）。
 *
 * 消费 status 端点的 trailing 缺口 catchup_pending_dates：最新快照日之后至
 * 业务昨日应生成而未生成的 SSE 交易日。非空 → 渲染；正常追平 / 台账型 /
 * 无快照基线（draft）恒空 → 不渲染。修复 A 把悬空产品码挡在 MISSING_NAV 后，
 * 读侧停在最后一条成功快照——本提示让「数字停更」被动可见，不必只靠用户察觉。
 *
 * 分流（#998 A5）：`auto_snapshot_enabled=false` 是「手动维护、本就不该自动推进」，
 * 停更是预期状态，用中性 Alert 只陈述事实并给出手动生成/开启自动快照两个出口；
 * `true` 才保留 destructive 的「请查任务执行日志或尝试重算」。此前对所有停更一律
 * destructive，会把手动维护的组合写成「可能因取价失败/产品行缺失被挡」。
 */
export default function SnapshotCatchupAlert({ portfolioCode }: { portfolioCode: string }) {
  const { data: status } = useSnapshotStatus(portfolioCode);
  const pending = status?.catchup_pending_dates ?? [];
  if (!status || pending.length === 0) return null;

  const latest = status.latest_snapshot_date ?? "--";
  const autoEnabled = status.auto_snapshot_enabled;

  return (
    <Alert
      variant={autoEnabled ? "destructive" : "default"}
      data-testid="snapshot-catchup-alert"
      data-auto-snapshot-enabled={String(autoEnabled)}
    >
      {autoEnabled ? <AlertTriangle className="h-4 w-4" /> : <Info className="h-4 w-4" />}
      <AlertDescription>
        {autoEnabled
          ? `快照停更：最新快照 ${latest}，${pending.length} 个交易日未生成（可能因取价失败/产品行缺失被挡），请查任务执行日志或尝试重算`
          : `自动快照已关闭：最新快照 ${latest}，${pending.length} 个交易日未生成。可手动生成快照，或在组合设置中开启自动快照。`}
      </AlertDescription>
    </Alert>
  );
}
