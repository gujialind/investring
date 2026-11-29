"use client";

import { useEffect, useState } from "react";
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
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { DatePicker } from "@/components/ui/date-picker";
import SearchablePlatformSelect from "@/components/shared/SearchablePlatformSelect";
import { Loader2, AlertTriangle, ArrowRight } from "lucide-react";
import {
  formatCurrency,
  formatDateTime,
  formatSignedCurrency,
  parseDateOnly,
  toDateOnly,
} from "@/lib/utils";
import { getErrorMessage } from "@/lib/api";
import { usePlatformList } from "@/hooks/usePlatform";
import {
  useCashReference,
  useListCashOverrides,
  useUpdateCashPosition,
} from "@/hooks/usePosition";
import { useUIStore } from "@/stores/uiStore";
import type { Platform } from "@/types/platform";

/** 金额上限：后端 manual_market_value 列为 Numeric(15,4)（15 位总数字减 4 位小数
 * ⇒ 11 位整数 + 4 位小数，服务层再量化 2 位）。承重闸门在后端服务层
 * （`position_service.MAX_CASH_OVERRIDE_AMOUNT`，#644 起拒绝非有限/负值/超容量并返回
 * 可读 `INVALID_AMOUNT`），本常量只是体验层宽松闸门——挡不住 API 直调 / CLI，也
 * **不**复算「量化到分后是否超界」：可接受的最大值按分是 `99999999999.99`，
 * 填到列容量本身（…9999）会在此放行、由后端第二道闸门以可读 422 拒绝。
 * 语义正文见 docs/reference/business-constraints.md#rule-cash，改任一侧须同步另一侧。 */
const MAX_CASH_AMOUNT = 99_999_999_999.9999;

interface CashMarketValueUpdateDialogProps {
  portfolioCode: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** 预填平台（来自平台-产品详情页 / 流水重估行「修改」）；undefined 表示需用户选择 */
  defaultPlatformCode?: string;
  /** 预填日期（来自流水重估行「修改」）；缺省为客户端今天 */
  defaultValueDate?: string;
  /** 已写入快照且存在更新时，从拦截态跳转记录详情（由父组件接管弹窗切换） */
  onViewDetail?: (platformCode: string, valueDate: string) => void;
}

/**
 * #976：更新可用现金共享 Dialog（原名「更新现金市值」，语义见 SPEC v1.6 §7）。
 * - 输入 = 平台实际余额；提交后按 (组合, 平台, 日期) 绝对替换为该日可用现金
 * - 三形态：新建（提交）/ 修改已有待生效记录（保存修改）/ 拦截（非交易日、已写入快照）
 * - 参照值来自 GET cash-position/reference，选平台 + 选日期即取，不等提交
 * - 撤销不在本弹窗：只在流水重估行操作列（二次确认）
 */
