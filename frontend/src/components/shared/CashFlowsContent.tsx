"use client";

import PageHeader from "@/components/shared/PageHeader";

import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { subYears } from "date-fns";
import type { DateRange } from "react-day-picker";
import {
  ArrowLeftRight,
  Filter,
  Info,
  Loader2,
  Pencil,
  Undo,
} from "lucide-react";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { DateRangePicker } from "@/components/ui/date-range-picker";

import LoadingState from "@/components/shared/LoadingState";
import EmptyState from "@/components/shared/EmptyState";
import QueryErrorState from "@/components/shared/QueryErrorState";
import MobileFilterSheet from "@/components/shared/MobileFilterSheet";
import PaginationBar from "@/components/shared/PaginationBar";
import RowActionButton from "@/components/shared/RowActionButton";
import SearchablePlatformSelect from "@/components/shared/SearchablePlatformSelect";
import ConfirmDialog from "@/components/shared/dialogs/ConfirmDialog";
import CancelTransferDialog from "@/components/shared/dialogs/CancelTransferDialog";
import { useRoleCheck } from "@/hooks/useAuth";
import { useDraftFilters } from "@/hooks/useDraftFilters";
import CashTransferDialog from "@/components/shared/dialogs/CashTransferDialog";
import CashTransferListDialog from "@/components/shared/dialogs/CashTransferListDialog";
import CashMarketValueUpdateDialog from "@/components/shared/dialogs/CashMarketValueUpdateDialog";
import CashOverrideDetailDialog from "@/components/shared/dialogs/CashOverrideDetailDialog";
import TradeDetailDialog from "@/components/shared/dialogs/TradeDetailDialog";

import { cn, formatNumber, formatSignedCurrency, getNumberCellClass, toDateOnly } from "@/lib/utils";
import { getErrorMessage, type CashFlowListParams } from "@/lib/api";
import { filterDateRangeError } from "@/lib/draftFilter";
import type { CashFlowPairRef, CashFlowRow, CashFlowStatusFilter, CashFlowType } from "@/types/cash-flow";
import {
  amountNote,
  balanceSpans,
  cashFlowAmountText,
  cashFlowDotColor,
  cashFlowRangeCaption,
  cashFlowStatusBadgeVariant,
  CASH_FLOW_INFLOW_LABEL,
  CASH_FLOW_OUTFLOW_LABEL,
  CASH_FLOW_STATUS_OPTIONS,
  CASH_FLOW_TYPE_OPTIONS,
  dayQueryNotice,
  formatBalanceCurrency,
  formatBareSigned,
  normalizeMoneyText,
  projectedBalance,
  sameDayOthersCount,
  toAmount,
} from "@/lib/cashFlows";
import { useChartTheme } from "@/hooks/useChartTheme";
import { useCashFlowBreakdown, useCashFlowDay, useCashFlowList } from "@/hooks/useCashFlow";
import { usePortfolio } from "@/hooks/usePortfolio";
import { usePlatformList } from "@/hooks/usePlatform";
import { useConfirmCashTransfer } from "@/hooks/useCashTransfer";
import { useDeleteCashOverride } from "@/hooks/usePosition";

interface CashFlowsContentProps {
  /** 链接前缀：桌面 ""，移动 "/m"（拼 `/portfolio/{code}`） */
  basePath: "" | "/m";
  variant?: "desktop" | "mobile";
}

interface CashFlowFilters {
  range: DateRange | undefined;
  statusFilter: CashFlowStatusFilter | undefined;
  platformFilter: string | undefined;
  flowTypeFilter: CashFlowType | undefined;
}

function createDefaultCashFlowFilters(): CashFlowFilters {
  return {
    range: defaultRange(),
    statusFilter: undefined,
    platformFilter: undefined,
    flowTypeFilter: undefined,
  };
}

/** 默认区间：下界近 1 年、上界**开放**（to=undefined）——否则预计到账日在未来的
 *  在途行会被默认视图整批藏掉（mockup 决策「区间上界默认开放」）。 */
function defaultRange(): DateRange {
  return { from: subYears(new Date(), 1), to: undefined };
}

function isDefaultRange(range: DateRange | undefined): boolean {
  return (
    !!range?.from &&
    range.to === undefined &&
    toDateOnly(range.from) === toDateOnly(subYears(new Date(), 1))
  );
}

/** 行唯一键：一笔现金变动 = 一条账本来源记录（trade CASH 腿 / 事件 / mmv），origin_ref 唯一 */
function rowKey(row: CashFlowRow): string {
  return `${row.origin_ref.kind}#${row.origin_ref.id}`;
}

/**
 * 现金流水页内容（桌面/移动共用，issue #725）。
 *
 * 数据来自端点 `GET /portfolios/{code}/cash-flows`：列表与 overview 四卡常驻，
 * platform_breakdown 仅在构成弹窗打开时独立请求（读侧口径见业务规则 rule-cash）；
 * 方向标签一律消费后端 `flow_type_label`，前端不重算方向（mockup 的申赎方向是错的、
 * 不作基线）。余额列与「日期·平台」
 * 组列按 (平台, 现金日期) rowSpan 合并；「当日另有 N 笔」与详情对账块经 `useCashFlowDay`
 * 取同 (平台, 日) 全组行（解除类型筛选），故在类型筛选态下也能自证日终余额。
 */
