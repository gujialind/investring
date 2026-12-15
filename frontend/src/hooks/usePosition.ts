"use client";

import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { positionApi, getErrorMessage } from "@/lib/api";
import { queryKeys } from "@/lib/queryKeys";
import { PositionCreate, PositionUpdate } from "@/types/position";
import type { HoldingReturnPeriod } from "@/types/product";
import { useUIStore } from "@/stores/uiStore";

const POSITION_QUERY_KEY = "positions";

export function usePositionList(
  portfolioCode: string,
  params?: { page?: number; page_size?: number; snapshot_date?: string }
) {
  return useQuery({
    queryKey: [POSITION_QUERY_KEY, portfolioCode, "list", params],
    queryFn: () => positionApi.list(portfolioCode, params),
    enabled: !!portfolioCode,
    staleTime: 30 * 1000,
  });
}

// 产品可用份额（卖出口径，issue #67）——后端实时计算，短缓存
export function useAvailableShares(portfolioCode: string, productCode: string, enabled = true) {
  return useQuery({
    queryKey: [POSITION_QUERY_KEY, portfolioCode, "available-shares", productCode],
    queryFn: () => positionApi.getAvailableShares(portfolioCode, productCode),
    enabled: enabled && !!portfolioCode && !!productCode,
    staleTime: 10 * 1000,
  });
}

// 投资人可用份额（赎回口径，issue #67）
export function useInvestorAvailableShares(portfolioCode: string, investorCode: string, enabled = true) {
  return useQuery({
    queryKey: [POSITION_QUERY_KEY, portfolioCode, "investor-available-shares", investorCode],
    queryFn: () => positionApi.getInvestorAvailableShares(portfolioCode, investorCode),
    enabled: enabled && !!portfolioCode && !!investorCode,
    staleTime: 10 * 1000,
  });
}

export function useCreatePosition() {
  const queryClient = useQueryClient();
  const addToast = useUIStore((state) => state.addToast);

  return useMutation({
    mutationFn: (data: PositionCreate) => positionApi.create(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: [POSITION_QUERY_KEY] });
      queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.root });
      addToast({
        type: "success",
        title: "创建成功",
        message: "持仓已创建",
      });
    },
    onError: (error: unknown) => {
      addToast({
        type: "error",
        title: "创建失败",
        message: getErrorMessage(error, "请检查输入信息"),
      });
    },
  });
}

export function useUpdatePosition() {
  const queryClient = useQueryClient();
  const addToast = useUIStore((state) => state.addToast);

  return useMutation({
    mutationFn: ({ id, data }: { id: number; data: PositionUpdate }) =>
      positionApi.update(id, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: [POSITION_QUERY_KEY] });
      queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.root });
      addToast({
        type: "success",
        title: "更新成功",
        message: "持仓信息已更新",
      });
    },
    onError: (error: unknown) => {
      addToast({
        type: "error",
        title: "更新失败",
        message: getErrorMessage(error, "请稍后重试"),
      });
    },
  });
}

// #595 §4.5/#976：更新可用现金（写 manual_market_value 按日期绝对替换）
// 返回完整响应供调用方处理 warnings / requires_snapshot_regen。
// 注意：本 hook 只在 onSuccess 做缓存失效，不内置错误 toast——调用方必须自带
// onError 反馈（当前唯一调用方 CashMarketValueUpdateDialog 已自带）；新增第二个
// 调用点时切勿遗漏，否则失败会静默。
export function useUpdateCashPosition(portfolioCode: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({ amount, platformCode, updateDate }: {
      amount: number;
      platformCode: string;
      updateDate?: string;
    }) => positionApi.updateCashPosition(portfolioCode, amount, platformCode, updateDate),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: [POSITION_QUERY_KEY, portfolioCode] });
      queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.root });
      // 现金流水页读侧（#727 Blocker）：重估行与余额列都来自 cash-flows 聚合
      queryClient.invalidateQueries({ queryKey: queryKeys.cashFlows.root });
    },
  });
}

// #976：该日可用现金（更新前）参照值；选平台 + 选日期即取，供弹窗三形态判定
export function useCashReference(
  portfolioCode: string,
  platformCode: string | null | undefined,
  valueDate: string | null | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: [POSITION_QUERY_KEY, portfolioCode, "cash-reference", platformCode, valueDate],
    queryFn: () => positionApi.getCashReference(portfolioCode, platformCode!, valueDate!),
    enabled: enabled && !!portfolioCode && !!platformCode && !!valueDate,
    staleTime: 10 * 1000,
  });
}

// #595 §4.5：查询现金更新记录
export function useListCashOverrides(
  portfolioCode: string,
  params?: { platform_code?: string; start_date?: string; end_date?: string },
  enabled = true,
) {
  return useQuery({
    queryKey: [POSITION_QUERY_KEY, portfolioCode, "cash-overrides", params],
    queryFn: () => positionApi.listCashOverrides(portfolioCode, params),
    enabled: enabled && !!portfolioCode,
    staleTime: 10 * 1000,
  });
}

// #595 §4.5：撤销更新记录（删除记录 + 审计，不可恢复）
export function useDeleteCashOverride(portfolioCode: string) {
  const queryClient = useQueryClient();
  const addToast = useUIStore((state) => state.addToast);

  return useMutation({
    mutationFn: ({ platformCode, updateDate }: { platformCode: string; updateDate: string }) =>
      positionApi.deleteCashOverride(portfolioCode, platformCode, updateDate),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: [POSITION_QUERY_KEY, portfolioCode] });
      queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.root });
      // 现金流水页读侧（#727 Blocker）：撤销覆盖会移除重估行并回退日终余额
      queryClient.invalidateQueries({ queryKey: queryKeys.cashFlows.root });
      // #976：写入/撤销路径已由 SNAPSHOT_DEPENDENCY 闸门约束，能删的一定未写入快照
      addToast({
        type: "success",
        title: "已撤销",
        message: "更新记录已删除，该日可用现金回退到更新前值",
      });
    },
    onError: (error: unknown) => {
      addToast({ type: "error", title: "撤销失败", message: getErrorMessage(error, "请稍后重试") });
    },
  });
}

// #595 组合详情页双视图：按产品 / 按平台聚合持仓（当前视图惰性查询）
export function useHoldingsByProduct(
  portfolioCode: string,
  enabled = true,
  returnPeriod: HoldingReturnPeriod = "y1",
) {
  return useQuery({
    queryKey: [POSITION_QUERY_KEY, portfolioCode, "holdings", "by-product", returnPeriod],
    queryFn: () => positionApi.getHoldingsByProduct(portfolioCode, returnPeriod),
    enabled: enabled && !!portfolioCode,
    staleTime: 30 * 1000,
  });
}

export function useHoldingsByPlatform(portfolioCode: string, enabled = true) {
  return useQuery({
    queryKey: [POSITION_QUERY_KEY, portfolioCode, "holdings", "by-platform"],
    queryFn: () => positionApi.getHoldingsByPlatform(portfolioCode),
    enabled: enabled && !!portfolioCode,
    staleTime: 30 * 1000,
  });
}
