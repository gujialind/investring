"use client";

import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { portfolioApi, positionApi, getErrorMessage } from "@/lib/api";
import { queryKeys } from "@/lib/queryKeys";
import { PortfolioCreate, PortfolioUpdate } from "@/types/portfolio";
import { useUIStore } from "@/stores/uiStore";

const PORTFOLIO_QUERY_KEY = "portfolios";
const POSITION_QUERY_KEY = "positions";

// 组合列表 Hook
export function usePortfolioList(params?: { page?: number; page_size?: number; status?: string }) {
  return useQuery({
    queryKey: [PORTFOLIO_QUERY_KEY, "list", params],
    queryFn: () => portfolioApi.list(params),
    staleTime: 30 * 1000,
  });
}

// 单个组合详情 Hook
export function usePortfolio(code: string) {
  return useQuery({
    queryKey: [PORTFOLIO_QUERY_KEY, code],
    queryFn: () => portfolioApi.get(code),
    enabled: !!code,
    staleTime: 30 * 1000,
  });
}

// 创建组合 Hook
export function useCreatePortfolio() {
  const queryClient = useQueryClient();
  const addToast = useUIStore((state) => state.addToast);

  return useMutation({
    mutationFn: (data: PortfolioCreate) => portfolioApi.create(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: [PORTFOLIO_QUERY_KEY, "list"] });
      queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.root });
      addToast({
        type: "success",
        title: "创建成功",
        message: "组合已创建",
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

// 更新组合 Hook
export function useUpdatePortfolio(code: string) {
  const queryClient = useQueryClient();
  const addToast = useUIStore((state) => state.addToast);

  return useMutation({
    mutationFn: (data: PortfolioUpdate) => portfolioApi.update(code, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: [PORTFOLIO_QUERY_KEY, code] });
      queryClient.invalidateQueries({ queryKey: [PORTFOLIO_QUERY_KEY, "list"] });
      queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.root });
      addToast({
        type: "success",
        title: "更新成功",
        message: "组合信息已更新",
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

// 关闭组合 Hook
export function useClosePortfolio() {
  const queryClient = useQueryClient();
  const addToast = useUIStore((state) => state.addToast);

  return useMutation({
    mutationFn: (code: string) => portfolioApi.close(code),
    onSuccess: (_, code) => {
      queryClient.invalidateQueries({ queryKey: [PORTFOLIO_QUERY_KEY, code] });
      queryClient.invalidateQueries({ queryKey: [PORTFOLIO_QUERY_KEY, "list"] });
      queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.root });
      addToast({
        type: "success",
        title: "关闭成功",
        message: "组合已关闭",
      });
    },
    onError: (error: unknown) => {
      addToast({
        type: "error",
        title: "关闭失败",
        message: getErrorMessage(error, "请确保无待处理交易"),
      });
    },
  });
}

// 激活组合 Hook
export function useActivatePortfolio() {
  const queryClient = useQueryClient();
  const addToast = useUIStore((state) => state.addToast);

  return useMutation({
    mutationFn: (code: string) => portfolioApi.activate(code),
    onSuccess: (_, code) => {
      queryClient.invalidateQueries({ queryKey: [PORTFOLIO_QUERY_KEY, code] });
      queryClient.invalidateQueries({ queryKey: [PORTFOLIO_QUERY_KEY, "list"] });
      queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.root });
      addToast({
        type: "success",
        title: "激活成功",
        message: "组合已重新激活",
      });
    },
    onError: (error: unknown) => {
      addToast({
        type: "error",
        title: "激活失败",
        message: getErrorMessage(error, "请稍后重试"),
      });
    },
  });
}

// 台账型手动激活 Hook（issue #905 D4）：POST /activate，仅台账型 draft→active，绕开申购。
// 与 useActivatePortfolio（reactivate，closed→active）区分；净值型调 /activate 由后端拒绝。
export function useActivateLedgerPortfolio() {
  const queryClient = useQueryClient();
  const addToast = useUIStore((state) => state.addToast);

  return useMutation({
    mutationFn: (code: string) => portfolioApi.activateLedger(code),
    onSuccess: (_, code) => {
      queryClient.invalidateQueries({ queryKey: [PORTFOLIO_QUERY_KEY, code] });
      queryClient.invalidateQueries({ queryKey: [PORTFOLIO_QUERY_KEY, "list"] });
      queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.root });
      // S2（#905 PR3 L2）：激活使台账 totals 从 draft(None) 变 active(0/值)，须失效台账读侧，
      // 否则汇总停旧值（--）。
      queryClient.invalidateQueries({ queryKey: queryKeys.ledger.byPortfolio(code) });
      addToast({
        type: "success",
        title: "激活成功",
        message: "组合已激活，可开始登记台账",
      });
    },
    onError: (error: unknown) => {
      addToast({
        type: "error",
        title: "激活失败",
        message: getErrorMessage(error, "请稍后重试"),
      });
    },
  });
}

