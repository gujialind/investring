"use client";

import { useRef, useState } from "react";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { DatePicker } from "@/components/ui/date-picker";
import SearchablePlatformSelect from "@/components/shared/SearchablePlatformSelect";
import { Loader2, Plus } from "lucide-react";
import { formatCurrency, toDateOnly } from "@/lib/utils";
import { getErrorMessage } from "@/lib/api";
import { useCreateLedgerUpdate } from "@/hooks/useLedger";
import type { LedgerEntry, LedgerUpdateCreate } from "@/types/ledger";
import type { Platform } from "@/types/platform";

interface LedgerUpdateDialogProps {
  portfolioCode: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  entries?: LedgerEntry[];
  platforms?: Platform[];
  isLoading: boolean;
  error: unknown;
  onRetry: () => void;
}

type ValueRow = {
  id: number;
  platform: string | null;
  value: string;
  kind: "cash" | "non_cash";
  note: string;
};
type FlowRow = {
  id: number;
  platform: string | null;
  direction: "inflow" | "outflow";
  amount: string;
  note: string;
};

// 父组件只在打开时挂载；关闭重开清空草稿，查询失败/刷新不替换已有输入树。
export default function LedgerUpdateDialog(props: LedgerUpdateDialogProps) {
  const submittingRef = useRef(false);
  return (
    <Dialog open={props.open} onOpenChange={(open) => { if (!submittingRef.current) props.onOpenChange(open); }}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>更新收益</DialogTitle>
          <DialogDescription>同一天的多平台绝对市值与资金进出一次提交，不自动推算市值。</DialogDescription>
        </DialogHeader>
        {!!props.error && (
          <Alert variant="destructive">
            <AlertDescription className="space-y-2">
              <p>加载失败：{getErrorMessage(props.error)}</p>
              <Button type="button" variant="outline" size="sm" onClick={props.onRetry}>重试</Button>
            </AlertDescription>
          </Alert>
        )}
        {props.isLoading && props.entries && props.platforms && (
          <div className="flex items-center gap-2 text-sm text-muted-foreground" aria-busy="true">
            <Loader2 className="h-4 w-4 animate-spin" />正在刷新平台与历史记录
          </div>
        )}
        {props.entries && props.platforms ? (
          <LedgerUpdateForm
            {...props}
            submittingRef={submittingRef}
            entries={props.entries}
            platforms={props.platforms}
            disabled={props.isLoading || !!props.error}
          />
        ) : !props.error ? (
          <div className="flex items-center justify-center gap-2 py-8 text-sm text-muted-foreground" aria-busy="true">
            <Loader2 className="h-4 w-4 animate-spin" />正在加载平台与历史记录
          </div>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function LedgerUpdateForm({
  portfolioCode, entries, platforms, disabled, onOpenChange, submittingRef,
}: LedgerUpdateDialogProps & { entries: LedgerEntry[]; platforms: Platform[]; disabled: boolean; submittingRef: { current: boolean } }) {
  const [hasFlows, setHasFlows] = useState<boolean | null>(null);
  const [date, setDate] = useState<Date>();
  const [values, setValues] = useState<ValueRow[]>(() => {
    const latest = new Map<string, LedgerEntry>();
    for (const entry of entries) {
      const previous = latest.get(entry.platform_code);
      if (!previous || entry.value_date > previous.value_date) latest.set(entry.platform_code, entry);
    }
    const rows = Array.from(latest.values(), (entry, id) => ({
      id, platform: entry.platform_code, value: "", kind: entry.asset_kind === "cash" ? "cash" as const : "non_cash" as const, note: "",
    }));
    return rows.length ? rows : [{ id: 0, platform: null, value: "", kind: "non_cash", note: "" }];
  });
  const [flows, setFlows] = useState<FlowRow[]>([{ id: 0, platform: null, direction: "inflow", amount: "", note: "" }]);
  const nextValueId = useRef(values.length);
  const nextFlowId = useRef(1);
  const [validation, setValidation] = useState("");
  const createUpdate = useCreateLedgerUpdate(portfolioCode);
  const pending = createUpdate.isPending;
  const valueDate = toDateOnly(date);
  const changeValue = (id: number, patch: Partial<ValueRow>) => setValues((rows) => rows.map((row) => row.id === id ? { ...row, ...patch } : row));
  const changeFlow = (id: number, patch: Partial<FlowRow>) => setFlows((rows) => rows.map((row) => row.id === id ? { ...row, ...patch } : row));
  const inputTotal = values.reduce((total, row) => {
    const value = Number(row.value);
    return total + (row.value.trim() && Number.isFinite(value) && value >= 0 ? value : 0);
  }, 0);

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (submittingRef.current || pending || disabled) return;
    setValidation("");
    const fail = (message: string) => setValidation(message);
    if (!valueDate) return fail("请选择更新日期（任意自然日）");
    const data: LedgerUpdateCreate = { value_date: valueDate, entries: [], flows: [] };
    for (const row of values) {
      if (!row.value.trim()) continue;
      if (!row.platform) return fail("请为市值选择平台");
      const marketValue = Number(row.value);
      if (!Number.isFinite(marketValue) || marketValue < 0) return fail("请输入有效的市值（≥0）");
      if (data.entries.some((entry) => entry.platform_code === row.platform)) return fail("同一平台只能填写一行市值");
      if (entries.some((entry) => entry.platform_code === row.platform && entry.value_date === valueDate)) {
        return fail("该平台当日已有市值记录，请到历史记录编辑；仅登记资金进出时请将市值留空");
      }
      data.entries.push({ platform_code: row.platform, market_value: marketValue, asset_kind: row.kind, note: row.note.trim() || null });
    }
    if (hasFlows) {
      for (const row of flows) {
        if (!row.platform) return fail("请为每笔资金进出选择平台");
        const amount = Number(row.amount);
        if (!row.amount.trim() || !Number.isFinite(amount) || amount <= 0) return fail("请输入有效的资金进出金额（>0）");
        const paired = data.entries.some((entry) => entry.platform_code === row.platform)
          || entries.some((entry) => entry.platform_code === row.platform && entry.value_date === valueDate);
        if (!paired) return fail("每笔资金进出需有同平台同日市值，请在本次填写或先到历史记录核对");
        data.flows.push({ platform_code: row.platform, direction: row.direction, amount, note: row.note.trim() || null });
      }
    }
    if (!data.entries.length && !data.flows.length) return fail("请至少填写一条市值或资金进出记录");
    submittingRef.current = true;
    createUpdate.mutate(data, {
      onSuccess: () => onOpenChange(false),
      onSettled: () => { submittingRef.current = false; },
    });
  };

  // Radix 在 form 内生成绝对定位的隐藏 select，需将其锚在内层滚动区。
  return (
    <form onSubmit={submit} className="relative space-y-4">
      <fieldset disabled={disabled || pending} className="min-w-0 space-y-4">
        <legend className="mb-2 text-sm">本次是否有资金进出？</legend>
        <div className="grid grid-cols-2 gap-2">
          <Button type="button" variant={hasFlows === true ? "default" : "outline"} aria-pressed={hasFlows === true} onClick={() => setHasFlows(true)}>有资金进出</Button>
          <Button type="button" variant={hasFlows === false ? "default" : "outline"} aria-pressed={hasFlows === false} onClick={() => setHasFlows(false)}>没有资金进出</Button>
        </div>
        {hasFlows !== null && (
          <>
            <div className="space-y-2">
              <Label htmlFor="ledger-update-date">更新日期</Label>
              <DatePicker id="ledger-update-date" date={date} onSelect={setDate} placeholder="选择日期（任意自然日）" disabled={disabled || pending} />
              <p className="text-xs text-muted-foreground">市值与资金进出共用此日期，不要求交易日。</p>
            </div>
            <div className="space-y-3">
              <h3 className="text-sm font-medium">平台绝对市值</h3>
              <p className="text-xs text-muted-foreground">填写该日实际总市值，不是收益或增量；上次记录仅供参照，不自动预填。未填市值的平台不会提交，无需登记所有平台。</p>
              {values.map((row, index) => {
                const previous = entries.filter((entry) => entry.platform_code === row.platform && entry.value_date < valueDate)
                  .sort((a, b) => b.value_date.localeCompare(a.value_date))[0];
                const existing = entries.some((entry) => entry.platform_code === row.platform && entry.value_date === valueDate);
                return (
                  <div key={row.id} data-testid="ledger-update-entry" className="space-y-3 rounded-lg border p-3">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm">平台 {index + 1}</span>
                      <Button type="button" variant="ghost" size="sm" aria-label={`移除平台 ${index + 1}`} onClick={() => setValues((rows) => rows.filter((item) => item.id !== row.id))}>移除</Button>
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor={`ledger-update-platform-${row.id}`}>平台</Label>
                      <SearchablePlatformSelect id={`ledger-update-platform-${row.id}`} platforms={platforms} value={row.platform} onChange={(platform) => changeValue(row.id, { platform })} />
                    </div>
                    <p data-testid="ledger-update-previous" className="text-xs text-muted-foreground">上次记录：{!valueDate ? "请先选择日期" : previous ? `${previous.value_date} · ${formatCurrency(previous.market_value)}` : "无更早记录"}</p>
                    {existing && <Alert><AlertDescription>该平台当日已有市值记录，请到历史记录编辑，不会自动覆盖；仅登记资金进出时请将本行市值留空或移除本行。</AlertDescription></Alert>}
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <div className="space-y-2">
                        <Label htmlFor={`ledger-update-value-${row.id}`}>市值（元）</Label>
                        <Input id={`ledger-update-value-${row.id}`} type="number" min="0" step="0.0001" value={row.value} onChange={(event) => changeValue(row.id, { value: event.target.value })} placeholder="请输入当日绝对市值" />
                      </div>
                      <div className="space-y-2">
                        <Label htmlFor={`ledger-update-kind-${row.id}`}>资产分类</Label>
                        <Select value={row.kind} onValueChange={(kind: ValueRow["kind"]) => changeValue(row.id, { kind })} disabled={disabled || pending}>
                          <SelectTrigger id={`ledger-update-kind-${row.id}`}><SelectValue /></SelectTrigger>
                          <SelectContent><SelectItem value="non_cash">非现金类</SelectItem><SelectItem value="cash">现金类</SelectItem></SelectContent>
                        </Select>
                      </div>
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor={`ledger-update-entry-note-${row.id}`}>市值备注（可选）</Label>
                      <Input id={`ledger-update-entry-note-${row.id}`} value={row.note} onChange={(event) => changeValue(row.id, { note: event.target.value })} />
                    </div>
                  </div>
                );
              })}
              <Button type="button" variant="outline" onClick={() => { const id = nextValueId.current++; setValues((rows) => [...rows, { id, platform: null, value: "", kind: "non_cash", note: "" }]); }}><Plus className="mr-2 h-4 w-4" />添加平台</Button>
              <p data-testid="ledger-update-total" className="text-sm tabular-nums">输入合计资产：{formatCurrency(inputTotal)}</p>
            </div>
            {hasFlows && (
              <div className="space-y-3">
                <h3 className="text-sm font-medium">资金进出</h3>
                <p className="text-xs text-muted-foreground">每笔需配同平台同日市值；当日已有市值时可只提交资金进出。</p>
                {flows.map((row, index) => (
                  <div key={row.id} data-testid="ledger-update-flow" className="space-y-3 rounded-lg border p-3">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm">资金进出 {index + 1}</span>
                      <Button type="button" variant="ghost" size="sm" aria-label={`移除资金进出 ${index + 1}`} onClick={() => setFlows((rows) => rows.filter((item) => item.id !== row.id))}>移除</Button>
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor={`ledger-update-flow-platform-${row.id}`}>平台</Label>
                      <SearchablePlatformSelect id={`ledger-update-flow-platform-${row.id}`} platforms={platforms} value={row.platform} onChange={(platform) => changeFlow(row.id, { platform })} />
                    </div>
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <div className="space-y-2">
                        <Label htmlFor={`ledger-update-direction-${row.id}`}>方向</Label>
                        <Select value={row.direction} onValueChange={(direction: FlowRow["direction"]) => changeFlow(row.id, { direction })} disabled={disabled || pending}>
                          <SelectTrigger id={`ledger-update-direction-${row.id}`}><SelectValue /></SelectTrigger>
                          <SelectContent><SelectItem value="inflow">流入（注资）</SelectItem><SelectItem value="outflow">流出（撤资）</SelectItem></SelectContent>
                        </Select>
                      </div>
                      <div className="space-y-2">
                        <Label htmlFor={`ledger-update-amount-${row.id}`}>金额（元）</Label>
                        <Input id={`ledger-update-amount-${row.id}`} type="number" min="0.01" step="0.01" value={row.amount} onChange={(event) => changeFlow(row.id, { amount: event.target.value })} />
                      </div>
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor={`ledger-update-flow-note-${row.id}`}>进出备注（可选）</Label>
                      <Input id={`ledger-update-flow-note-${row.id}`} value={row.note} onChange={(event) => changeFlow(row.id, { note: event.target.value })} />
                    </div>
                  </div>
                ))}
                <Button type="button" variant="outline" onClick={() => { const id = nextFlowId.current++; setFlows((rows) => [...rows, { id, platform: null, direction: "inflow", amount: "", note: "" }]); }}><Plus className="mr-2 h-4 w-4" />添加资金进出</Button>
              </div>
            )}
          </>
        )}
      </fieldset>
      {validation && <Alert variant="destructive"><AlertDescription>{validation}</AlertDescription></Alert>}
      <DialogFooter className="gap-2">
        <Button type="button" variant="outline" disabled={pending} onClick={() => onOpenChange(false)}>取消</Button>
        <Button type="submit" disabled={disabled || pending || hasFlows === null}>
          {pending && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}提交更新
        </Button>
      </DialogFooter>
    </form>
  );
}
