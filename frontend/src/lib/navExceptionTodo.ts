import { formatNumber } from "@/lib/utils";
import type {
  NavPriceException,
  NavPriceExceptionUpstreamRecheck,
} from "@/types/nav-exception";

/**
 * 取价例外待办的证据文案单点（#1198 PR2）。
 *
 * 纯函数：组件只负责排版，文案与口径在此收口，避免「仪表盘任务卡」与「设置页日志」
 * 两处各写一份而漂移。全部中文——上游复查的分类码是后端内部标识，不上屏。
 */

const UPSTREAM_ERROR_LABELS: Record<string, string> = {
  unreachable: "数据源暂时不可达",
  auth_error: "数据源鉴权失败",
  unsupported_data_source: "该数据源不支持复查",
};

export function describeUpstreamRecheck(
  recheck?: NavPriceExceptionUpstreamRecheck | null,
): string {
  if (!recheck) return "上游复查：未执行";
  if (!recheck.checked) {
    const label = recheck.error ? UPSTREAM_ERROR_LABELS[recheck.error] : null;
    return label ? `上游复查失败：${label}` : "上游复查失败";
  }
  return recheck.has_nav ? "上游复查：该日上游有净值" : "上游复查：该日上游无净值";
}

/** 候选证据逐条上屏文案；无证据（人工登记行）返回空数组。 */
export function buildEvidenceLines(exception: NavPriceException): string[] {
  const evidence = exception.evidence;
  if (!evidence) return [];

  const lines: string[] = [
    // 恒上屏：这两个字段是「登记为例外并重算」的作用对象，缺失时也要看得见
    `组合 ${evidence.portfolio_code ?? "--"} · 目标快照日 ${evidence.target_date ?? "--"}`,
  ];
  lines.push(
    evidence.prior_price_date
      ? `最近可用净值 ${evidence.prior_price_date} · ${formatNumber(evidence.prior_unit_price, 4)}`
      : "名义日之前无已入库净值",
  );
  lines.push(
    evidence.has_later_nav
      ? `其后已有净值 ${evidence.next_price_date ?? "--"} · ${formatNumber(evidence.next_unit_price, 4)}`
      : "其后日期尚无净值（需人工排除清盘 / 停更）",
  );
  lines.push(
    evidence.sync_lookback_covered
      ? "同步回看窗已覆盖该日仍无记录"
      : "同步回看窗未覆盖该日（缺记录不能证明上游没有）",
  );
  lines.push(describeUpstreamRecheck(evidence.upstream_recheck));
  return lines;
}

/** 候选项标题：产品(市场) 名义取价日——例外键，不与实际取价日混用。 */
export function describeExceptionKey(exception: NavPriceException): string {
  return `${exception.product_code}(${exception.market}) 名义取价日 ${exception.price_date}`;
}