export default function CashMarketValueUpdateDialog({
  portfolioCode,
  open,
  onOpenChange,
  defaultPlatformCode,
  defaultValueDate,
  onViewDetail,
}: CashMarketValueUpdateDialogProps) {
  const addToast = useUIStore((state) => state.addToast);
  // page_size 100 与仓内其余平台下拉调用点对齐（后端默认 20，超出部分选不到）
  const { data: platformData } = usePlatformList({ page_size: 100 });
  const platforms: Platform[] = platformData?.items || [];

  // Form state
  const [selectedPlatform, setSelectedPlatform] = useState<string | null>(
    defaultPlatformCode ?? null,
  );
  const [selectedDate, setSelectedDate] = useState<Date | undefined>(undefined);
  const [cashAmount, setCashAmount] = useState("");
  const [submitResult, setSubmitResult] = useState<{ warnings: string[] } | null>(null);
  // 修改态预填只在参照值「换了目标」时执行一次，避免覆盖用户正在编辑的输入
  const [prefillKey, setPrefillKey] = useState<string | null>(null);

  const updateCashPosition = useUpdateCashPosition(portfolioCode);

  // Reset form when dialog opens/closes
  useEffect(() => {
    if (open) {
      setSelectedPlatform(defaultPlatformCode ?? null);
      setSelectedDate(defaultValueDate ? parseDateOnly(defaultValueDate) : undefined);
      setCashAmount("");
      setSubmitResult(null);
      setPrefillKey(null);
    }
  }, [open, defaultPlatformCode, defaultValueDate]);

  // 未选日期按客户端今天参与查询与写入（R-1 同一时钟）
  const effectiveDate = toDateOnly(selectedDate ?? new Date());

  // 切换目标（平台/日期）才清场：重选同一平台/重新点选同一天也会触发 onChange/onSelect，
  // 无差别清空会抹掉用户正在输入或已预填修改的金额（OCR 二轮 S1）。
  const resetForTargetChange = () => {
    setSubmitResult(null);
    setPrefillKey(null);
    setCashAmount("");
  };
  const overrideParams = selectedPlatform
    ? { platform_code: selectedPlatform, start_date: effectiveDate, end_date: effectiveDate }
    : undefined;
  const {
    data: overridesData,
    refetch: refetchOverrides,
  } = useListCashOverrides(portfolioCode, overrideParams, open && !!selectedPlatform);

  const {
    data: reference,
    isLoading: referenceLoading,
    isError: referenceIsError,
    error: referenceErr,
    refetch: refetchReference,
  } = useCashReference(portfolioCode, selectedPlatform, effectiveDate, open);

  const matchingOverride = overridesData?.items?.find(
    (item) => item.platform_code === selectedPlatform && item.value_date === effectiveDate,
  );
  const hasOverride = reference?.has_override ?? !!matchingOverride;
  const blockedReason = reference?.blocked_reason ?? null;
  const isBlocked = blockedReason !== null;
  const isFutureDate = effectiveDate > toDateOnly(new Date());
  const referenceUnavailable =
    !reference ||
    (!isFutureDate &&
      reference.baseline_snapshot_date === null &&
      (reference.available === "0" || reference.available === "0.0000") &&
      !hasOverride);

  // 修改态：预填已更新值（以参照值为准，列表项兜底）
  const overrideValue = reference?.override_value ?? null;
  useEffect(() => {
    if (!open || !reference || blockedReason) return;
    if (!hasOverride || overrideValue === null) return;
    const key = `${selectedPlatform}|${effectiveDate}|${overrideValue}`;
    if (prefillKey === key) return;
    setPrefillKey(key);
    setCashAmount(String(Number(overrideValue)));
  }, [open, reference, blockedReason, hasOverride, overrideValue, selectedPlatform,
      effectiveDate, prefillKey]);

  const amountNum = parseFloat(cashAmount);
  const amountValid =
    cashAmount !== "" &&
    Number.isFinite(amountNum) &&
    amountNum >= 0 &&
    amountNum <= MAX_CASH_AMOUNT;
  const availableNum = reference ? Number(reference.available) : null;
  const diff =
    availableNum !== null && Number.isFinite(amountNum)
      ? Math.round((amountNum - availableNum) * 100) / 100
      : null;
  const canSubmit =
    !!selectedPlatform &&
    !!reference &&
    !isBlocked &&
    amountValid &&
    !updateCashPosition.isPending;

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();

    if (!selectedPlatform) {
      addToast({ type: "error", title: "输入错误", message: "请选择平台" });
      return;
    }
    if (!amountValid) {
      addToast({ type: "error", title: "输入错误", message: "请输入有效的金额" });
      return;
    }
    if (isBlocked) return;

    updateCashPosition.mutate(
      {
        amount: amountNum,
        platformCode: selectedPlatform,
        // R-1：写入日显式取客户端时钟（与面板匹配、撤销目标同一时钟）
        updateDate: effectiveDate,
      },
      {
        onSuccess: (result) => {
          const wasModify = hasOverride;
          setSubmitResult({ warnings: result.warnings || [] });
          if (!wasModify) setCashAmount("");
          addToast({
            type: "success",
            title: wasModify ? "修改已保存" : "更新成功",
            message: wasModify ? "修改已保存" : "可用现金已更新",
          });
          refetchOverrides();
          refetchReference();
        },
        onError: (error: unknown) => {
          addToast({
            type: "error",
            title: "更新失败",
            message: getErrorMessage(error, "请检查输入"),
          });
          // 可能是另一端并发删改快照：重取参照值，刷新拦截态
          refetchReference();
        },
      },
    );
  };

  const snapshotManageHref = `/portfolio/${portfolioCode}/snapshots`;
  const dateHint = isBlocked
    ? "该日期不可提交"
    : "非交易日置灰，不可提交";

  const renderReferenceBlock = () => {
    if (!selectedPlatform) return null;
    if (referenceLoading) {
      return (
        <div
          className="flex items-center gap-2 rounded-md border bg-muted/30 p-3 text-sm text-muted-foreground"
          data-testid="cash-reference-loading"
        >
          <Loader2 className="h-4 w-4 animate-spin" />
          参照值计算中…
        </div>
      );
    }
    if (referenceIsError) {
      return (
        <div className="rounded-md border border-destructive/30 bg-destructive-soft p-3">
          <p className="text-sm text-destructive-foreground">
            参照值读取失败：{getErrorMessage(referenceErr, "请稍后重试")}
          </p>
          <Button type="button" variant="link" size="sm" onClick={() => refetchReference()}>
            重试
          </Button>
        </div>
      );
    }
    if (!reference) return null;

    const showValue = !isBlocked && !isFutureDate && !referenceUnavailable;
    const valueText =
      availableNum !== null && showValue ? formatCurrency(availableNum) : "—";
    let sub: string;
    if (blockedReason === "non_trading_day") {
      sub = `${effectiveDate} 为非交易日，没有可用现金参照，请改选交易日`;
    } else if (blockedReason === "snapshot_covered") {
      sub = `该日更新已写入快照（最新快照日 ${reference.latest_snapshot_date ?? "—"}）`;
    } else if (isFutureDate) {
      sub = "未来日期，暂无可用现金参照";
    } else if (referenceUnavailable) {
      sub = "该平台暂无现金流水与快照，无法给出参照";
    } else if (hasOverride) {
      sub = "修改现有更新记录（保留审计，不新增记录）";
    } else {
      sub = "该日暂无更新记录，提交后以该金额作为该日可用现金";
    }

    return (
      <div className="rounded-md border border-border bg-muted/30 p-3 space-y-2">
        {hasOverride && !isBlocked && matchingOverride && (
          <p className="text-xs text-muted-foreground">
            已更新为 {formatCurrency(matchingOverride.market_value)}
            {matchingOverride.created_by ? ` · ${matchingOverride.created_by}` : ""}
            {matchingOverride.created_at ? ` ${formatDateTime(matchingOverride.created_at)}` : ""}
          </p>
        )}
        <div className="flex items-center justify-between text-sm">
          <span className="text-muted-foreground">该日可用现金（更新前）</span>
          <span className="font-mono" data-testid="cash-reference-available">
            {valueText}
          </span>
        </div>
        {hasOverride && !isBlocked && showValue && availableNum !== null && (
          <>
            <div className="flex items-center justify-between text-sm">
              <span className="text-muted-foreground">已更新为</span>
              <span className="font-mono">
                {formatCurrency(overrideValue ?? matchingOverride?.market_value ?? null)}
              </span>
            </div>
            <div className="flex items-center justify-between text-sm">
              <span className="text-muted-foreground">本次差额</span>
              <span className="font-mono" data-testid="cash-diff">
                {diff === null ? "—" : formatSignedCurrency(diff)}
              </span>
            </div>
          </>
        )}
        <p className="text-xs text-muted-foreground">{sub}</p>
      </div>
    );
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* 高度上限交给 dialog.tsx 的内层滚动容器，**不得**在本节点加 overflow-y-auto：
          #191 方案 C 把日历弹层 Portal 注入 DialogContent 自身，父级 overflow 会把
          月历底行裁进裁剪盒——那点落在遮罩上，连人带表单一起关（#640 U-1）。 */}
      <DialogContent className="sm:max-w-[560px]">
        <DialogHeader>
          <DialogTitle>更新可用现金</DialogTitle>
          <DialogDescription>
            {hasOverride && !isBlocked
              ? "修改该日更新记录，金额直接作为该日可用现金"
              : "现金利息/货币基金收益不会自动入账；填写平台实际余额，提交后作为该日可用现金"}
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSubmit} className="space-y-4">
          {/* Platform select */}
          <div className="space-y-2">
            <Label htmlFor="cash-platform">平台</Label>
            <SearchablePlatformSelect
              platforms={platforms}
              value={selectedPlatform}
              onChange={(v) => {
                if (v === selectedPlatform) return;
                setSelectedPlatform(v);
                resetForTargetChange();
              }}
              placeholder="请选择平台"
              id="cash-platform"
            />
          </div>

          {/* Date picker */}
          <div className="space-y-2">
            <Label htmlFor="cash-update-date">更新日期</Label>
            <DatePicker
              id="cash-update-date"
              date={selectedDate}
              onSelect={(d) => {
                // 目标生效日不变（重选同一天/把默认今天点成显式值/清除回到默认今天）
                // 只同步回显，不清空用户正在输入的金额
                setSelectedDate(d);
                if (toDateOnly(d ?? new Date()) !== effectiveDate) resetForTargetChange();
              }}
              placeholder="选择日期（默认今天）"
              showTradingDays
            />
            <p className="text-xs text-muted-foreground">{dateHint}</p>
          </div>

          {/* Amount input */}
          <div className="space-y-2">
            <Label htmlFor="cash-amount">实际余额（元）</Label>
            <Input
              id="cash-amount"
              type="number"
              step="0.01"
              min="0"
              value={cashAmount}
              onChange={(e) => setCashAmount(e.target.value)}
              placeholder="请输入实际余额"
              disabled={isBlocked}
              required
            />
            <p className="text-xs text-muted-foreground">提交后作为该日可用现金</p>
          </div>

          {/* 阻断态：已写入快照 / 非交易日 */}
          {blockedReason === "snapshot_covered" && (
            <Alert variant="destructive" data-testid="cash-snapshot-blocked">
              <AlertTitle>该日更新已写入快照</AlertTitle>
              <AlertDescription className="space-y-2 text-sm">
                <p>
                  {hasOverride ? "该日更新已写入快照，不能修改或撤销。" : `不能为该日新增更新。`}
                  请先在快照管理中删除 {effectiveDate} 及之后的快照
                  {hasOverride ? "" : "，再重新生成"}。
                </p>
                <div className="flex flex-wrap gap-2">
                  <Button asChild variant="outline" size="sm">
                    <Link href={snapshotManageHref}>
                      前往快照管理 <ArrowRight className="ml-1 h-3 w-3" />
                    </Link>
                  </Button>
                  {hasOverride && onViewDetail && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      data-testid="cash-view-detail"
                      onClick={() => onViewDetail(selectedPlatform!, effectiveDate)}
                    >
                      查看记录详情
                    </Button>
                  )}
                </div>
              </AlertDescription>
            </Alert>
          )}
          {blockedReason === "non_trading_day" && (
            <Alert data-testid="cash-nontrading-blocked">
              <AlertDescription className="text-sm">
                {effectiveDate} 为非交易日，不能提交更新，请改选交易日。
              </AlertDescription>
            </Alert>
          )}

          {/* 参照值 / 修改对照 / 加载失败 */}
          {renderReferenceBlock()}

          {/* Submit result feedback（写入路径已不可能产生「需重新生成快照」） */}
          {submitResult && (
            <div className="space-y-2">
              {submitResult.warnings.length > 0 && (
                <Alert className="border-warning/30 bg-warning-soft text-warning-foreground">
                  <AlertTriangle className="h-4 w-4" />
                  <AlertDescription>
                    <ul className="list-disc pl-4 text-sm">
                      {submitResult.warnings.map((w, i) => (
                        <li key={i}>{w}</li>
                      ))}
                    </ul>
                  </AlertDescription>
                </Alert>
              )}
              {submitResult.warnings.length === 0 && (
                <Alert>
                  <AlertDescription className="text-sm text-success" data-testid="cash-submit-ok">
                    ✓ 可用现金已更新
                  </AlertDescription>
                </Alert>
              )}
            </div>
          )}

          <DialogFooter className="flex-col sm:flex-row gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => onOpenChange(false)}
              className="w-full sm:w-auto"
            >
              取消
            </Button>
            {isBlocked ? (
              <Button asChild variant="outline" className="w-full sm:w-auto">
                <Link href={snapshotManageHref}>
                  前往快照管理 <ArrowRight className="ml-1 h-3 w-3" />
                </Link>
              </Button>
            ) : (
              <Button type="submit" disabled={!canSubmit} className="w-full sm:w-auto">
                {updateCashPosition.isPending && (
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                )}
                {hasOverride ? "保存修改" : "提交"}
              </Button>
            )}
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}