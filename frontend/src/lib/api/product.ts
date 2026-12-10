import { request, ApiException } from "./client";
import type { BatchProductTagsRequest, BatchProductTagsResponse, Product, ProductCreate, ProductUpdate, ProductReturnPeriod, ProductSort } from "@/types/product";
import { PaginatedResponse } from "@/types/common";

// --- #595 §5.3 产品详情页净值数据（步骤③-1 后端端点的前端契约） ---

/**
 * 历史净值行：单位净值必有；累计净值与日涨跌可空，两者成因不同（#692 更正归因）。
 * 累计净值为空 = 场内行情源不提供该字段，或港互认上游 `ACCNAV` 逐基金分档、该基金整列
 * 为空（#703）；场外源（tushare 与 akshare，#704）逐日有值。净值曲线与区间收益率优先
 * 按累计净值算，累计净值覆盖不足时回退单位净值，口径见 `ProductNavAnalysis.nav_basis`。
 * 日涨跌为空 = 该产品首条记录无基准，或上游未提供且本地不满足推导条件。日涨跌是百分数
 * （1.2195 即 1.2195%），前端不再乘 100。
 */
export interface NavHistoryItem {
  price_date: string;
  unit_price: number;
  accumulated_nav: number | null;
  pct_change: number | null;
}

export interface NavHistoryPage {
  items: NavHistoryItem[];
  total: number;
  /** 信封回显请求参数（#637 L2 评审 S1，与全仓分页信封对齐） */
  page: number;
  page_size: number;
}

/** 区间收益率（百分数 4dp；历史不足窗口期为 null，前端显示占位）。 */
export interface ProductIntervalReturns {
  m1: number | null;
  m3: number | null;
  m6: number | null;
  y1: number | null;
  y3: number | null;
  ytd: number | null;
  all: number | null;
}

export interface NavCurvePoint {
  date: string;
  /** 字段名沿用后端契约（#703）：`nav_basis === "unit"` 时装的是单位净值/场内收盘价。 */
  accumulated_nav: number;
}

/** 累计净值非空记录不足单位净值半数时回退 unit；两种比值都非严格分红再投资总回报。 */
export type NavBasis = "accumulated" | "unit";

export interface ProductNavAnalysis {
  curve: NavCurvePoint[];
  interval_returns: ProductIntervalReturns;
  nav_basis: NavBasis;
}

/** 净值曲线区间（与后端 nav-analysis 的 range 参数同码） */
export type NavAnalysisRange = "1m" | "3m" | "6m" | "1y";

/**
 * market 是后端必填路径参数：缺失时抛 ApiException 而不是拼出 `/products/CODE/` 这类
 * 带空段的畸形 URL（会得到令人困惑的 307/404/405）。
 */
function requireMarket(market: string | undefined, action: string): string {
  if (!market) {
    throw new ApiException(
      "MARKET_REQUIRED",
      `${action}需指定市场（market），现金类产品不支持此操作`,
      422
    );
  }
  return market;
}

/**
 * 产品列表查询参数。维度筛选参数（issue #128）：asset_class/region/style/size/segment 五维 code；
 * keyword（issue #155）：code/name 模糊匹配，与其余参数 AND 叠加；
 * confirm_days/nav_lag_days/is_qdii（issue #238）：属性等值筛选（0/false 为合法值，
 * axios 只丢 undefined，显式传 0/false 正常序列化）。
 */
export interface ProductListParams {
  page?: number;
  page_size?: number;
  product_type?: string;
  market?: string;
  data_source?: string;
  keyword?: string;
  confirm_days?: number;
  nav_lag_days?: number;
  is_qdii?: boolean;
  /** issue #856：停用筛选（false 为合法值，axios 正常序列化）；不传则全量含停用 */
  is_active?: boolean;
  asset_class_code?: string;
  region_code?: string;
  style_code?: string;
  size_code?: string;
  segment_code?: string;
  /** issue #327：后端默认排除虚拟产品（product_type 为 CASH/IN_TRANSIT），管理页传 true 展示全部 */
  include_virtual?: boolean;
  include_metrics?: boolean;
  return_period?: ProductReturnPeriod;
  sort?: ProductSort;
}

export const productApi = {
  list: (params?: ProductListParams) =>
    request<PaginatedResponse<Product>>({ method: "GET", url: "/products", params }),

  // 后端两个端点：/products/{code}/{market} 精确匹配；/products/{code} 自动解析（一码多市场时抛 MARKET_AMBIGUOUS）。
  // market 不能用 query 传（后端不接收，会被忽略）
  get: (code: string, market?: string) =>
    request<Product>({ method: "GET", url: market ? `/products/${code}/${market}` : `/products/${code}` }),

  create: (data: ProductCreate) =>
    request<Product>({ method: "POST", url: "/products", data }),

  // 以下端点 market 为必填路径参数，缺失时尽早报错而不是发出尾部带空段的畸形 URL
  update: (code: string, data: ProductUpdate, market?: string) =>
    request<Product>({ method: "PUT", url: `/products/${code}/${requireMarket(market, "更新产品")}`, data }),

  delete: (code: string, market?: string) =>
    request<{ message: string }>({ method: "DELETE", url: `/products/${code}/${requireMarket(market, "删除产品")}` }),

  // #882 批量切换数据源（admin）：整批预校验 + 源级快检 fail-fast，受理返回 job_id，
  // 终态经 syncJobApi.get / details 轮询（异步 job，逐产品探测约 50–150s）
  batchSetDataSource: (data: { products: { code: string; market: string }[]; data_source: string }) =>
    request<{ job_id: number; status: string; message: string }>({
      method: "POST",
      url: "/products/batch-data-source",
      data,
    }),

  batchSetTags: (data: BatchProductTagsRequest) =>
    request<BatchProductTagsResponse>({ method: "POST", url: "/products/batch-tags", data }),

  syncHistory: (code: string, market?: string, data?: { start_date?: string; end_date?: string }) =>
    request<{ message: string; synced_count?: number; new_count?: number }>({
      method: "POST",
      url: `/market-data/products/${code}/${requireMarket(market, "同步历史价格")}/sync-history`,
      data,
    }),

  // #595 §5.3 产品详情页：历史净值分页（日期降序，首屏 5 行 + 查看更多）
  getNavHistory: (
    code: string,
    market: string,
    params?: { page?: number; page_size?: number; start_date?: string; end_date?: string }
  ) =>
    request<NavHistoryPage>({
      method: "GET",
      url: `/market-data/products/${code}/${market}/nav-history`,
      params,
    }),

  // #595 §5.3 产品详情页：区间累计净值曲线 + 区间收益率
  getNavAnalysis: (code: string, market: string, range: NavAnalysisRange) =>
    request<ProductNavAnalysis>({
      method: "GET",
      url: `/market-data/products/${code}/${market}/nav-analysis`,
      params: { range },
    }),
};
