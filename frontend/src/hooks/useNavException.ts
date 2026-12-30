"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getErrorMessage, navExceptionApi, snapshotApi } from "@/lib/api";
import { queryKeys } from "@/lib/queryKeys";
import { useUIStore } from "@/stores/uiStore";
import type { NavPriceException } from "@/types/nav-exception";

/**
 * 取价例外候选待办（#1198 PR2）：只取 `candidate`，不翻页。
 *
 * 候选由快照任务编排层与显式 `discover` 产生，变化低频，故不轮询；窗口焦点重取 +
 * 写侧 mutation 失效即可。admin gate 在 `NavExceptionTodo` 默认导出——本 hook 只在该
 * gate 内挂载，viewer 走不到这里。
 */
export function useNavExceptionCandidates() {
  return useQuery({
    queryKey: queryKeys.navExceptions.candidates(),
    queryFn: () => navExceptionApi.list({ status: "candidate", page: 1, page_size: 100 }),
    staleTime: 0,
    refetchOnWindowFocus: true,
  });
}

export interface RegisterNavExceptionVars {
  exception: NavPriceException;
  reason: string;
  sourceRef?: string;
}

type RegisterResult =
  | { regenerated: true }
  | { regenerated: false; reason: string };

/**
 * 一键处置「登记为例外并重算」（#1198 PR2）：先确认例外，再生成证据里记录的那一个
 * `(组合, 目标日)` 快照。
 *
 * 两步是各自独立的请求：确认已落库后重算失败**不回滚确认**（例外是估值口径，重算可重试），
 * 故失败以 `regenerated: false` 返回并走 warning toast，不伪装成整体失败。
 */
export function useRegisterNavException() {
  const queryClient = useQueryClient();
  const addToast = useUIStore((state) => state.addToast);

  return useMutation({
    mutationFn: async ({ exception, reason, sourceRef }: RegisterNavExceptionVars): Promise<RegisterResult> => {
      await navExceptionApi.confirm(exception.id, reason, sourceRef);
      const portfolioCode = exception.evidence?.portfolio_code;
      const targetDate = exception.evidence?.target_date;
      if (!portfolioCode || !targetDate) {
        return { regenerated: false, reason: "候选缺少组合或目标日证据" };
      }
      try {
        await snapshotApi.generate(portfolioCode, targetDate);
        return { regenerated: true };
      } catch (error) {
        return { regenerated: false, reason: getErrorMessage(error, "快照生成失败") };
      }
    },
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: queryKeys.navExceptions.root });
      queryClient.invalidateQueries({ queryKey: queryKeys.tasks.root });
      queryClient.invalidateQueries({ queryKey: queryKeys.portfolios.root });
      queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.root });
      if (result.regenerated) {
        addToast({
          type: "success",
          title: "例外已登记并重算",
          message: "快照已按沿用最近已入库净值的口径生成",
        });
      } else {
        addToast({
          type: "warning",
          title: "例外已登记，重算未完成",
          message: `${result.reason}，例外已生效，请重试生成`,
        });
      }
    },
    onError: (error: unknown) => {
      addToast({
        type: "error",
        title: "登记失败",
        message: getErrorMessage(error, "请稍后重试"),
      });
    },
  });
}

/** 驳回候选（判为数据源问题，不沿用）；驳回后同一键不再重复产出候选。 */
export function useRejectNavException() {
  const queryClient = useQueryClient();
  const addToast = useUIStore((state) => state.addToast);

  return useMutation({
    mutationFn: (exception: NavPriceException) => navExceptionApi.reject(exception.id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.navExceptions.root });
      addToast({
        type: "success",
        title: "已驳回",
        message: "该候选不再重复产出，缺价仍按严格取价报 MISSING_NAV",
      });
    },
    onError: (error: unknown) => {
      addToast({
        type: "error",
        title: "驳回失败",
        message: getErrorMessage(error, "请稍后重试"),
      });
    },
  });
}
