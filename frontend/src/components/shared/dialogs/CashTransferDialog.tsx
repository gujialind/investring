"use client";

import { useEffect, useState } from "react";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { DatePicker } from "@/components/ui/date-picker";
import { Loader2 } from "lucide-react";
import SearchablePlatformSelect from "@/components/shared/SearchablePlatformSelect";
import { usePlatformList } from "@/hooks/usePlatform";
import { useCreateCashTransfer } from "@/hooks/useCashTransfer";
import { useUIStore } from "@/stores/uiStore";
import { ApiException } from "@/lib/api";
import { buildDuplicateRetryPayload } from "@/lib/dedupeRetry";
import { formatCurrency, formatDate, toDateOnly, parseDateOnly } from "@/lib/utils";
import type {
  CashTransferCreate,
  CashTransferDuplicateDetails,
} from "@/types/cash-transfer";
import type { Platform } from "@/types/platform";

interface CashTransferDialogProps {
  portfolioCode: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** 平台-产品详情页传入本平台（转出 = 本平台为 from，转入 = 本平台为 to）；
   *  产品详情页（现金聚合视角）不传，from/to 均由用户选择 */
  contextPlatformCode?: string;
  direction?: "in" | "out";
}

interface DuplicateTransferState {
  payload: CashTransferCreate;
  details: CashTransferDuplicateDetails;
}

const TRANSFER_STATUS_LABELS: Record<string, string> = {
  pending: "待确认",
  confirmed: "已确认",
  cancelled: "已撤销",
};

function transferStatusLabel(status?: string): string {
  return status ? (TRANSFER_STATUS_LABELS[status] ?? status) : "--";
}

function arrivalLabel(crossDay: boolean | undefined): string {
  return crossDay ? "跨天到账" : "当天到账";
}

/**
 * 平台间现金转移创建 Dialog（#595 §4.5/D-10，双端共用）。
 * 复用 positions 子页内联表单的行为契约（标题/placeholder/互斥禁用/跨天到账），
 * 收敛为共享组件后接入产品详情页与平台-产品详情页的「转入/转出」操作行。
 * 现金转移走 cash-transfer 端点（两腿显式落账），REST 禁止直接创建 CASH 交易。
 */
