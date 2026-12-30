// 字段与后端 schemas/nav_price_exception.py 严格对齐（#1198 PR2）

/** 上游复查结果（显式 discover 且 recheck_upstream=true 时才有；自动路径恒为 null） */
export interface NavPriceExceptionUpstreamRecheck {
  checked: boolean;
  has_nav: boolean | null;
  data_source: string;
  error: string | null;
}

/**
 * 候选证据（后端 `nav_price_exception_service._candidate_evidence`）。
 * 人工登记行（source=manual）无证据，字段整体为 null。
 */
export interface NavPriceExceptionEvidence {
  portfolio_code?: string | null;
  target_date?: string | null;
  nav_rule?: string | null;
  reason?: string | null;
  prior_price_date?: string | null;
  prior_unit_price?: number | null;
  next_price_date?: string | null;
  next_unit_price?: number | null;
  /** 其后日期已有净值 → 排除清盘 / 停更 */
  has_later_nav?: boolean | null;
  sync_window_start?: string | null;
  /** 同步回看窗已覆盖该日仍无记录 → 缺记录可作「上游本无该日净值」的证据 */
  sync_lookback_covered?: boolean | null;
  upstream_recheck?: NavPriceExceptionUpstreamRecheck | null;
}

export type NavPriceExceptionStatus = "candidate" | "confirmed" | "rejected" | "revoked";

export interface NavPriceException {
  id: number;
  product_code: string;
  market: string;
  /** 名义取价日（例外键），不是实际取价日 */
  price_date: string;
  treatment: string;
  status: NavPriceExceptionStatus;
  /** auto=自动发现候选，manual=人工直接登记 */
  source: string;
  reason?: string | null;
  source_ref?: string | null;
  evidence?: NavPriceExceptionEvidence | null;
  created_by?: string | null;
  confirmed_by?: string | null;
  confirmed_at?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface NavPriceExceptionListParams {
  status?: NavPriceExceptionStatus;
  product_code?: string;
  market?: string;
  page?: number;
  page_size?: number;
}
