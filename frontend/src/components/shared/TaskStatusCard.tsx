"use client";

import { useState } from "react";
import Link from "next/link";
import { Loader2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import QueryErrorState from "@/components/shared/QueryErrorState";
import NavExceptionTodo from "@/components/shared/NavExceptionTodo";
import { useRoleCheck } from "@/hooks/useAuth";
import { usePortfolioList } from "@/hooks/usePortfolio";
import { useLatestTaskExecution } from "@/hooks/useTask";
import {
  EXECUTION_STATUS_LABELS,
  countAutoSnapshotScope,
  formatDurationMs,
  formatExecutionTime,
  summarizeExecutionError,
} from "@/lib/taskStatus";
import { formatNumber, getStatusBadgeVariant } from "@/lib/utils";
import type { TaskExecution } from "@/types/log";

/**
 * 首页任务状态卡（#998，双端共享，admin-only）。
 *
 * 首版只取「最近一次」：两个任务各 page_size=1，不翻页、不按状态筛、不动后端。展示口径：
 * 状态徽章走 getStatusBadgeVariant 单点（partial_success 落 warning，不冒充成功）；
 * 失败摘要归一后截断 120 字符、完整原文放 title 与展开态，不消费 error_stack；
 * 自动快照范围只统计 active kind='nav'，全部关闭时走中性提示，不把「无新增」写成故障。
 */
function logsHref(taskCode: string, isMobile: boolean): string {
  return isMobile
    ? `/m/settings/logs?view=executions&task=${taskCode}`
    : `/settings?tab=logs&view=executions&task=${taskCode}`;
}

function TaskRow({
  taskCode,
  label,
  execution,
  isMobile,
  autoSnapshotDisabled,
}: {
  taskCode: string;
  label: string;
  execution: TaskExecution | undefined;
  isMobile: boolean;
  autoSnapshotDisabled: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const summary = summarizeExecutionError(execution?.error_message);
  const truncated = summary !== null && summary.text !== summary.full;

  return (
    <div
      data-testid="task-status-row"
      data-task-code={taskCode}
      className="border-t border-border pt-3 first:border-t-0 first:pt-0"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className="text-sm font-medium">{label}</span>
          <Badge variant={execution ? getStatusBadgeVariant(execution.status) : "neutral"}>
            {execution
              ? EXECUTION_STATUS_LABELS[execution.status] ?? execution.status
              : "暂无记录"}
          </Badge>
        </div>
        <Link
          href={logsHref(taskCode, isMobile)}
          className="shrink-0 text-sm text-primary hover:underline"
        >
          查看日志
        </Link>
      </div>

      {execution && (
        <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
          <span className="whitespace-nowrap">开始 {formatExecutionTime(execution.started_at)}</span>
          <span className="whitespace-nowrap">结束 {formatExecutionTime(execution.finished_at)}</span>
          <span className="whitespace-nowrap">耗时 {formatDurationMs(execution.duration_ms)}</span>
          <span className="whitespace-nowrap">
            处理 {formatNumber(execution.records_total, 0)} 条
          </span>
          <span className="whitespace-nowrap">
            成功 {formatNumber(execution.records_success, 0)} 条
          </span>
          <span data-testid="task-status-records-failed" className="whitespace-nowrap">
            失败 {formatNumber(execution.records_failed, 0)} 条
          </span>
        </div>
      )}

      {summary && (
        <div className="mt-1">
          <p
            data-testid="task-status-error"
            title={summary.full}
            className="break-words text-xs text-destructive-foreground"
          >
            {expanded ? summary.full : summary.text}
          </p>
          {truncated && (
            <Button
              variant="link"
              size="sm"
              aria-expanded={expanded}
              onClick={() => setExpanded(!expanded)}
            >
              {expanded ? "收起" : "展开"}
            </Button>
          )}
        </div>
      )}

      {execution?.status === "failed" && autoSnapshotDisabled && (
        <p className="mt-1 text-xs text-muted-foreground">
          自动快照未启用，此失败可能来自手动/定时空跑
        </p>
      )}
    </div>
  );
}

function TaskStatusCardBody({ variant }: { variant: "desktop" | "mobile" }) {
  const isMobile = variant === "mobile";
  const navSync = useLatestTaskExecution("nav_sync");
  const snapshotGenerate = useLatestTaskExecution("snapshot_generate");
  const portfolios = usePortfolioList({ status: "active", page_size: 100 });

  const isLoading = navSync.isLoading || snapshotGenerate.isLoading || portfolios.isLoading;
  const error = navSync.error ?? snapshotGenerate.error ?? portfolios.error;
  const busy =
    (navSync.isFetching || snapshotGenerate.isFetching || portfolios.isFetching) && !isLoading;
  const scope = countAutoSnapshotScope(portfolios.data?.items ?? []);
  const rows = [
    { code: "nav_sync", label: "净值同步", execution: navSync.data?.items[0] },
    { code: "snapshot_generate", label: "快照生成", execution: snapshotGenerate.data?.items[0] },
  ];

  return (
    <Card data-testid="task-status-card">
      <CardContent className={isMobile ? "p-3" : "p-6"}>
        <div className="flex items-center justify-between gap-4">
          <h2 className="text-base font-semibold leading-6">任务状态</h2>
          {busy && <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />}
        </div>

        <div className="mt-3" aria-busy={busy ? "true" : "false"}>
          {isLoading ? (
            <div className="flex items-center justify-center py-8 text-muted-foreground">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              加载中...
            </div>
          ) : error ? (
            <QueryErrorState
              error={error}
              onRetry={() => {
                void navSync.refetch();
                void snapshotGenerate.refetch();
                void portfolios.refetch();
              }}
              className="py-4 text-center"
            />
          ) : (
            <div className="space-y-3">
              {rows.map((row) => (
                <TaskRow
                  key={row.code}
                  taskCode={row.code}
                  label={row.label}
                  execution={row.execution}
                  isMobile={isMobile}
                  autoSnapshotDisabled={row.code === "snapshot_generate" && scope.enabled === 0}
                />
              ))}
              <p
                data-testid="task-status-scope"
                className="border-t border-border pt-3 text-sm text-muted-foreground"
              >
                {scope.enabled === 0
                  ? "自动快照未启用（手动维护）"
                  : `自动快照：${formatNumber(scope.enabled, 0)} 个开启 / ${formatNumber(scope.disabled, 0)} 个关闭`}
              </p>
              {/* #1198 PR2：取价例外待办（无候选即不渲染），与任务状态同属 admin-only 区块 */}
              <NavExceptionTodo className="border-t border-border pt-3" />
            </div>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

export default function TaskStatusCard({
  variant = "desktop",
}: {
  variant?: "desktop" | "mobile";
}) {
  const { isAdmin } = useRoleCheck();
  // A1：viewer 不渲染卡片，也不发起 executions / 组合列表请求——组合列表是 get_current_user，
  // 后端不拦 viewer，只能靠这层 gate；子组件单独成函数，viewer 不会挂载取数 hooks。
  if (!isAdmin) return null;
  return <TaskStatusCardBody variant={variant} />;
}
