"use client";

import { useState } from "react";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import ConfirmDialog from "@/components/shared/dialogs/ConfirmDialog";
import QueryErrorState from "@/components/shared/QueryErrorState";
import { useRoleCheck } from "@/hooks/useAuth";
import {
  useNavExceptionCandidates,
  useRegisterNavException,
  useRejectNavException,
} from "@/hooks/useNavException";
import { buildEvidenceLines, describeExceptionKey } from "@/lib/navExceptionTodo";
import type { NavPriceException } from "@/types/nav-exception";

/**
 * 取价例外待办（#1198 PR2 / F，双端共享，admin-only）。
 *
 * 承载「MISSING_NAV 结构化明细可见 + 一键处置」：候选由快照任务编排层与显式 discover 产生，
 * 人工确认前不生效。落点为既有位置——设置页日志与首页任务状态卡，首期不做独立页面。
 *
 * 条件渲染口径（同 SnapshotCatchupAlert）：无候选即不渲染——本区块的「空」就是不存在，
 * 首载未落定也不渲染，不把「还不知道」画成「没有待办」。读侧失败**必须**渲染 QueryErrorState，
 * 不得落进空态（visual-spec §14）。
 */
function CandidateRow({
  exception,
  busy,
  onRegister,
  onReject,
}: {
  exception: NavPriceException;
  busy: boolean;
  onRegister: (exception: NavPriceException) => void;
  onReject: (exception: NavPriceException) => void;
}) {
  const lines = buildEvidenceLines(exception);
  return (
    <div
      data-testid="nav-exception-candidate"
      data-exception-id={exception.id}
      className="border-t border-border pt-3 first:border-t-0 first:pt-0"
    >
      <p className="break-words text-sm font-medium">{describeExceptionKey(exception)}</p>
      <ul className="mt-1 space-y-0.5 text-xs text-muted-foreground">
        {lines.map((line) => (
          <li key={line} className="break-words">
            {line}
          </li>
        ))}
      </ul>
      <div className="mt-2 flex flex-wrap gap-2">
        <Button
          size="sm"
          data-testid="nav-exception-register"
          disabled={busy}
          onClick={() => onRegister(exception)}
        >
          {busy && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
          登记为例外并重算
        </Button>
        <Button
          size="sm"
          variant="outline"
          data-testid="nav-exception-reject"
          disabled={busy}
          onClick={() => onReject(exception)}
        >
          驳回
        </Button>
      </div>
    </div>
  );
}

function RegisterDialog({
  target,
  submitting,
  onOpenChange,
  onSubmit,
}: {
  target: NavPriceException;
  submitting: boolean;
  onOpenChange: (open: boolean) => void;
  onSubmit: (reason: string, sourceRef?: string) => void;
}) {
  const [reason, setReason] = useState("");
  const [sourceRef, setSourceRef] = useState("");
  const trimmedReason = reason.trim();

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>登记为例外并重算</DialogTitle>
          <DialogDescription>
            {describeExceptionKey(target)} 无净值。确认后该日取价沿用最近已入库净值，并重算组合{" "}
            {target.evidence?.portfolio_code ?? "--"} 的{" "}
            {target.evidence?.target_date ?? "--"} 快照。依据必填。
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="space-y-1">
            <Label htmlFor="nav-exception-reason">依据</Label>
            <Input
              id="nav-exception-reason"
              data-testid="nav-exception-reason"
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              placeholder="如：基金合同非披露日（管理人公告 2026-12-22）"
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor="nav-exception-source-ref">依据出处（可选）</Label>
            <Input
              id="nav-exception-source-ref"
              value={sourceRef}
              onChange={(event) => setSourceRef(event.target.value)}
              placeholder="公告链接"
            />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" disabled={submitting} onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button
            data-testid="nav-exception-register-confirm"
            disabled={submitting || trimmedReason === ""}
            onClick={() => onSubmit(trimmedReason, sourceRef.trim() || undefined)}
          >
            {submitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            确认登记并重算
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function NavExceptionTodoBody({ className }: { className?: string }) {
  const { data, isError, error, refetch } = useNavExceptionCandidates();
  const register = useRegisterNavException();
  const reject = useRejectNavException();
  const [registerTarget, setRegisterTarget] = useState<NavPriceException | null>(null);
  const [rejectTarget, setRejectTarget] = useState<NavPriceException | null>(null);

  if (isError) {
    return (
      <section data-testid="nav-exception-todo" className={className}>
        <QueryErrorState
          error={error}
          onRetry={() => void refetch()}
          className="py-4 text-center"
        />
      </section>
    );
  }

  const items = data?.items ?? [];
  if (items.length === 0) return null;
  const total = data?.total ?? items.length;

  return (
    <section
      data-testid="nav-exception-todo"
      aria-busy={register.isPending || reject.isPending ? "true" : "false"}
      className={className}
    >
      <h3 className="text-sm font-semibold">取价例外待办</h3>
      <p className="mt-1 text-xs text-muted-foreground">
        以下产品的名义取价日无净值，快照因此被阻断。登记为例外后沿用最近已入库净值并重算；驳回则判为数据源问题、缺价照旧严格失败。
        {total > items.length ? `（共 ${total} 条，仅显示前 ${items.length} 条）` : ""}
      </p>
      <div className="mt-3 space-y-3">
        {items.map((exception) => (
          <CandidateRow
            key={exception.id}
            exception={exception}
            busy={register.isPending || reject.isPending}
            onRegister={setRegisterTarget}
            onReject={setRejectTarget}
          />
        ))}
      </div>

      {registerTarget && (
        <RegisterDialog
          target={registerTarget}
          submitting={register.isPending}
          onOpenChange={(open) => {
            if (!open) setRegisterTarget(null);
          }}
          onSubmit={(reason, sourceRef) =>
            register.mutate(
              { exception: registerTarget, reason, sourceRef },
              { onSuccess: () => setRegisterTarget(null) },
            )
          }
        />
      )}

      <ConfirmDialog
        open={rejectTarget !== null}
        onOpenChange={(open) => {
          if (!open) setRejectTarget(null);
        }}
        title="驳回取价例外候选"
        description={
          rejectTarget
            ? `${describeExceptionKey(rejectTarget)} 将判为数据源问题、不沿用；驳回后同一键不再重复产出候选，缺价仍按严格取价报 MISSING_NAV。`
            : undefined
        }
        confirmText="驳回"
        onConfirm={() => {
          if (!rejectTarget) return;
          reject.mutate(rejectTarget, { onSuccess: () => setRejectTarget(null) });
        }}
      />
    </section>
  );
}

export default function NavExceptionTodo({ className }: { className?: string }) {
  const { isAdmin } = useRoleCheck();
  // viewer 不渲染、也不发起候选请求（后端读侧对登录用户开放，只能靠这层 gate）
  if (!isAdmin) return null;
  return <NavExceptionTodoBody className={className} />;
}
