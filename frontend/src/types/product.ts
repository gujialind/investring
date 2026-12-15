export type ProductReturnPeriod = "m3" | "y1" | "y3";
/** 组合持仓表头五档（#992）；与后端 HoldingReturnPeriod 对齐。 */
export type HoldingReturnPeriod = "m1" | "m3" | "y1" | "y3" | "ytd";
export type ProductSort = "created" | "return_desc" | "return_asc";
export type ProductReturnReason = "missing" | "history_insufficient" | "not_applicable" | "invalid_base";

export interface ProductMarketSummary {
  latest_value: number | null;
  latest_value_date: string | null;
  value_basis: "unit" | "price" | null;
  interval_returns: Record<ProductReturnPeriod, number | null>;
  return_reasons: Record<ProductReturnPeriod, ProductReturnReason | null>;
  return_basis: "accumulated" | "unit" | "price" | null;
  return_as_of: string | null;
}

export type ProductTags = Pick<ProductUpdate,
  "asset_class_code" | "region_code" | "style_code" | "size_code" | "segment_code"
>;

export interface BatchProductTagsRequest {
  products: { code: string; market: string }[];
  tags: ProductTags;
}

export interface BatchProductTagsResponse {
  updated_count: number;
  unchanged_count: number;
  message: string;
}

export interface Product {
  code: string;
  market?: string;
  name: string;
  product_type: string;
  /** 港互认 6 位内地销售代码（#705）：仅 HK_MUTUAL 有值，映射不可得为 null */
  hk_sale_code?: string | null;
  /** 显示码（#705）：人眼口径标准代码，后端单点派生；标识符用途仍用 code */
  display_code: string;
  // 五维度标签（issue #128）：股票必填 region/style/size；债券必填 region+segment；
  // 商品/现金 region/style/size 为 NULL；IN_TRANSIT 虚拟产品全 NULL
  asset_class_code?: string | null;
  region_code?: string | null;
  style_code?: string | null;
  size_code?: string | null;
  segment_code?: string | null;
  confirm_days: number;
  /** issue #228：快照估值取价滞后交易日数（0=当日、N=前第 N 个交易日；场外 QDII/互认基金=1） */
  nav_lag_days: number;
  /** 展示标签（issue #228 起不参与快照取价判断，取价看 nav_lag_days） */
  is_qdii: boolean;
  /** issue #856：停用标记（false 只挡新建调仓；存量记录/份额事件/净值同步不受影响） */
  is_active: boolean;
  data_source?: string;
  /** 列可空：迁移 0006 裸 SQL 种入的 IN_TRANSIT 行恒为 null（#487 评审订正） */
  data_source_status: string | null;
  last_sync_at?: string;
  created_at?: string;
  updated_at?: string;
  market_summary?: ProductMarketSummary | null;
}

export interface ProductCreate {
  code: string;
  market?: string;
  name: string;
  product_type: string;
  asset_class_code?: string;
  region_code?: string;
  style_code?: string;
  size_code?: string;
  segment_code?: string;
  /** #231/#236/#241：显式传入优先（后端校验）；不传由后端按市场+QDII 推导 */
  confirm_days?: number;
  /** issue #228：快照估值取价滞后交易日数（默认 0） */
  nav_lag_days?: number;
  is_qdii?: boolean;
  /** 数据源（后端按市场推导：HK→akshare，其余→tushare；显式传入优先） */
  data_source?: string;
  /** issue #90：创建后立即回填历史净值（同步失败不阻断创建） */
  sync_history?: boolean;
}

export interface ProductUpdate {
  name?: string;
  // issue #232：产品类型可纠错（后端枚举校验，非法值 422）
  product_type?: string;
  // 维度字段允许显式 null（清空）：后端 exclude_unset 语义下 null 会进入合并校验
  asset_class_code?: string | null;
  region_code?: string | null;
  style_code?: string | null;
  size_code?: string | null;
  segment_code?: string | null;
  confirm_days?: number;
  /** issue #228：纯显式更新（不传不改） */
  nav_lag_days?: number;
  is_qdii?: boolean;
  /** issue #856：停用/启用（不传不改；虚拟产品禁止停用，后端守卫） */
  is_active?: boolean;
  /** issue #880：数据源切换（不传不改；枚举/市场兼容/连通检测后端校验） */
  data_source?: string;
}