export default function CashTransferDialog({
  portfolioCode,
  open,
  onOpenChange,
  contextPlatformCode,
  direction,
}: CashTransferDialogProps) {
  const addToast = useUIStore((state) => state.addToast);
  const { data: platformsData } = usePlatformList({ page_size: 100 });
  const platforms: Platform[] = platformsData?.items || [];

  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [amount, setAmount] = useState("");
  const [transferDate, setTransferDate] = useState(toDateOnly(new Date()));
  const [crossDay, setCrossDay] = useState(false);
  const [duplicateTransfer, setDuplicateTransfer] = useState<DuplicateTransferState | null>(null);

  const createCashTransfer = useCreateCashTransfer(portfolioCode);
  const platformNames = new Map(platforms.map((platform) => [platform.code, platform.name]));
  const platformLabel = (code: string) => platformNames.get(code) ?? code;

  // 打开时按方向预填本平台，并重置其余字段
  useEffect(() => {
    if (open) {
      setFrom(direction === "out" ? (contextPlatformCode ?? "") : "");
      setTo(direction === "in" ? (contextPlatformCode ?? "") : "");
      setAmount("");
      setTransferDate(toDateOnly(new Date()));
      setCrossDay(false);
      setDuplicateTransfer(null);
    }
  }, [open, direction, contextPlatformCode]);

  const submitTransfer = (payload: CashTransferCreate) => {
    createCashTransfer.mutate(payload, {
      onSuccess: () => {
        setDuplicateTransfer(null);
        onOpenChange(false);
      },
      onError: (error: unknown) => {
        if (error instanceof ApiException && error.code === "DUPLICATE_CASH_TRANSFER") {
          setDuplicateTransfer({
            payload,
            details: (error.details ?? {}) as CashTransferDuplicateDetails,
          });
        }
      },
    });
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!from || !to || from === to) {
      addToast({ type: "error", title: "输入错误", message: "请选择不同的转出和转入平台" });
      return;
    }
    if (!amount || parseFloat(amount) <= 0) {
      addToast({ type: "error", title: "输入错误", message: "请输入有效的转移金额" });
      return;
    }
    submitTransfer({
      from_platform: from,
      to_platform: to,
      amount: parseFloat(amount),
      cross_day: crossDay,
      transfer_date: transferDate,
    });
  };

  const retryDuplicateTransfer = () => {
    if (!duplicateTransfer) return;
    const payload = buildDuplicateRetryPayload(duplicateTransfer.payload);
    // 先关确认层；若放行后又遇到余额等错误，主表单仍在并保留原输入。
    setDuplicateTransfer(null);
    submitTransfer(payload);
  };

  return (
    <>
      <Dialog
        open={open}
        onOpenChange={(nextOpen) => {
          // 确认层打开时，主 Dialog 不响应外部点击/Esc；但不要在 content 上
          // preventDefault Esc，否则事件可能到不了上层 AlertDialog。
          if (!nextOpen && duplicateTransfer) return;
          onOpenChange(nextOpen);
        }}
        modal={false}
      >
        <DialogContent className="sm:max-w-[500px]">
          <DialogHeader>
            <DialogTitle>平台间现金转移</DialogTitle>
            <DialogDescription>将现金从一个平台转移到另一个平台</DialogDescription>
          </DialogHeader>
          <form onSubmit={handleSubmit}>
            <div className="space-y-4 py-4">
              <div className="space-y-2">
                <Label>转出平台</Label>
                <SearchablePlatformSelect
                  platforms={platforms}
                  value={from || null}
                  onChange={(v) => setFrom(v ?? "")}
                  placeholder="选择转出平台"
                  isOptionDisabled={(p) => p.code === to}
                />
              </div>
              <div className="space-y-2">
                <Label>转入平台</Label>
                <SearchablePlatformSelect
                  platforms={platforms}
                  value={to || null}
                  onChange={(v) => setTo(v ?? "")}
                  placeholder="选择转入平台"
                  isOptionDisabled={(p) => p.code === from}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="transfer_amount">转移金额（元）</Label>
                <Input
                  id="transfer_amount"
                  type="number"
                  step="0.01"
                  min="0.01"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  placeholder="请输入转移金额"
                  required
                />
              </div>
              <div className="space-y-2">
                {/* Dialog 内 DatePicker 必须带 id + Label htmlFor（E2E 定位契约，#640 N-2） */}
                <Label htmlFor="transfer_date">转移日期</Label>
                <DatePicker
                  id="transfer_date"
                  date={parseDateOnly(transferDate)}
                  onSelect={(date) => setTransferDate(toDateOnly(date))}
                />
              </div>
              <div className="flex items-center space-x-2">
                <input
                  type="checkbox"
                  id="cross_day"
                  checked={crossDay}
                  onChange={(e) => setCrossDay(e.target.checked)}
                  className="h-4 w-4"
                />
                <Label htmlFor="cross_day" className="text-sm">
                  跨天到账（T+1 确认，适用于银行转账等场景）
                </Label>
              </div>
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
                取消
              </Button>
              <Button type="submit" disabled={createCashTransfer.isPending}>
                {createCashTransfer.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                确认转移
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <AlertDialog
        open={!!duplicateTransfer}
        onOpenChange={(open) => {
          if (!open) setDuplicateTransfer(null);
        }}
      >
        <AlertDialogContent data-testid="duplicate-cash-transfer-dialog">
          <AlertDialogHeader>
            <AlertDialogTitle>检测到重复现金转移</AlertDialogTitle>
            <AlertDialogDescription>
              已存在相同转出/转入平台、转移日期和金额的未撤销转移。若上次提交超时，可能已经成功，请先核对；同日同额的一笔即时、一笔跨天也会提示，确为两笔独立转移可继续提交。
            </AlertDialogDescription>
          </AlertDialogHeader>
          {duplicateTransfer && (
            <div className="space-y-2 text-sm">
              <div className="flex items-start justify-between gap-4">
                <span className="shrink-0 text-muted-foreground">转移方向</span>
                <span className="text-right">
                  {platformLabel(duplicateTransfer.payload.from_platform)}
                  {" → "}
                  {platformLabel(duplicateTransfer.payload.to_platform)}
                </span>
              </div>
              <div className="flex items-center justify-between gap-4">
                <span className="text-muted-foreground">日期 / 金额</span>
                <span className="number-cell text-right">
                  {formatDate(duplicateTransfer.payload.transfer_date)}
                  {" · "}
                  {formatCurrency(duplicateTransfer.payload.amount)}
                </span>
              </div>
              <div className="flex items-center justify-between gap-4">
                <span className="text-muted-foreground">本次提交</span>
                <span data-testid="duplicate-current-arrival">
                  {arrivalLabel(duplicateTransfer.payload.cross_day)}
                </span>
              </div>
              <div className="flex items-center justify-between gap-4">
                <span className="text-muted-foreground">已有组到账形态</span>
                <span data-testid="duplicate-existing-arrival">
                  {arrivalLabel(duplicateTransfer.details.cross_day)}
                </span>
              </div>
              <div className="flex items-start justify-between gap-4">
                <span className="shrink-0 text-muted-foreground">已有组号</span>
                <span
                  className="break-all text-right font-mono text-xs"
                  data-testid="duplicate-transfer-group"
                >
                  {duplicateTransfer.details.existing_transfer_group || "--"}
                </span>
              </div>
              <div className="flex items-start justify-between gap-4">
                <span className="shrink-0 text-muted-foreground">已有两腿状态</span>
                <span className="text-right" data-testid="duplicate-transfer-status">
                  转出 {transferStatusLabel(duplicateTransfer.details.existing_sell_status ?? duplicateTransfer.details.existing_status)}
                  {" / "}
                  转入 {transferStatusLabel(duplicateTransfer.details.existing_buy_status)}
                </span>
              </div>
            </div>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel data-testid="duplicate-back-to-check">
              返回核对
            </AlertDialogCancel>
            <AlertDialogAction
              data-testid="duplicate-confirm-submit"
              onClick={retryDuplicateTransfer}
              disabled={createCashTransfer.isPending}
            >
              仍要提交
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
