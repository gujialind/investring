import { request } from "./client";
import {
  Portfolio,
  PortfolioCreate,
  PortfolioUpdate,
  PortfolioInvestorItem,
  NavHistoryRecord,
  PortfolioReturns,
  PortfolioPerformance,
} from "@/types/portfolio";
import { Position, PositionCreate, PositionUpdate } from "@/types/position";
import { HoldingsByProductResponse, HoldingsByPlatformResponse } from "@/types/holding";
import { PaginatedResponse } from "@/types/common";
import type { HoldingReturnPeriod } from "@/types/product";

// #976：可用现金更新响应（computed_value 已随迁移 0030 退役）
export interface CashPositionUpdateResponse {
  success: boolean;
  message: string;
  portfolio_code: string;
  platform_code: string;
  cash_amount: number;
  update_date: string;
  requires_snapshot_regen: boolean;
  warnings: string[];
}

// #976：该日可用现金（更新前）参照值（GET cash-position/reference）
export interface CashReferenceResponse {
  platform_code: string;
  value_date: string;
  /** Decimal 字符串（后端 4 位原值直出，展示由 formatCurrency 量化） */
  available: string;
  is_trading_day: boolean;
  baseline_snapshot_date: string | null;
  latest_snapshot_date: string | null;
  snapshot_covered: boolean;
  has_override: boolean;
  override_value: string | null;
  blocked_reason: "non_trading_day" | "snapshot_covered" | null;
}

// #976：现金更新记录项（与后端 list_manual_cash_overrides 返回逐键对齐：
// value_date/market_value/updated_at；后端无 platform_name，展示用平台名由调用方经平台列表映射）
export interface CashOverrideItem {
  id: number;
  portfolio_code: string;
  platform_code: string;
  value_date: string;
  market_value: number;
  created_by: string | null;
  created_at: string;
  updated_at: string | null;
}

export interface CashOverrideListResponse {
  items: CashOverrideItem[];
  total: number;
}

export const portfolioApi = {
  list: (params?: { page?: number; page_size?: number; status?: string }) =>
    request<PaginatedResponse<Portfolio>>({ method: "GET", url: "/portfolios", params }),

  get: (code: string) =>
    request<Portfolio>({ method: "GET", url: `/portfolios/${code}` }),

  create: (data: PortfolioCreate) =>
    request<Portfolio>({ method: "POST", url: "/portfolios", data }),

  update: (code: string, data: PortfolioUpdate) =>
    request<Portfolio>({ method: "PUT", url: `/portfolios/${code}`, data }),

  close: (code: string) =>
    request<Portfolio>({ method: "POST", url: `/portfolios/${code}/close` }),

  activate: (code: string) =>
    request<Portfolio>({ method: "POST", url: `/portfolios/${code}/reactivate` }),

  // 台账型手动激活（issue #905 D4）：POST /activate，仅台账型 draft 可激活，绕开申购路径；
  // 与上面 activate（reactivate，closed→active）是不同端点。净值型调 /activate 由后端拒绝。
  activateLedger: (code: string) =>
    request<Portfolio>({ method: "POST", url: `/portfolios/${code}/activate` }),

  // 仅「draft 且无任何关联记录」的空壳组合可删（#820）；其余形态由 close/reactivate 管理
  delete: (code: string) =>
    request<{ message: string }>({ method: "DELETE", url: `/portfolios/${code}` }),

  getNavHistory: (code: string, params?: { start_date?: string; end_date?: string }) =>
    request<NavHistoryRecord[]>({ method: "GET", url: `/portfolios/${code}/nav-history`, params }),

  getReturns: (code: string) =>
    request<PortfolioReturns>({ method: "GET", url: `/portfolios/${code}/returns` }),

  // 全量绩效指标（TWR / MWR / 区间收益 / 回撤 / 波动率）
  getPerformance: (code: string) =>
    request<PortfolioPerformance>({ method: "GET", url: `/portfolios/${code}/performance` }),

  getAvailableCash: (code: string, platformCode?: string | null) =>
    request<{ portfolio_code: string; available_cash: number; platform_code?: string }>({
      method: "GET",
      url: `/positions/portfolio/${code}/available-cash`,
      params: platformCode ? { platform_code: platformCode } : undefined,
    }),

  getInvestors: (code: string) =>
    request<PortfolioInvestorItem[]>({
      method: "GET",
      url: `/portfolios/${code}/investors`,
    }),
};

