"use client";

import { useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Plus, Pencil, Trash2, AlertTriangle, Loader2 } from "lucide-react";
import QueryErrorState from "@/components/shared/QueryErrorState";
import EmptyState from "@/components/shared/EmptyState";
import ConfirmDialog from "@/components/shared/dialogs/ConfirmDialog";
import LedgerEntryDialog from "@/components/shared/dialogs/LedgerEntryDialog";
import LedgerFlowDialog from "@/components/shared/dialogs/LedgerFlowDialog";
import LedgerUpdateDialog from "@/components/shared/dialogs/LedgerUpdateDialog";
import RowActionButton from "@/components/shared/RowActionButton";
import LedgerPerformance from "@/components/shared/LedgerPerformance";
import {
  useLedgerEntries,
  useLedgerFlows,
  useLedgerTotals,
  useDeleteLedgerEntry,
  useDeleteLedgerFlow,
} from "@/hooks/useLedger";
import { usePortfolioPerformance } from "@/hooks/usePortfolio";
import { useRoleCheck } from "@/hooks/useAuth";
import { usePlatformList } from "@/hooks/usePlatform";
import { formatAmount4, formatCurrency, formatDate, formatReturnRate, getNumberCellClass, getReturnColorClass } from "@/lib/utils";
import type { Portfolio } from "@/types/portfolio";
import type { LedgerEntry, LedgerFlow } from "@/types/ledger";

const PREV_RETURN_REASONS: Record<string, string> = {
  first_record: "首次记录，无前序估值",
  invalid_base: "前序估值无效，无法计算",
  missing_valuation: "资金进出缺少同平台同日估值",
  not_applicable: "现金类不适用",
  insufficient_history: "估值历史不足",
};

interface LedgerContentProps {
  portfolio: Portfolio;
  variant?: "desktop" | "mobile";
}

function StatBox({ label, value }: { label: string; value: string }) {
  return (
    <div className="p-3 border rounded-lg">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className={`mt-1 text-xl font-bold ${getNumberCellClass()}`}>{value}</div>
    </div>
  );
}

