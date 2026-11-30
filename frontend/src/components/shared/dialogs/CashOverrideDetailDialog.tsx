"use client";

import { useMemo } from "react";
import Link from "next/link";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Loader2, ArrowRight } from "lucide-react";
import {
  formatCurrency,
  formatDateTime,
  formatSignedCurrency,
  getStatusBadgeVariant,
} from "@/lib/utils";
import { getErrorMessage } from "@/lib/api";
import { useCashReference, useListCashOverrides } from "@/hooks/usePosition";
import { useAuditLogs } from "@/hooks/useLog";
import type { AuditLog } from "@/types/log";
import type { CashOverrideItem } from "@/lib/api";

interface CashOverrideDetailDialogProps {
  portfolioCode: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  platformCode: string | null;
  platformName?: string;
  valueDate: string | null;
}

const ACTION_LABELS: Record<string, string> = {
  create: "提交",
  update: "修改",
  delete: "删除记录",
};

/** 审计 new_value.reference_cash：提交时参照值（唯一保留的「系统口径」数字，#976 §3.4） */
function auditReferenceCash(items: AuditLog[]): number | null {
  for (const item of items) {
    if (!item.new_value) continue;
    try {
      const parsed = JSON.parse(item.new_value) as { reference_cash?: unknown };
      if (parsed.reference_cash !== undefined && parsed.reference_cash !== null) {
        return Number(parsed.reference_cash);
      }
    } catch {
      // 历史行/非 JSON 载荷忽略
    }
  }
  return null;
}

function auditAmount(value: string | null | undefined, key = "market_value"): number | null {
  if (!value) return null;
  try {
    const parsed = JSON.parse(value) as Record<string, unknown>;
    const raw = parsed?.[key];
    return raw === undefined || raw === null ? null : Number(raw);
  } catch {
    return null;
  }
}

/**
 * #976：更新记录详情（只读，服务已写入快照的重估行与拦截态的「查看记录详情」）。
 * 数据源：更新记录列表（id/已更新为/创建人/时间/最后修改）+ 审计日志（变更历史、
 * 提交时参照值）+ 参照值端点（更新前实时值）。不提供编辑或撤销入口。
 */