// 持仓管理 API（与组合强相关，归入此模块）
export const positionApi = {
  list: (portfolioCode: string, params?: { page?: number; page_size?: number; snapshot_date?: string }) =>
    request<PaginatedResponse<Position>>({
      method: "GET",
      url: `/positions`,
      params: { portfolio_code: portfolioCode, ...params },
    }),

  create: (data: PositionCreate) =>
    request<Position>({ method: "POST", url: "/positions", data }),

  update: (id: number, data: PositionUpdate) =>
    request<Position>({ method: "PUT", url: `/positions/${id}`, data }),

  // 产品可用份额（卖出口径，issue #67）
  getAvailableShares: (portfolioCode: string, productCode: string, market?: string) =>
    request<{ portfolio_code: string; product_code: string; market?: string; available_shares: number }>({
      method: "GET",
      url: `/positions/portfolio/${portfolioCode}/product/${productCode}/available-shares`,
      params: market ? { market } : undefined,
    }),

  // 投资人可用份额（赎回口径，issue #67）
  getInvestorAvailableShares: (portfolioCode: string, investorCode: string) =>
    request<{ portfolio_code: string; investor_code: string; available_shares: number }>({
      method: "GET",
      url: `/positions/portfolio/${portfolioCode}/investor/${investorCode}/available-shares`,
    }),

  // #595 §4.5/#976：更新可用现金（写 manual_market_value，按日期绝对替换）
  updateCashPosition: (portfolioCode: string, amount: number, platformCode: string, updateDate?: string) =>
    request<CashPositionUpdateResponse>({
      method: "POST",
      url: `/positions/portfolio/${portfolioCode}/cash-position`,
      data: { cash_amount: amount, platform_code: platformCode, update_date: updateDate },
    }),

  // #976：该日可用现金（更新前）参照值
  getCashReference: (portfolioCode: string, platformCode: string, valueDate: string) =>
    request<CashReferenceResponse>({
      method: "GET",
      url: `/positions/portfolio/${portfolioCode}/cash-position/reference`,
      params: { platform_code: platformCode, value_date: valueDate },
    }),

  // #595 §4.5：查询现金更新记录
  listCashOverrides: (portfolioCode: string, params?: { platform_code?: string; start_date?: string; end_date?: string }) =>
    request<CashOverrideListResponse>({
      method: "GET",
      url: `/positions/portfolio/${portfolioCode}/cash-position`,
      params,
    }),

  // #595 §4.5/#976：撤销更新记录（删除记录、留审计，回退到该日可用现金）
  deleteCashOverride: (portfolioCode: string, platformCode: string, updateDate: string) =>
    request<{
      success: boolean;
      message: string;
      deleted_value?: number;
      requires_snapshot_regen?: boolean;
    }>({
      method: "DELETE",
      url: `/positions/portfolio/${portfolioCode}/cash-position`,
      params: { platform_code: platformCode, update_date: updateDate },
    }),

  // #595 组合详情页双视图：按产品 / 按平台聚合
  getHoldingsByProduct: (portfolioCode: string, returnPeriod: HoldingReturnPeriod = "y1") =>
    request<HoldingsByProductResponse>({
      method: "GET",
      url: `/positions/portfolio/${portfolioCode}/holdings/by-product`,
      params: { return_period: returnPeriod },
    }),

  getHoldingsByPlatform: (portfolioCode: string) =>
    request<HoldingsByPlatformResponse>({
      method: "GET",
      url: `/positions/portfolio/${portfolioCode}/holdings/by-platform`,
    }),
};