export default function LedgerContent({ portfolio, variant = "desktop" }: LedgerContentProps) {
  const code = portfolio.code;
  const isDraft = portfolio.status === "draft";
  const isActive = portfolio.status === "active";
  const { isAdmin } = useRoleCheck();
  const canWrite = isAdmin && isActive; // S3 + S8

  const platforms = usePlatformList({ page_size: 100 });
  const platformsData = platforms.data;
  const platformName = (c: string) =>
    platformsData?.items?.find((p) => p.code === c)?.name ?? c;

  const totals = useLedgerTotals(code);
  const entries = useLedgerEntries(code);
  const flows = useLedgerFlows(code);
  const performanceQuery = usePortfolioPerformance(code, !isDraft);
  const deleteEntry = useDeleteLedgerEntry(code);
  const deleteFlow = useDeleteLedgerFlow(code);

  const [updateDialogOpen, setUpdateDialogOpen] = useState(false);
  const [entryDialogOpen, setEntryDialogOpen] = useState(false);
  const [editingEntry, setEditingEntry] = useState<LedgerEntry | undefined>(undefined);
  const [flowDialogOpen, setFlowDialogOpen] = useState(false);
  const [editingFlow, setEditingFlow] = useState<LedgerFlow | undefined>(undefined);
  const [pendingDeleteEntry, setPendingDeleteEntry] = useState<LedgerEntry | null>(null);
  const [pendingDeleteFlow, setPendingDeleteFlow] = useState<LedgerFlow | null>(null);

  const gridCls = variant === "mobile" ? "grid grid-cols-1 gap-2" : "grid grid-cols-3 gap-3";
  const t = totals.data;

  const openEditEntry = (e: LedgerEntry) => { setEditingEntry(e); setEntryDialogOpen(true); };
  const openEditFlow = (f: LedgerFlow) => { setEditingFlow(f); setFlowDialogOpen(true); };

  return (
    <div className="space-y-4">
      {/* draft 激活引导（S3：不可预录；绝不出现「首次申购…初始净值 1.0000」文案，断言1）。
          激活动作在页头 PortfolioActionButtons（kind 感知），此处仅引导。 */}
      {isDraft && (
        <Alert>
          <AlertDescription>
            组合尚未激活。平台市值台账型需先手动激活（页头「激活组合」），再按平台登记市值与本金进出（无需申购）。
          </AlertDescription>
        </Alert>
      )}

      {canWrite && (
        <Button data-testid="ledger-update-add" onClick={() => {
          entries.refetch();
          platforms.refetch();
          setUpdateDialogOpen(true);
        }}>
          <Plus className="mr-2 h-4 w-4" />更新收益
        </Button>
      )}
      {platforms.isError && <QueryErrorState error={platforms.error} onRetry={() => platforms.refetch()} />}

      {/* 收益汇总（读侧 draft/active/closed 均可读；draft 各值 None → "--"） */}
      <Card>
        <CardHeader>
          <CardTitle>台账汇总</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          {totals.isError ? (
            <QueryErrorState error={totals.error} onRetry={() => totals.refetch()} className="mt-3" />
          ) : (
            <>
              <div className={gridCls}>
                <StatBox label="当前市值" value={formatAmount4(t?.total_value)} />
                <StatBox label="净入金" value={formatCurrency(t?.net_inflow)} />
                <StatBox label="累计收益" value={formatAmount4(t?.total_profit)} />
              </div>
              <p data-testid="ledger-totals-as-of" className="text-xs text-muted-foreground">截至 {t?.as_of_date ? formatDate(t.as_of_date) : "--"}</p>
              {/* S4：净入金为负告警，如实展示不静默 */}
              {t?.warnings && t.warnings.length > 0 && (
                <Alert className="border-warning/30 bg-warning-soft text-warning-foreground">
                  <AlertTriangle className="h-4 w-4" />
                  <AlertDescription>
                    <ul className="list-disc pl-4 text-sm">
                      {t.warnings.map((w, i) => <li key={i}>{w}</li>)}
                    </ul>
                  </AlertDescription>
                </Alert>
              )}
              {isDraft && (
                <p className="text-xs text-muted-foreground">激活后开始登记，汇总将显示市值与收益。</p>
              )}
            </>
          )}
        </CardContent>
      </Card>

      {/* 平台市值台账（entry） */}
      <Card>
        <CardHeader className="flex-row items-center justify-between space-y-0">
          <CardTitle>平台市值</CardTitle>

        </CardHeader>
        <CardContent>
          {entries.isError ? (
            <QueryErrorState error={entries.error} onRetry={() => entries.refetch()} className="mt-3" />
          ) : entries.isPending ? (
            <div className="flex items-center justify-center gap-2 py-8 text-sm text-muted-foreground" aria-busy="true">
              <Loader2 className="h-4 w-4 animate-spin" />正在加载市值记录
            </div>
          ) : (entries.data?.length ?? 0) === 0 ? (
            <EmptyState message="暂无市值记录" description={canWrite ? "点击「更新收益」按平台记录某日市值" : "激活后由管理员登记"} />
          ) : (
            <div className={variant === "mobile" ? "overflow-x-auto" : undefined}>
            <Table className={variant === "mobile" ? "min-w-[640px]" : undefined}>
              <TableHeader>
                <TableRow>
                  <TableHead>平台</TableHead>
                  <TableHead>日期</TableHead>
                  <TableHead className="text-right">市值</TableHead>
                  <TableHead className="text-right">较上次</TableHead>
                  <TableHead>分类</TableHead>
                  <TableHead>备注</TableHead>
                  {canWrite && <TableHead className="text-right">操作</TableHead>}
                </TableRow>
              </TableHeader>
              <TableBody>
                {entries.data?.map((e) => (
                  <TableRow key={e.id} data-testid={`ledger-entry-row-${e.id}`} data-platform-code={e.platform_code} data-value-date={e.value_date}>
                    <TableCell className="whitespace-nowrap">{platformName(e.platform_code)}</TableCell>
                    <TableCell className="whitespace-nowrap">{e.value_date}</TableCell>
                    <TableCell className={getNumberCellClass()}>{formatAmount4(e.market_value)}</TableCell>
                    <TableCell className={getNumberCellClass()}>
                      <div data-testid="ledger-entry-prev-return" className={`whitespace-nowrap ${getReturnColorClass(e.asset_kind === "cash" ? null : e.prev_return)}`}>
                        {e.asset_kind === "cash" ? "--" : formatReturnRate(e.prev_return)}
                      </div>
                      <div className="text-xs text-muted-foreground">
                        {e.asset_kind === "cash" ? "现金类不适用" : e.prev_return != null
                          ? `参照 ${e.prev_value_date ? formatDate(e.prev_value_date) : "--"}`
                          : PREV_RETURN_REASONS[e.prev_return_reason ?? ""] ?? "暂无可计算收益"}
                      </div>
                    </TableCell>
                    <TableCell>
                      <Badge variant="outline">{e.asset_kind === "cash" ? "现金类" : "非现金类"}</Badge>
                    </TableCell>
                    <TableCell className="max-w-[200px] truncate text-muted-foreground">{e.note || "--"}</TableCell>
                    {canWrite && (
                      <TableCell className="text-right">
                        <RowActionButton icon={Pencil} label="编辑" testId={`ledger-entry-edit-${e.id}`} onClick={() => openEditEntry(e)} />
                        <RowActionButton icon={Trash2} label="删除" destructive testId={`ledger-entry-delete-${e.id}`} onClick={() => setPendingDeleteEntry(e)} />
                      </TableCell>
                    )}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            </div>
          )}
        </CardContent>
      </Card>

      {/* 本金进出（flow） */}
      <Card>
        <CardHeader className="flex-row items-center justify-between space-y-0">
          <CardTitle>本金进出</CardTitle>

        </CardHeader>
        <CardContent>
          {flows.isError ? (
            <QueryErrorState error={flows.error} onRetry={() => flows.refetch()} className="mt-3" />
          ) : flows.isPending ? (
            <div className="flex items-center justify-center gap-2 py-8 text-sm text-muted-foreground" aria-busy="true">
              <Loader2 className="h-4 w-4 animate-spin" />正在加载进出记录
            </div>
          ) : (flows.data?.length ?? 0) === 0 ? (
            <EmptyState message="暂无进出记录" description={canWrite ? "点击「更新收益」记录本金流入/流出" : "激活后由管理员登记"} />
          ) : (
            <div className={variant === "mobile" ? "overflow-x-auto" : undefined}>
            <Table className={variant === "mobile" ? "min-w-[640px]" : undefined}>
              <TableHeader>
                <TableRow>
                  <TableHead>平台</TableHead>
                  <TableHead>日期</TableHead>
                  <TableHead>方向</TableHead>
                  <TableHead className="text-right">金额</TableHead>
                  <TableHead>备注</TableHead>
                  {canWrite && <TableHead className="text-right">操作</TableHead>}
                </TableRow>
              </TableHeader>
              <TableBody>
                {flows.data?.map((f) => (
                  <TableRow key={f.id} data-testid={`ledger-flow-row-${f.id}`}>
                    <TableCell className="whitespace-nowrap">{platformName(f.platform_code)}</TableCell>
                    <TableCell className="whitespace-nowrap">{f.flow_date}</TableCell>
                    <TableCell>
                      <Badge variant={f.direction === "inflow" ? "default" : "secondary"}>
                        {f.direction === "inflow" ? "流入" : "流出"}
                      </Badge>
                    </TableCell>
                    <TableCell className={getNumberCellClass()}>{formatCurrency(f.amount)}</TableCell>
                    <TableCell className="max-w-[200px] truncate text-muted-foreground">{f.note || "--"}</TableCell>
                    {canWrite && (
                      <TableCell className="text-right">
                        <RowActionButton icon={Pencil} label="编辑" testId={`ledger-flow-edit-${f.id}`} onClick={() => openEditFlow(f)} />
                        <RowActionButton icon={Trash2} label="删除" destructive testId={`ledger-flow-delete-${f.id}`} onClick={() => setPendingDeleteFlow(f)} />
                      </TableCell>
                    )}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            </div>
          )}
        </CardContent>
      </Card>

      {/* draft 不请求/不渲染；绩效失败不能被当作收益空态。 */}
      {!isDraft &&
        (performanceQuery.isError ? (
          <QueryErrorState
            error={performanceQuery.error}
            onRetry={() => performanceQuery.refetch()}
          />
        ) : performanceQuery.isPending ? (
          <Card data-testid="ledger-performance-loading" aria-busy="true">
            <CardContent className="flex items-center justify-center gap-2 py-8 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" />正在加载绩效
            </CardContent>
          </Card>
        ) : (
          <LedgerPerformance data={performanceQuery.data} variant={variant} />
        ))}

      {/* 新增仅走批量更新；旧 Dialog 保留历史编辑路径。 */}
      {updateDialogOpen && (
        <LedgerUpdateDialog
          portfolioCode={code}
          open={updateDialogOpen}
          onOpenChange={setUpdateDialogOpen}
          entries={entries.data}
          platforms={platformsData?.items}
          isLoading={entries.isPending || entries.isFetching || platforms.isPending || platforms.isFetching}
          error={entries.isError ? entries.error : platforms.isError ? platforms.error : null}
          onRetry={() => { entries.refetch(); platforms.refetch(); }}
        />
      )}
      <LedgerEntryDialog
        portfolioCode={code}
        open={entryDialogOpen}
        onOpenChange={setEntryDialogOpen}
        entry={editingEntry}
      />
      <LedgerFlowDialog
        portfolioCode={code}
        open={flowDialogOpen}
        onOpenChange={setFlowDialogOpen}
        flow={editingFlow}
      />

      {/* 删除二次确认（危险操作，visual-spec §13） */}
      <ConfirmDialog
        open={!!pendingDeleteEntry}
        onOpenChange={(o) => !o && setPendingDeleteEntry(null)}
        title="删除市值记录"
        description={`将删除 ${pendingDeleteEntry?.value_date} ${platformName(pendingDeleteEntry?.platform_code ?? "")} 的市值记录。如果该日有同平台资金进出，删除会造成配对估值缺失，使相关「较上次」及累计 TWR 无法计算；请先核对历史记录。`}
        confirmText="确认删除"
        onConfirm={() => {
          if (pendingDeleteEntry) {
            deleteEntry.mutate(pendingDeleteEntry.id, { onSettled: () => setPendingDeleteEntry(null) });
          }
        }}
      />
      <ConfirmDialog
        open={!!pendingDeleteFlow}
        onOpenChange={(o) => !o && setPendingDeleteFlow(null)}
        title="删除进出记录"
        description={`将删除 ${pendingDeleteFlow?.flow_date} ${platformName(pendingDeleteFlow?.platform_code ?? "")} 的本金进出记录。`}
        confirmText="确认删除"
        onConfirm={() => {
          if (pendingDeleteFlow) {
            deleteFlow.mutate(pendingDeleteFlow.id, { onSettled: () => setPendingDeleteFlow(null) });
          }
        }}
      />
    </div>
  );
}