export default function CashFlowsContent({ basePath, variant = "desktop" }: CashFlowsContentProps) {
  const theme = useChartTheme();
  const params = useParams();
  const code = params.code as string;
  const isMobile = variant === "mobile";

  // 筛选状态（visual-spec §9）：空字段 undefined，axios 不传参；移动端先编辑草稿，应用后生效
  const filterDefaults = useMemo(() => createDefaultCashFlowFilters(), []);
  const {
    applied: filters,
    draft: draftFilters,
    isOpen: filterOpen,
    error: filterError,
    isValid: filtersValid,
    setApplied,
    setDraft,
    openDraft,
    discardDraft,
    resetDraft,
    resetApplied,
    apply,
  } = useDraftFilters<CashFlowFilters>(filterDefaults, createDefaultCashFlowFilters, (draft) =>
    filterDateRangeError(draft.range)
  );
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);

  // 页头三入口（复用既有现金弹窗）+ 构成弹窗 + 行级详情/当日弹窗
  const [transferOpen, setTransferOpen] = useState(false);
  const [transferListOpen, setTransferListOpen] = useState(false);
  const [transferGroup, setTransferGroup] = useState<string | undefined>(undefined);
  // #789 关联业务 fund_leg → 只读交易详情弹窗（嵌套在本页弹窗之上打开）
  const [pairTradeId, setPairTradeId] = useState<number | null>(null);
  const [marketValueOpen, setMarketValueOpen] = useState(false);
  const [marketValuePlatform, setMarketValuePlatform] = useState<string | undefined>(undefined);
  // #976：重估行「修改」预填该平台 + 更新日期
  const [marketValueDate, setMarketValueDate] = useState<string | undefined>(undefined);
  // #976：已写入快照的更新记录详情（只读）
  const [overrideDetail, setOverrideDetail] = useState<{
    platformCode: string;
    valueDate: string;
  } | null>(null);
  const [breakdownOpen, setBreakdownOpen] = useState(false);
  const [detailRow, setDetailRow] = useState<CashFlowRow | null>(null);
  const [sameDayRow, setSameDayRow] = useState<CashFlowRow | null>(null);
  // 撤销重估二次确认目标（危险操作，visual-spec §14）
  const [revokeRow, setRevokeRow] = useState<CashFlowRow | null>(null);
  // 撤销转移目标（#788：转移类流水详情弹窗危险操作区）
  const [cancelTransferRow, setCancelTransferRow] = useState<CashFlowRow | null>(null);
  const { isAdmin } = useRoleCheck();

  const { range, statusFilter, platformFilter, flowTypeFilter } = filters;
  const listParams: CashFlowListParams = {
    from_date: range?.from ? toDateOnly(range.from) : undefined,
    to_date: range?.to ? toDateOnly(range.to) : undefined,
    status: statusFilter,
    platform_code: platformFilter,
    flow_type: flowTypeFilter,
    page,
    page_size: pageSize,
  };

  const { data, isLoading, isFetching, isError, error, refetch } = useCashFlowList(code, listParams);
  const {
    data: portfolio,
    isLoading: portfolioLoading,
    isError: portfolioError,
    error: portfolioErr,
    refetch: refetchPortfolio,
  } = usePortfolio(code);
  const {
    data: breakdown,
    isLoading: breakdownLoading,
    isFetching: breakdownFetching,
    isError: breakdownIsError,
    error: breakdownError,
    refetch: refetchBreakdown,
  } = useCashFlowBreakdown(
    code,
    {
      from_date: listParams.from_date,
      to_date: listParams.to_date,
      status: listParams.status,
      flow_type: listParams.flow_type,
    },
    breakdownOpen
  );
  const { data: platformsData } = usePlatformList({ page_size: 100 });

  // 详情 / 当日弹窗打开时取同 (平台, 现金日期) 全组行（不带类型/状态筛选）。
  // 对账块与「共 N 笔」计数一律消费**未过滤**的 dayGroupRows（#727 Blocker 2）：
  // useCashFlowDay 本就不带 status，若再按页内状态筛选二次过滤，筛「在途」时打开
  // pending 行详情会把同日已生效变动从对账块里筛掉，日终余额失去来源、自我否证。
  const dialogRow = detailRow ?? sameDayRow;
  const {
    data: dayData,
    isError: dayIsError,
    error: dayErr,
    refetch: refetchDay,
  } = useCashFlowDay(
    code,
    dialogRow?.platform_code ?? null,
    dialogRow?.cash_date ?? null,
    !!dialogRow
  );

  const confirmTransfer = useConfirmCashTransfer(code);
  const deleteOverride = useDeleteCashOverride(code);

  const rows = data?.items ?? [];
  const total = data?.total ?? 0;
  const overview = data?.overview;
  const platforms = useMemo(() => platformsData?.items ?? [], [platformsData]);
  const platformNameMap = useMemo(
    () => new Map(platforms.map((p) => [p.code, p.name])),
    [platforms]
  );
  const pname = (c: string | null | undefined) =>
    c ? (platformNameMap.get(c) ?? c) : "--";

  const hasNonDefaultFilter =
    statusFilter !== undefined ||
    platformFilter !== undefined ||
    flowTypeFilter !== undefined ||
    !isDefaultRange(range);
  const activeFilterCount =
    (statusFilter ? 1 : 0) +
    (platformFilter ? 1 : 0) +
    (flowTypeFilter ? 1 : 0) +
    (isDefaultRange(range) ? 0 : 1);

  const updateAppliedFilters = (patch: Partial<CashFlowFilters>) => {
    setApplied(patch);
    setPage(1);
  };

  const resetFilters = () => {
    resetApplied();
    setPage(1);
  };

  // 撤销/删除使 total 收敛到更少的页时自动回到最后一页（#727 N1）：
  // 否则停在越界页码，屏幕落「暂无现金流水」且分页条无可点页码、无法恢复。
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  useEffect(() => {
    if (page > totalPages) setPage(totalPages);
  }, [page, totalPages]);

  const spans = balanceSpans(rows);

  // ---- 概览四卡文案（存量卡只随平台筛选切 scope；流量卡随全部筛选）----
  const today = toDateOnly(new Date());
  const stockScope = platformFilter ? pname(platformFilter) : "组合级";
  const flowScope = flowTypeFilter || statusFilter ? "当前筛选" : stockScope;
  const flowNote = isMobile
    ? `仅已到账 · ${platformFilter ? "含转移" : "不含转移"}`
    : `仅已到账 · ${platformFilter ? "含转移/不含重估" : "不含转移/重估"}`;

  const statCards = overview
    ? [
        {
          key: "available",
          label: "可用现金",
          value: formatBalanceCurrency(overview.available),
          note: isMobile ? `${stockScope} · 截至 ${today}` : `${stockScope} · 截至今日（仅随平台筛选变）`,
          warn: false,
        },
        {
          key: "in_transit",
          label: "在途资金",
          value: formatBalanceCurrency(overview.in_transit),
          note: isMobile ? "不计可用现金" : "按到账平台归属 · 不计可用现金",
          warn: true,
        },
        {
          key: "inflow",
          label: CASH_FLOW_INFLOW_LABEL,
          value: formatSignedCurrency(overview.inflow),
          note: `${flowScope} · ${flowNote}`,
          warn: false,
        },
        {
          key: "outflow",
          label: CASH_FLOW_OUTFLOW_LABEL,
          value: formatSignedCurrency(overview.outflow),
          note: `${flowScope} · ${flowNote}`,
          warn: false,
        },
      ]
    : [];

  // 宽值降列（#730 移动端 / #745 桌面）：判据取「格式化后字符串长度」而非数值量级——
  // 同为 1e7 量级，正金额 ¥12,345,678.90 是 14 字符，带负号才是 15 字符。
  // 移动端（§5 登记的 390px 实测）：双列卡内容宽 146px，text-lg 下 15 字符需 162px，
  // 吃满 16px 列间距与邻卡相接；故 ≥15 降单列（内容宽约 308px），字号不降档。
  // 桌面（#745 的 1280 实测）：四列卡内容宽 216px，text-2xl 下 15 字符 216px 尚余
  // 15px 间隙，16 字符（-¥123,456,789.01）只剩约 1px，18 字符（-¥1,234,567,890.12，
  // 10 位）实测 −27.75px 已叠印（16→18 是多一个千分位逗号，不是多一位数字）；
  // 故桌面阈值取 ≥16 降两列（内容宽约 448px）。两端列宽与字号不同，不共用一个长度值。
  const wideValue = statCards.some((s) => s.value.length >= 15);
  const wideValueDesktop = statCards.some((s) => s.value.length >= 16);

  // ---- 行操作 ----
  const openDetail = (row: CashFlowRow) => setDetailRow(row);
  const openSameDay = (row: CashFlowRow) => setSameDayRow(row);

  const handleConfirm = (row: CashFlowRow) => {
    const group = row.origin_ref.transfer_group;
    if (!group) return;
    // 读侧刷新由 useConfirmCashTransfer 的 onSuccess 统一失效 cashFlows.root（#727 B1）
    confirmTransfer.mutate(group);
  };
  const handleRevoke = () => {
    if (!revokeRow) return;
    deleteOverride.mutate(
      { platformCode: revokeRow.platform_code, updateDate: revokeRow.cash_date },
      { onSuccess: () => setRevokeRow(null) }
    );
  };

  const renderAction = (row: CashFlowRow) => {
    if (row.action.kind === "confirm") {
      return (
        <div className="flex items-center justify-end gap-1">
          <RowActionButton
            icon={Info}
            label="详情"
            testId="row-detail"
            onClick={() => openDetail(row)}
          />
          {/* 文本例外（visual-spec §8）：状态推进 + 动态业务文案，保留 outline 文本 + spinner */}
          <Button
            variant="outline"
            size="sm"
            data-testid="row-action"
            disabled={confirmTransfer.isPending}
            onClick={() => handleConfirm(row)}
          >
            {confirmTransfer.isPending && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
            {row.action.label}
          </Button>
        </div>
      );
    }
    if (row.action.kind === "revoke") {
      // #976：更新记录相关入口均依赖 admin 端点（列表 / reference / 审计），
      // 非 admin 只读浏览时不给写入口与详情，避免点开即 403
      if (!isAdmin) return null;
      // #976：未写入快照的更新记录 = 原记录上「修改」（同键 upsert，一天一条）+ 撤销（删除）
      return (
        <div className="flex items-center justify-end gap-1">
          {row.baked === false && (
            <RowActionButton
              icon={Pencil}
              label="修改"
              testId="row-edit"
              onClick={() => {
                setMarketValuePlatform(row.platform_code);
                setMarketValueDate(row.cash_date);
                setMarketValueOpen(true);
              }}
            />
          )}
          <RowActionButton
            icon={Undo}
            label={row.action.label}
            destructive
            testId="row-action"
            onClick={() => setRevokeRow(row)}
          />
        </div>
      );
    }
    if (row.is_override && !isAdmin) return null;
    return (
      <RowActionButton
        icon={Info}
        label={row.action.label}
        testId="row-action"
        onClick={() =>
          row.is_override
            ? setOverrideDetail({ platformCode: row.platform_code, valueDate: row.cash_date })
            : openDetail(row)
        }
      />
    );
  };

  const typeChip = (row: CashFlowRow) => (
    <Badge variant="neutral">
      <span
        className="mr-1.5 h-1.5 w-1.5 shrink-0 rounded-full"
        style={{ background: cashFlowDotColor(row, theme) }}
      />
      {row.flow_type_label}
    </Badge>
  );

  // ---- 对账块（详情 / 当日弹窗共用）：前日终 → 当日已生效 → 日终 ----
  const renderRecon = (origin: CashFlowRow, groupRows: CashFlowRow[], hiddenCount = 0) => {
    const effects = groupRows.filter((r) => r.settled && !r.is_override);
    const hasOverride = groupRows.some((r) => r.settled && r.is_override);
    const prev = origin.prev_day_balance;
    const end = origin.platform_end_of_day_balance;
    return (
      <div className="rounded-md border bg-muted/30 p-3 text-sm" data-testid="recon-block">
        <div className="mb-2 font-medium">
          {pname(origin.platform_code)} · {origin.cash_date} 当日可用现金对账
        </div>
        <div className="flex items-center justify-between py-0.5">
          <span className="text-muted-foreground">
            {prev === null || prev === undefined ? "期初（区间下界前）" : "前一交易日日终"}
          </span>
          <span className="number-cell">{formatBalanceCurrency(prev)}</span>
        </div>
        {effects.length === 0 && !hasOverride ? (
          <div className="flex items-center justify-between py-0.5 text-muted-foreground">
            <span>当日无已生效变动{origin.settled ? "" : "（本笔未到账，不计入）"}</span>
            <span className="number-cell">--</span>
          </div>
        ) : (
          effects.map((e) => (
            <div className="flex items-center justify-between py-0.5" key={rowKey(e)}>
              <span className="text-muted-foreground">当日已生效 · {e.flow_type_label}</span>
              <span className="number-cell">{formatBareSigned(e.amount)}</span>
            </div>
          ))
        )}
        {hasOverride && (
          <div className="py-0.5 text-xs text-muted-foreground">
            同日更新可用现金以更新值作为当日可用现金（吸收当日已生效增量），日终以更新值为准。
          </div>
        )}
        {hiddenCount > 0 && (
          <div className="py-0.5 text-xs text-warning-foreground" data-testid="day-truncated">
            另有 {hiddenCount} 笔超出单次取数上限（{groupRows.length} 笔）未列入，故上方明细加总不等于当日可用现金；当日可用现金仍为后端权威值。
          </div>
        )}
        <div className="mt-1 flex items-center justify-between border-t pt-1 font-medium">
          <span>当日可用现金</span>
          <span className="number-cell">{formatBalanceCurrency(end)}</span>
        </div>
      </div>
    );
  };

  // 同日全组行（未过滤，对账块与「共 N 笔」的唯一数据源）与当日弹窗表格行集
  // （解除类型筛选、保留当前状态筛选——表格自身维持筛选行为，mockup `sameDayRows` 口径）
  const dayGroupRows = useMemo(() => dayData?.items ?? [], [dayData?.items]);
  const dayRows = useMemo(() => {
    if (!statusFilter) return dayGroupRows;
    return dayGroupRows.filter((r) => (statusFilter === "settled" ? r.settled : !r.settled));
  }, [dayGroupRows, statusFilter]);

  // 弹窗内同日查询的加载 / 失败态（#727 S2，visual-spec §14 Dialog 形态：失败走
  // destructive inline Alert + 重试）。不得在查询未落地时用单行兜底冒充全组对账；
  // 失败**优先于**「有缓存」，否则重取失败会把改动前的日终余额当当前值（#727 L2 S3，
  // 判序同主列表的 `isError ? QueryErrorState : …`）。
  const dayNotice = dayQueryNotice(dayIsError, !!dayData);
  const renderDayQueryState = (): ReactNode | null => {
    if (dayNotice === "error") {
      return (
        <div
          className="rounded-md border border-destructive/30 bg-destructive-soft p-3"
          data-testid="day-query-error"
        >
          <p className="text-sm text-destructive-foreground">
            同日流水加载失败：{getErrorMessage(dayErr, "请稍后重试")}
          </p>
          <Button type="button" variant="link" size="sm" onClick={() => refetchDay()}>
            重试
          </Button>
        </div>
      );
    }
    if (dayNotice === "loading") {
      return (
        <div
          className="flex items-center justify-center gap-2 rounded-md border bg-muted/30 p-4 text-sm text-muted-foreground"
          aria-busy="true"
          data-testid="day-query-loading"
        >
          <Loader2 className="h-4 w-4 animate-spin" />
          同日流水加载中…
        </div>
      );
    }
    return null;
  };

  // 同日取数上界 = 后端 MAX_PAGE_SIZE（100）。单平台单日超出时明细与合计会被静默截断，
  // 而「当日可用现金」仍取后端权威值 → 期初 + 明细 ≠ 日终，必须显式说出来（#727 L2 N3）。
  const dayHiddenCount =
    dayData && dayData.total > dayGroupRows.length ? dayData.total - dayGroupRows.length : 0;

  // ---- 筛选栏控件（visual-spec §9：时间 → 状态 → 实体 → 类型）----
  // 桌面写 applied（即时生效 + 显示重置），移动写 draft（重置在 Sheet 页脚）。
  const renderFilterControls = (
    values: CashFlowFilters,
    update: (patch: Partial<CashFlowFilters>) => void,
    mobile: boolean,
    onReset?: () => void,
  ) => {
    const rangeWidth = mobile ? "h-10 w-full" : "h-9 w-[240px]";
    const selectWidth = mobile ? "h-10 w-full" : "h-9 w-[160px]";
    return (
      <>
        <DateRangePicker
          value={values.range}
          onChange={(r) => update({ range: r })}
          placeholder="现金日期"
          numberOfMonths={mobile ? 1 : 2}
          className={rangeWidth}
        />
        <Select
          value={values.statusFilter ?? "all"}
          onValueChange={(v) =>
            update({ statusFilter: v === "all" ? undefined : (v as CashFlowStatusFilter) })
          }
        >
          <SelectTrigger className={selectWidth}>
            <SelectValue placeholder="全部状态" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部状态</SelectItem>
            {CASH_FLOW_STATUS_OPTIONS.map((o) => (
              <SelectItem key={o.value} value={o.value}>
                {o.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <SearchablePlatformSelect
          platforms={platforms}
          value={values.platformFilter ?? null}
          onChange={(v) => update({ platformFilter: v ?? undefined })}
          specialOptionLabel="全部平台"
          className={selectWidth}
        />
        <Select
          value={values.flowTypeFilter ?? "all"}
          onValueChange={(v) =>
            update({ flowTypeFilter: v === "all" ? undefined : (v as CashFlowType) })
          }
        >
          <SelectTrigger className={selectWidth}>
            <SelectValue placeholder="全部流水类型" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部流水类型</SelectItem>
            {CASH_FLOW_TYPE_OPTIONS.map((o) => (
              <SelectItem key={o.value} value={o.value}>
                {o.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {!mobile && hasNonDefaultFilter && (
          <Button variant="ghost" size="sm" className="h-9" onClick={onReset}>
            重置
          </Button>
        )}
      </>
    );
  };

  const entryButtons = (
    <>
      <Button
        data-testid="btn-transfer"
        onClick={() => setTransferOpen(true)}
      >
        <ArrowLeftRight className="mr-2 h-4 w-4" />
        现金转移
      </Button>
      <Button
        variant="outline"
        data-testid="btn-transfer-list"
        onClick={() => {
          setTransferGroup(undefined);
          setTransferListOpen(true);
        }}
      >
        转移记录
      </Button>
      {isAdmin && (
        <Button
          variant="outline"
          data-testid="btn-market-value"
          onClick={() => {
            setMarketValuePlatform(undefined);
            setMarketValueDate(undefined);
            setMarketValueOpen(true);
          }}
        >
          更新可用现金
        </Button>
      )}
    </>
  );

  // 移动端操作区（#984）：概览卡与明细卡之间，仅 admin 可见（转移/可用现金接口均 admin-only）；
  // 全局「转移记录」入口在移动端移除，具体转移组仍经流水详情「关联业务」进入。
  const mobileEntryButtons = (
    <>
      <Button
        size="sm"
        data-testid="btn-transfer"
        // #984 L2：补齐透明边框，使主按钮与 outline 按钮的 border-box 等宽
        className="h-11 flex-1 border border-transparent"
        onClick={() => setTransferOpen(true)}
      >
        <ArrowLeftRight className="mr-2 h-4 w-4" />
        转移
      </Button>
      <Button
        variant="outline"
        size="sm"
        data-testid="btn-market-value"
        className="h-11 flex-1"
        onClick={() => {
          setMarketValuePlatform(undefined);
          setMarketValueDate(undefined);
          setMarketValueOpen(true);
        }}
      >
        <Pencil className="mr-2 h-4 w-4" />
        更新
      </Button>
    </>
  );

  if (portfolioLoading) return <LoadingState />;
  if (portfolioError) return <QueryErrorState error={portfolioErr} onRetry={refetchPortfolio} />;
  if (!portfolio) return <LoadingState />;
  if (isLoading) return <LoadingState />;

  return (
    <div className="space-y-6">
      {/* 页头 */}
      <PageHeader
        variant={variant}
        crumbs={[
          { href: `${basePath}/portfolio`, label: "组合", ariaLabel: "返回组合列表" },
          { href: `${basePath}/portfolio/${code}`, label: portfolio.name, ariaLabel: "返回组合详情" },
        ]}
        title="现金流水"
        meta={`组合代码: ${code} ｜ 现金按平台分账，本页聚合全部现金来源`}
      />

      {/* 概览四卡 */}
      <Card>
        <CardContent className="pt-6 @container">
          <div className="mb-3 flex justify-end">
            <Button variant="outline" size="sm" data-testid="open-breakdown" onClick={() => setBreakdownOpen(true)}>
              按平台构成
            </Button>
          </div>
          {/* 桌面列数按**容器宽**而非视口宽取（#772）：主数值是 nowrap 墨迹，栅格轨道
              用 minmax(0,1fr) 可被压到墨迹之下——轨道叠印、末卡墨迹越出卡片。四列不叠印
              需轨道 ≥ 15 字符墨迹（实测 216.05px）− gap 16 = 200px，即容器 ≥ 4×200 + 3×16
              = 848px；窄于此就降两列。判据是容器宽而非 lg: 视口断点：#944 前含侧栏时
              1024 视口仅余 654px 容器（历史形态）；当前 TopNav 不占横向宽度，1024 主区
              内容容器约 910px，达到四列阈值。 */}
          <div className={cn("grid gap-4", isMobile ? (wideValue ? "grid-cols-1" : "grid-cols-2") : (wideValueDesktop ? "grid-cols-2" : "grid-cols-2 @min-[848px]:grid-cols-4"))}>
            {statCards.map((s) => (
              <div key={s.key} className="flex flex-col gap-1" data-testid={`stat-${s.key}`}>
                <span className="text-xs text-muted-foreground">{s.label}</span>
                {/* 移动端两列栅格下 text-2xl 的带符号大额会溢出压到邻卡、吞掉负号，故降一档；
                    text-lg 是 §5 登记的移动金额数值档（同 PortfolioStatsCards 移动分支，#935 起
                    属数值专属角色、不再等同分区标题档），不属 §6 禁止的「端侧独有字号」。
                    text-lg 下 8 位带符号仍与邻卡相接，该量级改由 wideValue 降单列兜住（#730），
                    不再继续压字号（再降 text-sm 会让主数值与正文同档、失去层级） */}
                {/* 统计卡主数值与标签/注记同侧左对齐（visual-spec §5）：helper 供数字形态，
                    text-left 经 twMerge 覆盖其表格专用右对齐；number-cell utility 自带右置不可直接用 */}
                <span className={cn(getNumberCellClass(), "text-left whitespace-nowrap font-semibold", isMobile ? "text-lg" : "text-2xl")}>
                  {s.value}
                </span>
                <span className={cn("text-xs", s.warn ? "text-warning-foreground" : "text-muted-foreground")}>
                  {s.note}
                </span>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>

      {/* 移动端操作区（#984）：概览卡与明细卡之间；admin-only，viewer 无可用的写入口 */}
      {isMobile && isAdmin && (
        <div data-testid="cash-flow-actions" className="flex gap-2">
          {mobileEntryButtons}
        </div>
      )}

      {/* 明细卡 */}
      <Card>
        <CardHeader className={cn(isMobile ? "flex-row items-center justify-between space-y-0" : "flex-row items-start justify-between space-y-0")}>
          <div>
            <CardTitle>{isMobile ? "明细" : "现金流水明细"}</CardTitle>
            {!isMobile && (
              <CardDescription>
                调仓配对现金腿 · 申赎确认 · 现金分红 · 平台间转移 · 手动更新可用现金
              </CardDescription>
            )}
          </div>
          {isMobile ? (
            <MobileFilterSheet
              trigger={
                <Button variant="outline" size="sm" className="h-10">
                  <Filter className="mr-2 h-4 w-4" />
                  筛选
                  {activeFilterCount > 0 && (
                    <Badge variant="outline" className="ml-2 px-1.5 py-0">
                      {activeFilterCount}
                    </Badge>
                  )}
                </Button>
              }
              open={filterOpen}
              onOpenChange={(open) => {
                if (open) openDraft();
                else discardDraft();
              }}
              canApply={filtersValid}
              error={filterError}
              onReset={resetDraft}
              onApply={() => {
                if (apply()) setPage(1);
              }}
            >
              <div className="grid grid-cols-1 gap-2">
                {renderFilterControls(draftFilters, setDraft, true)}
              </div>
            </MobileFilterSheet>
          ) : (
            <div className="flex gap-2">{entryButtons}</div>
          )}
        </CardHeader>
        <CardContent data-testid="cash-flow-list-card-content" className={isMobile ? "p-3" : undefined}>
          {/* 筛选栏（§9）：桌面平铺即时生效；移动端在页头筛选 Sheet 中编辑草稿 */}
          {!isMobile && (
            <div className="mb-3 flex flex-wrap items-center gap-2">
              {renderFilterControls(filters, updateAppliedFilters, false, resetFilters)}
            </div>
          )}

          {/* §14：筛选/翻页局部刷新保留旧数据，右上角 spinner + aria-busy
              （#683 D-1 同形态；首屏在途走上方 LoadingState 提前返回，不在此列） */}
          <div className="relative" aria-busy={isFetching}>
            {isFetching && (
              <Loader2 className="absolute right-2 top-2 z-10 h-4 w-4 animate-spin text-muted-foreground" />
            )}
            {isMobile ? (
              <div className="space-y-3" data-testid="cash-flow-cards">
                {rows.map((row) => {
                  const others = sameDayOthersCount(row, rows);
                  const note = amountNote(row);
                  return (
                    <div key={rowKey(row)} className="rounded-lg border p-3" data-testid="cash-flow-row">
                      <div className="flex items-center justify-between">
                        {typeChip(row)}
                        <span className="text-xs text-muted-foreground">{row.cash_date}</span>
                      </div>
                      <div className="mt-2">
                        <div className="text-sm font-medium">{row.source_main}</div>
                        <div className="text-xs text-muted-foreground">
                          {normalizeMoneyText(row.source_sub)} · {pname(row.platform_code)}
                        </div>
                      </div>
                      <div className="mt-2 flex items-center justify-between">
                        <Badge variant={cashFlowStatusBadgeVariant(row)}>{row.status.label}</Badge>
                        <span className="number-cell font-medium">{cashFlowAmountText(row)}</span>
                      </div>
                      <div className="mt-1 text-xs text-muted-foreground">
                        当日可用现金 · {pname(row.platform_code)}{" "}
                        {formatBalanceCurrency(row.platform_end_of_day_balance)}
                        {note ? ` ｜ ${note}` : ""}
                        {row.status.note ? ` ｜ ${row.status.note}` : ""}
                      </div>
                      <div className="mt-2 flex items-center gap-2">
                        {others > 0 && (
                          <Button
                            variant="link"
                            size="sm"
                            className="mr-auto h-auto p-0"
                            data-testid="same-day-link"
                            onClick={() => openSameDay(row)}
                          >
                            当日该平台另有 {others} 笔
                          </Button>
                        )}
                        {renderAction(row)}
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : (
              <Table data-testid="cash-flow-table">
                <TableHeader>
                  <TableRow>
                    <TableHead className="whitespace-nowrap">日期 · 平台</TableHead>
                    <TableHead>流水类型</TableHead>
                    <TableHead>来源 / 去向</TableHead>
                    <TableHead className="number-cell">金额</TableHead>
                    <TableHead className="number-cell">当日可用现金</TableHead>
                    <TableHead>状态</TableHead>
                    <TableHead className="text-right">操作</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((row, i) => {
                    const others = sameDayOthersCount(row, rows);
                    const note = amountNote(row);
                    const merged = spans[i] === -1;
                    return (
                      <TableRow key={rowKey(row)} data-testid="cash-flow-row">
                        {!merged && (
                          <TableCell
                            rowSpan={spans[i]}
                            className={spans[i] > 1 ? "align-middle" : "align-top"}
                            data-testid="group-cell"
                          >
                            <div className="whitespace-nowrap text-sm">{row.cash_date}</div>
                            <div className="whitespace-nowrap text-xs text-muted-foreground">
                              {pname(row.platform_code)}
                            </div>
                            {others > 0 && (
                              <Button
                                variant="link"
                                size="sm"
                                className="mt-0.5 h-auto p-0 text-xs"
                                data-testid="same-day-link"
                                onClick={() => openSameDay(row)}
                              >
                                当日另有 {others} 笔
                              </Button>
                            )}
                          </TableCell>
                        )}
                        <TableCell className="align-top">
                          {typeChip(row)}
                          <div className="mt-0.5 whitespace-nowrap text-xs text-muted-foreground">
                            {row.cash_date_label}
                          </div>
                        </TableCell>
                        <TableCell className="align-top">
                          <div className="text-sm font-medium">{row.source_main}</div>
                          <div className="text-xs text-muted-foreground">
                            {normalizeMoneyText(row.source_sub)}
                          </div>
                        </TableCell>
                        <TableCell className="number-cell align-top">
                          {cashFlowAmountText(row)}
                          {note && <div className="text-xs font-normal text-muted-foreground">{note}</div>}
                        </TableCell>
                        {!merged && (
                          <TableCell
                            className={cn("number-cell", spans[i] > 1 ? "align-middle" : "align-top")}
                            rowSpan={spans[i]}
                            data-testid="balance-cell"
                          >
                            {formatBalanceCurrency(row.platform_end_of_day_balance)}
                          </TableCell>
                        )}
                        <TableCell className="align-top">
                          <Badge variant={cashFlowStatusBadgeVariant(row)}>{row.status.label}</Badge>
                          {row.status.note && (
                            <div className="mt-0.5 whitespace-nowrap text-xs text-muted-foreground">
                              {row.status.note}
                            </div>
                          )}
                        </TableCell>
                        <TableCell className="text-right align-top">{renderAction(row)}</TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            )}
          </div>

          {/* #683C 判序：失败 → 有筛选空 → 无筛选空，失败不并入 EmptyState */}
          {isError ? (
            <QueryErrorState error={error} onRetry={refetch} />
          ) : (
            rows.length === 0 &&
            (hasNonDefaultFilter ? (
              <EmptyState
                message="无符合筛选条件的记录"
                action={
                  <Button variant="ghost" size="sm" onClick={resetFilters}>
                    重置筛选
                  </Button>
                }
              />
            ) : (
              <EmptyState message="暂无现金流水" />
            ))
          )}
          <PaginationBar
            page={page}
            pageSize={pageSize}
            total={total}
            variant={variant}
            onPageChange={setPage}
            onPageSizeChange={(size) => {
              setPageSize(size);
              setPage(1);
            }}
          />
        </CardContent>
      </Card>

      {/* 页头三入口弹窗（复用既有组件） */}
      <CashTransferDialog portfolioCode={code} open={transferOpen} onOpenChange={setTransferOpen} />
      <CashTransferListDialog
        portfolioCode={code}
        open={transferListOpen}
        transferGroup={transferGroup}
        onOpenChange={(open) => {
          setTransferListOpen(open);
          if (!open) setTransferGroup(undefined);
        }}
      />
      <CashMarketValueUpdateDialog
        portfolioCode={code}
        open={marketValueOpen}
        onOpenChange={setMarketValueOpen}
        defaultPlatformCode={marketValuePlatform}
        defaultValueDate={marketValueDate}
        onViewDetail={(platformCode, valueDate) => {
          setMarketValueOpen(false);
          setOverrideDetail({ platformCode, valueDate });
        }}
      />
      <CashOverrideDetailDialog
        portfolioCode={code}
        open={!!overrideDetail}
        onOpenChange={(o) => !o && setOverrideDetail(null)}
        platformCode={overrideDetail?.platformCode ?? null}
        platformName={overrideDetail ? pname(overrideDetail.platformCode) : undefined}
        valueDate={overrideDetail?.valueDate ?? null}
      />

      {/* 流水详情弹窗 */}
      <Dialog open={!!detailRow} onOpenChange={(o) => !o && setDetailRow(null)}>
        <DialogContent className="sm:max-w-[560px]" data-testid="detail-dialog">
          {detailRow && (
            <>
              <DialogHeader>
                <DialogTitle>流水详情</DialogTitle>
                <DialogDescription>
                  {detailRow.flow_type_label} · {detailRow.cash_date} · {pname(detailRow.platform_code)}
                </DialogDescription>
              </DialogHeader>
              <div className="divide-y text-sm">
                <DetailRow k="现金日期">
                  <span>
                    {detailRow.cash_date}（{detailRow.cash_date_label}）
                  </span>
                  {detailRow.cash_date_sub && (
                    <div className="text-xs text-muted-foreground">{detailRow.cash_date_sub}</div>
                  )}
                </DetailRow>
                <DetailRow k="来源 / 去向">
                  <div className="font-medium">{detailRow.source_main}</div>
                  <div className="text-xs text-muted-foreground">
                    {normalizeMoneyText(detailRow.source_sub)}
                  </div>
                </DetailRow>
                <DetailRow k="金额">
                  <span className="number-cell">{cashFlowAmountText(detailRow)}</span>
                  {amountNote(detailRow) && (
                    <div className="text-xs text-muted-foreground">{amountNote(detailRow)}</div>
                  )}
                </DetailRow>
                <DetailRow k="状态">
                  <Badge variant={cashFlowStatusBadgeVariant(detailRow)}>{detailRow.status.label}</Badge>
                  {detailRow.status.note && (
                    <div className="text-xs text-muted-foreground">{detailRow.status.note}</div>
                  )}
                </DetailRow>
                {detailRow.pair_ref && (
                  <DetailRow k="关联业务">
                    {/* #789 按 pair_ref.kind 三分流可点：fund_leg → 只读交易详情弹窗（嵌套）；
                        transfer_leg → 定位转移记录组（关本弹窗、开转移记录弹窗）；
                        subscription → 跳申赎页（id 不参与 GET /trades/{id}，仅导航）。
                        未知 kind 保持纯文本，不静默伪装可点 */}
                    {(() => {
                      const pairRef: CashFlowPairRef = detailRow.pair_ref!;
                      const linkCls =
                        "font-medium text-primary underline-offset-2 hover:underline";
                      if (pairRef.kind === "fund_leg") {
                        return (
                          <button
                            type="button"
                            className={linkCls}
                            data-testid="pair-ref-fund-leg"
                            onClick={() => setPairTradeId(pairRef.id)}
                          >
                            {pairRef.label}
                          </button>
                        );
                      }
                      if (pairRef.kind === "transfer_leg") {
                        return (
                          <button
                            type="button"
                            className={linkCls}
                            data-testid="pair-ref-transfer-leg"
                            onClick={() => {
                              setTransferGroup(detailRow.origin_ref.transfer_group ?? undefined);
                              setDetailRow(null);
                              setTransferListOpen(true);
                            }}
                          >
                            {pairRef.label}
                          </button>
                        );
                      }
                      if (pairRef.kind === "subscription") {
                        return (
                          <Link
                            href={`${basePath}/portfolio/${code}/subscriptions`}
                            className={linkCls}
                            data-testid="pair-ref-subscription"
                          >
                            {pairRef.label}
                          </Link>
                        );
                      }
                      return <div>{pairRef.label}</div>;
                    })()}
                    <div className="text-xs text-muted-foreground">
                      {detailRow.pair_ref.platform_name ?? pname(detailRow.pair_ref.platform_code)}
                      {detailRow.pair_ref.ref_date ? ` · ${detailRow.pair_ref.ref_date}` : ""}
                      {detailRow.pair_ref.amount != null
                        ? ` · ${formatSignedCurrency(detailRow.pair_ref.amount)}`
                        : ""}
                      {detailRow.pair_ref.settled != null
                        ? ` · ${detailRow.pair_ref.settled ? "已生效" : "在途"}`
                        : ""}
                    </div>
                  </DetailRow>
                )}
                <DetailRow k="数据来源">
                  <span className="font-mono text-xs">
                    {detailRow.origin_ref.kind} #{detailRow.origin_ref.id}
                    {detailRow.origin_ref.transfer_group ? ` · ${detailRow.origin_ref.transfer_group}` : ""}
                  </span>
                </DetailRow>
              </div>
              {renderDayQueryState() ?? renderRecon(detailRow, dayGroupRows, dayHiddenCount)}
              {(() => {
                const proj = projectedBalance(detailRow);
                if (proj === null) return null;
                return (
                  <div className="rounded-md border border-warning bg-warning-soft p-3 text-sm" data-testid="projection-block">
                    <div className="mb-2 font-medium text-warning-foreground">
                      预计到账后余额 · {pname(detailRow.platform_code)} · {detailRow.cash_date}（预计值）
                    </div>
                    <div className="flex items-center justify-between py-0.5">
                      <span className="text-muted-foreground">当前余额（不含本笔）</span>
                      <span className="number-cell">{formatBalanceCurrency(detailRow.platform_end_of_day_balance)}</span>
                    </div>
                    <div className="flex items-center justify-between py-0.5">
                      <span className="text-muted-foreground">本笔到账</span>
                      <span className="number-cell">{formatBareSigned(detailRow.amount)}</span>
                    </div>
                    <div className="mt-1 flex items-center justify-between border-t border-warning/30 pt-1 font-medium">
                      <span>合计</span>
                      <span className="number-cell">{formatBalanceCurrency(proj)}</span>
                    </div>
                    <p className="mt-2 text-xs text-muted-foreground">
                      由「当前余额 + 本笔金额」推得，<b>不是</b>后端 calculate_available_cash 的结果；实际到账日与金额以平台为准。
                    </p>
                  </div>
                );
              })()}
              {detailRow.flow_type === "transfer" && isAdmin && (
                <div className="flex items-center justify-between rounded-md border border-destructive/30 p-3">
                  <div className="text-sm">
                    <div className="font-medium">撤销这笔转移</div>
                    <div className="text-xs text-muted-foreground">
                      两腿标记为「已取消」并保留记录，两平台可用现金回退到转移前
                    </div>
                  </div>
                  <Button
                    variant="outline"
                    size="sm"
                    className="text-destructive"
                    onClick={() => setCancelTransferRow(detailRow)}
                  >
                    撤销转移
                  </Button>
                </div>
              )}
              <DialogFooter>
                <Button variant="outline" onClick={() => setDetailRow(null)}>
                  关闭
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>

      {/* 撤销转移二次确认（#788）：转移类流水详情弹窗的危险操作入口 */}
      <CancelTransferDialog
        portfolioCode={code}
        target={
          cancelTransferRow?.origin_ref.transfer_group
            ? (() => {
                const isOutflow = Number(cancelTransferRow.amount) < 0;
                const other = cancelTransferRow.pair_ref?.platform_code ?? "";
                return {
                  transfer_group: cancelTransferRow.origin_ref.transfer_group,
                  from_platform: isOutflow ? cancelTransferRow.platform_code : other,
                  to_platform: isOutflow ? other : cancelTransferRow.platform_code,
                  amount: Math.abs(Number(cancelTransferRow.amount)),
                  transfer_date: cancelTransferRow.cash_date,
                };
              })()
            : null
        }
        open={!!cancelTransferRow}
        onOpenChange={(o) => {
          if (!o) setCancelTransferRow(null);
        }}
      />

      {/* #789 关联业务 fund_leg → 只读交易详情弹窗（与调仓交易页行内入口共用组件；
          Portal 渲染在本页弹窗之上，流水详情保持打开、关闭后回到原状） */}
      <TradeDetailDialog
        portfolioCode={code}
        tradeId={pairTradeId}
        open={pairTradeId !== null}
        onOpenChange={(o) => !o && setPairTradeId(null)}
      />

      {/* 当日该平台全部现金流水弹窗 */}
      <Dialog open={!!sameDayRow} onOpenChange={(o) => !o && setSameDayRow(null)}>
        <DialogContent className="sm:max-w-[640px]" data-testid="sameday-dialog">
          {sameDayRow && (
            <>
              <DialogHeader>
                <DialogTitle>
                  {pname(sameDayRow.platform_code)} · {sameDayRow.cash_date} 现金流水
                </DialogTitle>
                <DialogDescription>
                  {dayNotice === null
                    ? `当日该平台共 ${dayData?.total ?? 0} 笔（含被当前筛选隐藏的行）。关闭后回到当前筛选视图，筛选条件不变。`
                    : dayNotice === "loading"
                      ? "同日流水加载中，笔数以全组数据落地为准。"
                      : "同日流水取数失败，笔数与对账以下方重试结果为准。"}
                </DialogDescription>
              </DialogHeader>
              {renderDayQueryState() ?? (
                <>
                  {isMobile ? (
                    <div className="space-y-2">
                      {dayRows.map((r) => (
                        <div key={rowKey(r)} className="rounded-lg border p-3">
                          <div className="flex items-center justify-between">
                            {typeChip(r)}
                            {rowKey(r) === rowKey(sameDayRow) && (
                              <span className="text-xs text-muted-foreground">当前筛选命中</span>
                            )}
                          </div>
                          <div className="mt-1 text-xs text-muted-foreground">{r.source_main}</div>
                          <div className="mt-1 flex items-center justify-between">
                            <Badge variant={cashFlowStatusBadgeVariant(r)}>{r.status.label}</Badge>
                            <span className="number-cell text-sm">{cashFlowAmountText(r)}</span>
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <Table>
                      {/* 弹窗灰底非白卡，覆写 thead 默认 lg:bg-card（#920 同批） */}
                      <TableHeader className="lg:bg-background">
                        <TableRow>
                          <TableHead>流水类型</TableHead>
                          <TableHead>来源 / 去向</TableHead>
                          <TableHead className="number-cell">金额</TableHead>
                          <TableHead>状态</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {dayRows.map((r) => (
                          <TableRow key={rowKey(r)}>
                            <TableCell>
                              {typeChip(r)}
                              {rowKey(r) === rowKey(sameDayRow) && (
                                <div className="mt-0.5 text-xs text-muted-foreground">当前筛选命中</div>
                              )}
                            </TableCell>
                            <TableCell>
                              <div className="text-sm font-medium">{r.source_main}</div>
                              <div className="text-xs text-muted-foreground">{normalizeMoneyText(r.source_sub)}</div>
                            </TableCell>
                            <TableCell className="number-cell">
                              {cashFlowAmountText(r)}
                              {!r.settled && (
                                <div className="text-xs font-normal text-muted-foreground">
                                  {amountNote(r) ?? "未到账"}
                                </div>
                              )}
                            </TableCell>
                            <TableCell>
                              <Badge variant={cashFlowStatusBadgeVariant(r)}>{r.status.label}</Badge>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                  {renderRecon(sameDayRow, dayGroupRows, dayHiddenCount)}
                  <p className="text-xs text-muted-foreground">
                    这就是列表里那一格合并余额的来历；未到账的腿不在其中。
                  </p>
                </>
              )}
              <DialogFooter>
                <Button variant="outline" onClick={() => setSameDayRow(null)}>
                  关闭
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>

      {/* 按平台构成弹窗 */}
      <Dialog open={breakdownOpen} onOpenChange={setBreakdownOpen}>
        <DialogContent className="sm:max-w-[760px]" data-testid="breakdown-dialog">
          <DialogHeader>
            <DialogTitle>按平台现金构成</DialogTitle>
            <DialogDescription className="space-y-1">
              <span className="block" data-testid="breakdown-range">
                {cashFlowRangeCaption(listParams.from_date, listParams.to_date)}
              </span>
              <span className="block">
                每行 = 页头四卡在「筛选该平台」下会显示的值；合计行 = 组合口径（无平台筛选时与四卡一致）。「看明细」应用该平台筛选并关闭弹窗；「更新」以该平台预选启动「更新可用现金」。
              </span>
              <span className="block">
                随状态/类型筛选；区间流入/流出为区间内已生效（不含重估），可用现金、在途资金为当前时点值。
              </span>
            </DialogDescription>
          </DialogHeader>
          {breakdownIsError && (
            <Alert variant="destructive" data-testid="breakdown-error">
              <AlertTitle>平台构成加载失败</AlertTitle>
              <AlertDescription className="flex items-center justify-between gap-3">
                <span>{getErrorMessage(breakdownError, "请稍后重试")}</span>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={breakdownFetching}
                  onClick={() => void refetchBreakdown()}
                >
                  {breakdownFetching && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  {breakdownFetching ? "重试中…" : "重试"}
                </Button>
              </AlertDescription>
            </Alert>
          )}
          {breakdown && (
            <>
              {isMobile ? (
                <div className="space-y-2">
                  {breakdown.rows.map((r) => (
                    <BreakdownCard
                      key={r.platform_code}
                      name={pname(r.platform_code)}
                      available={r.available}
                      inTransit={r.in_transit}
                      inflow={r.inflow}
                      outflow={r.outflow}
                      hit={platformFilter === r.platform_code}
                      onDrill={() => {
                        updateAppliedFilters({ platformFilter: r.platform_code });
                        setBreakdownOpen(false);
                      }}
                      onUpdate={
                        isAdmin
                          ? () => {
                              setMarketValuePlatform(r.platform_code);
                              setMarketValueDate(undefined);
                              setBreakdownOpen(false);
                              setMarketValueOpen(true);
                            }
                          : undefined
                      }
                    />
                  ))}
                  <BreakdownCard
                    name="合计 · 组合口径"
                    available={breakdown.total.available}
                    inTransit={breakdown.total.in_transit}
                    inflow={breakdown.total.inflow}
                    outflow={breakdown.total.outflow}
                  />
                </div>
              ) : (
                <Table data-testid="breakdown-table">
                  {/* 弹窗灰底非白卡，覆写 thead 默认 lg:bg-card（#920 同批） */}
                  <TableHeader className="lg:bg-background">
                    <TableRow>
                      <TableHead>平台</TableHead>
                      <TableHead className="number-cell">可用现金</TableHead>
                      <TableHead className="number-cell">在途资金</TableHead>
                      <TableHead className="number-cell">{CASH_FLOW_INFLOW_LABEL}</TableHead>
                      <TableHead className="number-cell">{CASH_FLOW_OUTFLOW_LABEL}</TableHead>
                      <TableHead className="text-right">操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {breakdown.rows.map((r) => (
                      <TableRow key={r.platform_code} data-testid="breakdown-row">
                        <TableCell>
                          <div className="whitespace-nowrap text-sm">{pname(r.platform_code)}</div>
                          {platformFilter === r.platform_code && (
                            <div className="text-xs text-muted-foreground">当前筛选</div>
                          )}
                        </TableCell>
                        <TableCell className="number-cell">{formatBalanceCurrency(r.available)}</TableCell>
                        <TableCell className="number-cell">{formatBalanceCurrency(r.in_transit)}</TableCell>
                        <TableCell className="number-cell">{formatSignedCurrency(r.inflow)}</TableCell>
                        <TableCell className="number-cell">{formatSignedCurrency(r.outflow)}</TableCell>
                        <TableCell className="text-right">
                          <Button
                            variant="link"
                            size="sm"
                            data-testid="breakdown-drill"
                            onClick={() => {
                              updateAppliedFilters({ platformFilter: r.platform_code });
                              setBreakdownOpen(false);
                            }}
                          >
                            看明细
                          </Button>
                          {isAdmin && (
                            <Button
                              variant="link"
                              size="sm"
                              data-testid="breakdown-update"
                              onClick={() => {
                                setMarketValuePlatform(r.platform_code);
                                setMarketValueDate(undefined);
                                setBreakdownOpen(false);
                                setMarketValueOpen(true);
                              }}
                            >
                              更新
                            </Button>
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                    <TableRow className="font-medium">
                      <TableCell className="whitespace-nowrap">合计 · 组合口径</TableCell>
                      <TableCell className="number-cell">{formatBalanceCurrency(breakdown.total.available)}</TableCell>
                      <TableCell className="number-cell">{formatBalanceCurrency(breakdown.total.in_transit)}</TableCell>
                      <TableCell className="number-cell">{formatSignedCurrency(breakdown.total.inflow)}</TableCell>
                      <TableCell className="number-cell">{formatSignedCurrency(breakdown.total.outflow)}</TableCell>
                      <TableCell />
                    </TableRow>
                  </TableBody>
                </Table>
              )}
              {(toAmount(breakdown.recon.inflow) !== 0 || toAmount(breakdown.recon.outflow) !== 0) && (
                <p className="text-xs text-muted-foreground">
                  流入/流出各行<b>含</b>平台间转移（对该平台是真进出，与筛该平台时四卡一致）；合计行为<b>组合口径</b>、平台间转移属内部搬运不计，故这两列行和 ≠ 合计：差 = 区间内已生效转移（转出{" "}
                  {/* 转出/转入按绝对值展示——「转出 -5,000.00」的负号与词义冗余（#727 N3） */}
                  {formatNumber(Math.abs(toAmount(breakdown.recon.outflow)), 2)} / 转入 {formatNumber(Math.abs(toAmount(breakdown.recon.inflow)), 2)}
                  ，在途腿未生效不计）。可用现金 / 在途资金是时点值，行和 = 合计。
                </p>
              )}
            </>
          )}
          {!breakdown && (breakdownLoading || breakdownFetching) && (
            <div
              className="flex items-center justify-center gap-2 py-8 text-sm text-muted-foreground"
              role="status"
              aria-busy="true"
              data-testid="breakdown-loading"
            >
              <Loader2 className="h-4 w-4 animate-spin" />
              正在加载平台构成…
            </div>
          )}
          <DialogFooter>
            <Button variant="outline" onClick={() => setBreakdownOpen(false)}>
              关闭
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 撤销重估二次确认 */}
      <ConfirmDialog
        open={!!revokeRow}
        onOpenChange={(o) => !o && setRevokeRow(null)}
        title="撤销更新记录"
        description={
          revokeRow
            ? `将删除 ${pname(revokeRow.platform_code)} 在 ${revokeRow.cash_date} 的更新记录（留审计，不可恢复），该日可用现金回退到更新前值。`
            : undefined
        }
        confirmText="确认撤销"
        onConfirm={handleRevoke}
      />
    </div>
  );
}

/** 详情弹窗 kv 行（左标签右值，divide-y） */
function DetailRow({ k, children }: { k: string; children: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4 py-2">
      <span className="shrink-0 text-muted-foreground">{k}</span>
      <span className="text-right">{children}</span>
    </div>
  );
}

/** 构成弹窗移动端卡片（kv 形态；合计卡不传 onDrill/onUpdate 即无操作行） */
function BreakdownCard({
  name,
  available,
  inTransit,
  inflow,
  outflow,
  hit,
  onDrill,
  onUpdate,
}: {
  name: string;
  available: string;
  inTransit: string;
  inflow: string;
  outflow: string;
  hit?: boolean;
  onDrill?: () => void;
  onUpdate?: () => void;
}) {
  return (
    <div className="rounded-lg border p-3" data-testid="breakdown-row">
      <div className="flex items-center justify-between">
        <span className="whitespace-nowrap text-sm font-medium">{name}</span>
        {hit && <span className="text-xs text-muted-foreground">当前筛选</span>}
      </div>
      <div className="mt-2 divide-y text-sm">
        <KvLine k="可用现金" v={formatBalanceCurrency(available)} />
        <KvLine k="在途资金" v={formatBalanceCurrency(inTransit)} />
        <KvLine k={CASH_FLOW_INFLOW_LABEL} v={formatSignedCurrency(inflow)} />
        <KvLine k={CASH_FLOW_OUTFLOW_LABEL} v={formatSignedCurrency(outflow)} />
      </div>
      {(onDrill || onUpdate) && (
        <div className="mt-2 flex justify-end gap-2">
          {onDrill && (
            <Button variant="link" size="sm" data-testid="breakdown-drill" onClick={onDrill}>
              看明细
            </Button>
          )}
          {onUpdate && (
            <Button variant="link" size="sm" data-testid="breakdown-update" onClick={onUpdate}>
              更新
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

function KvLine({ k, v }: { k: string; v: string }) {
  return (
    <div className="flex items-center justify-between py-1">
      <span className="text-muted-foreground">{k}</span>
      <span className="number-cell">{v}</span>
    </div>
  );
}