export default function CashOverrideDetailDialog({
  portfolioCode,
  open,
  onOpenChange,
  platformCode,
  platformName,
  valueDate,
}: CashOverrideDetailDialogProps) {
  const listParams =
    platformCode && valueDate
      ? { platform_code: platformCode, start_date: valueDate, end_date: valueDate }
      : undefined;
  const {
    data: overridesData,
    isLoading: overrideLoading,
    isError: overrideIsError,
    error: overrideErr,
  } = useListCashOverrides(portfolioCode, listParams, open);

  const override: CashOverrideItem | undefined = overridesData?.items?.find(
    (item) => item.platform_code === platformCode && item.value_date === valueDate,
  );

  const {
    data: auditData,
    isLoading: auditLoading,
    isError: auditIsError,
    error: auditErr,
  } = useAuditLogs(
    override
      ? { resource_type: "manual_market_value", resource_id: String(override.id), page_size: 20 }
      : undefined,
    open && !!override,
  );

  const { data: reference } = useCashReference(portfolioCode, platformCode, valueDate, open);

  const auditItems = useMemo(() => auditData?.items ?? [], [auditData]);
  const submittedReference = useMemo(() => auditReferenceCash(auditItems), [auditItems]);

  const updatedValue = override?.market_value ?? null;
  const availableNum = reference ? Number(reference.available) : null;
  const diff =
    updatedValue !== null && availableNum !== null
      ? Math.round((updatedValue - availableNum) * 100) / 100
      : null;
  const baked = reference?.snapshot_covered ?? true;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[560px]" data-testid="cash-detail-dialog">
        <DialogHeader>
          <DialogTitle>
            更新记录详情 · 组合 {portfolioCode}
            {platformName ? ` · ${platformName}` : ""}
            {valueDate ? ` · ${valueDate}` : ""}
          </DialogTitle>
          <DialogDescription className="space-y-1 text-sm">
            <span className="inline-flex items-center gap-2">
              <Badge variant={getStatusBadgeVariant(baked ? "settled" : "revalue_pending")}>
                {baked ? "已生效" : "待生效"}
              </Badge>
              {baked && reference?.latest_snapshot_date && (
                <span>已写入 {reference.latest_snapshot_date} 快照</span>
              )}
            </span>
          </DialogDescription>
        </DialogHeader>

        {overrideIsError ? (
          <div className="rounded-md border border-destructive/30 bg-destructive-soft p-3 text-sm text-destructive-foreground">
            更新记录读取失败：{getErrorMessage(overrideErr, "请稍后重试")}
          </div>
        ) : overrideLoading ? (
          <div className="flex items-center gap-2 py-6 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" />
            加载中…
          </div>
        ) : !override ? (
          <div className="rounded-md border bg-muted/30 p-3 text-sm text-muted-foreground">
            该日更新记录已不存在（可能已被撤销）。
          </div>
        ) : (
          <div className="space-y-4 text-sm">
            {/* 数值 */}
            <div className="rounded-md border bg-muted/30 p-3 space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="text-muted-foreground">更新前（实时）</span>
                <span className="font-mono">
                  {availableNum === null ? "—" : formatCurrency(availableNum)}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-muted-foreground">已更新为</span>
                <span className="font-mono">{formatCurrency(updatedValue)}</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-muted-foreground">差额</span>
                <span className="font-mono">
                  {diff === null ? "—" : formatSignedCurrency(diff)}
                </span>
              </div>
              <p className="text-xs text-muted-foreground">
                更新前值随流水实时重算，与提交时的值可能不同。
              </p>
            </div>

            {/* 提交时参照值（审计） */}
            <div className="flex items-center justify-between">
              <span className="text-muted-foreground">提交时参照值</span>
              <span className="font-mono">
                {submittedReference === null || Number.isNaN(submittedReference)
                  ? "—"
                  : formatCurrency(submittedReference)}
              </span>
            </div>

            {/* 记录信息 */}
            <div className="grid grid-cols-1 gap-1 border-t pt-3 text-xs text-muted-foreground sm:grid-cols-3">
              <span>创建人：{override.created_by ?? "—"}</span>
              <span>创建时间：{formatDateTime(override.created_at)}</span>
              <span>最后修改：{formatDateTime(override.updated_at ?? override.created_at)}</span>
            </div>

            {/* 变更历史 */}
            <div className="border-t pt-3">
              <div className="mb-1 font-medium">变更历史</div>
              {auditIsError ? (
                <p className="text-xs text-destructive-foreground">
                  变更历史加载失败：{getErrorMessage(auditErr, "请稍后重试")}
                </p>
              ) : auditLoading ? (
                <p className="text-xs text-muted-foreground">加载中…</p>
              ) : auditItems.length === 0 ? (
                <p className="text-xs text-muted-foreground">暂无变更记录</p>
              ) : (
                <ul className="space-y-1 text-xs">
                  {auditItems.slice(0, 5).map((item) => {
                    const oldValue = auditAmount(item.old_value);
                    const newValue = auditAmount(item.new_value);
                    return (
                      <li key={item.id} className="flex flex-wrap items-center gap-x-2">
                        <span className="text-muted-foreground">
                          {formatDateTime(item.created_at ?? "")}
                        </span>
                        <span>{item.investor_code || "SYSTEM"}</span>
                        <span>{ACTION_LABELS[item.action] ?? item.action}</span>
                        <span className="font-mono">
                          {item.action === "delete"
                            ? `${formatCurrency(oldValue)} → 删除记录`
                            : `${formatCurrency(oldValue)} → ${formatCurrency(newValue)}`}
                        </span>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>

            {/* 指引 */}
            {baked && (
              <Alert>
                <AlertDescription className="text-sm">
                  该日更新已写入快照，不能修改或撤销。如需调整，请先在快照管理删除{" "}
                  {valueDate} 及之后的快照，再回来修改并重新生成。
                </AlertDescription>
              </Alert>
            )}
          </div>
        )}

        <DialogFooter className="flex-col sm:flex-row gap-2">
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
          <Button asChild variant="outline">
            <Link href={`/portfolio/${portfolioCode}/snapshots`}>
              前往快照管理 <ArrowRight className="ml-1 h-3 w-3" />
            </Link>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}