// 删除组合 Hook（#820 扩围：仅空壳 draft/closed 可删，不可恢复）
export function useDeletePortfolio() {
  const queryClient = useQueryClient();
  const addToast = useUIStore((state) => state.addToast);

  return useMutation({
    mutationFn: (code: string) => portfolioApi.delete(code),
    onSuccess: (_, code) => {
      // 详情及其派生查询整段失效（行已不存在，保留缓存会让回访页打到 404）；
      // 失败不做本地乐观移除——后端判据（状态 + 关联记录）比前端可见信息更全
      queryClient.removeQueries({ queryKey: [PORTFOLIO_QUERY_KEY, code] });
      queryClient.invalidateQueries({ queryKey: [PORTFOLIO_QUERY_KEY, "list"] });
      queryClient.invalidateQueries({ queryKey: queryKeys.dashboard.root });
      addToast({
        type: "success",
        title: "删除成功",
        message: "组合已删除",
      });
    },
    onError: (error: unknown) => {
      addToast({
        type: "error",
        title: "删除失败",
        message: getErrorMessage(error, "请确认组合为空壳（草稿或已关闭）且无关联记录"),
      });
    },
  });
}

// 可用现金 Hook（#1012：platformCode 为空时不查询；键前缀保持 portfolios/<code>/available-cash）
export function useAvailableCash(code: string, platformCode?: string | null, enabled = true) {
  return useQuery({
    queryKey: [PORTFOLIO_QUERY_KEY, code, "available-cash", platformCode ?? "all"],
    queryFn: () => portfolioApi.getAvailableCash(code, platformCode ?? undefined),
    enabled: enabled && !!code && !!platformCode,
    staleTime: 10 * 1000,
  });
}

// 组合投资人列表 Hook（options.enabled 惰性查询：弹窗/Tab 视图仅在需要时请求）
export function usePortfolioInvestors(code: string, options?: { enabled?: boolean }) {
  return useQuery({
    queryKey: queryKeys.portfolios.investorsByPortfolio(code),
    queryFn: () => portfolioApi.getInvestors(code),
    enabled: !!code && (options?.enabled ?? true),
    staleTime: 30 * 1000,
  });
}

// 净值历史 Hook（净值走势图数据源，不再只画最新快照单点）
export function useNavHistory(code: string, params?: { start_date?: string; end_date?: string }) {
  return useQuery({
    queryKey: [PORTFOLIO_QUERY_KEY, code, "nav-history", params],
    queryFn: () => portfolioApi.getNavHistory(code, params),
    enabled: !!code,
    staleTime: 60 * 1000,
  });
}

// 组合收益率 Hook（累计/年化，后端计算）
export function usePortfolioReturns(code: string, enabled = true) {
  return useQuery({
    queryKey: [PORTFOLIO_QUERY_KEY, code, "returns"],
    queryFn: () => portfolioApi.getReturns(code),
    enabled: enabled && !!code,
    staleTime: 60 * 1000,
  });
}

// 组合全量绩效指标 Hook（TWR / MWR / 区间收益 / 回撤 / 波动率）
export function usePortfolioPerformance(code: string, enabled = true) {
  return useQuery({
    queryKey: [PORTFOLIO_QUERY_KEY, code, "performance"],
    queryFn: () => portfolioApi.getPerformance(code),
    enabled: enabled && !!code,
    staleTime: 60 * 1000,
  });
}

// ==================== 持仓相关 Hooks ====================

// 持仓列表 Hook（options.enabled 惰性查询：弹窗等场景仅在需要时请求）
export function usePositionList(
  portfolioCode: string,
  params?: { page?: number; page_size?: number; snapshot_date?: string },
  options?: { enabled?: boolean }
) {
  return useQuery({
    queryKey: [POSITION_QUERY_KEY, portfolioCode, "list", params],
    queryFn: () => positionApi.list(portfolioCode, params),
    enabled: !!portfolioCode && (options?.enabled ?? true),
    staleTime: 30 * 1000,
  });
}
