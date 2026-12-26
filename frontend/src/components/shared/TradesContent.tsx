"use client";

import PageHeader from "@/components/shared/PageHeader";

import { Fragment, useEffect, useMemo, useState } from "react";
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { DatePicker } from "@/components/ui/date-picker";
import { DateRangePicker } from "@/components/ui/date-range-picker";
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
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { formatCurrency, formatSharesUnit, formatNav, formatDate, formatProductName, formatProductCodeLabel, formatMarketName, toDateOnly, parseDateOnly, getStatusBadgeVariant, getTradeStatusLabel } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { tradeDirectionColors } from "@/lib/colors";
import { useChartTheme } from "@/hooks/useChartTheme";
import { Plus, CheckCircle, XCircle, Loader2, Pencil, Trash2, Undo, Filter, CalendarClock, Info } from "lucide-react";
import RowActionButton from "@/components/shared/RowActionButton";
import type { DateRange } from "react-day-picker";
import { isSameDay, subYears } from "date-fns";
import { ApiException, getErrorMessage } from "@/lib/api";
import type { TradeListParams } from "@/lib/api";
import type { Trade, TradeCreate, TradeUpdate } from "@/types/trade";
import { filterDateRangeError } from "@/lib/draftFilter";
import {
  canEditArrivalDate,
  cashLegArrived,
  cashLegOrigin,
  cashOrphanLabel,
  cashSubMeta,
  counterpartDateText,
  counterpartSubLabel,
  groupTradeRows,
  isCashLeg,
} from "@/lib/tradePairs";
import type { SubLeg, TradeRow } from "@/lib/tradePairs";
import { applyBuyAmountLinkage, netFromActual, sellDerivedAmounts } from "@/lib/tradeAmounts";
import {
  useTradeList,
  useCreateTrade,
  useUpdateTrade,
  useConfirmTrade,
  useCancelTrade,
  useUnconfirmTrade,
  useDeleteTrade,
} from "@/hooks/useTrade";
import { useRoleCheck } from "@/hooks/useAuth";
import { useDraftFilters } from "@/hooks/useDraftFilters";
import { usePlatformList } from "@/hooks/usePlatform";
import { useAvailableCash, usePortfolio } from "@/hooks/usePortfolio";
import { useUIStore } from "@/stores/uiStore";
import LoadingState from "@/components/shared/LoadingState";
import EmptyState from "@/components/shared/EmptyState";
import QueryErrorState from "@/components/shared/QueryErrorState";
import PaginationBar from "@/components/shared/PaginationBar";
import NameCodeCell from "@/components/shared/NameCodeCell";
import ProductCell from "@/components/shared/ProductCell";
import DatePairCell from "@/components/shared/DatePairCell";
import { FlowCard, FlowCardHeader, FlowCardKVGrid, FlowCardActions, FlowCardSubBlock } from "@/components/shared/FlowCard";
import ProductFilterSelect from "@/components/shared/ProductFilterSelect";
import MobileFilterSheet from "@/components/shared/MobileFilterSheet";
import SearchableProductSelect from "@/components/shared/SearchableProductSelect";
import SearchablePlatformSelect from "@/components/shared/SearchablePlatformSelect";
import ProductFormDialog from "@/components/shared/ProductFormDialog";
import { ProductSelection } from "@/components/shared/ProductFilterDialog";
import { TradeConfirmDialog } from "@/components/shared/TradeConfirmDialog";
import TradeDetailDialog from "@/components/shared/dialogs/TradeDetailDialog";

interface TradesContentProps {
  /** 链接前缀：桌面 "/portfolio"，移动 "/m/portfolio" */
  basePath: string;
  variant?: "desktop" | "mobile";
  /**
   * #595 三级详情页操作行预填：来源页经 URL 传入（?product=<code>&market=<market>
   * [&platform=<code>][&trade_type=buy|sell]），进入即带筛选，不再手选
   */
  initialProduct?: ProductSelection;
  initialPlatform?: string;
  initialTradeType?: string;
  /**
   * #646：`action=create` = 录入意图——挂载即打开录入 Dialog，并把 product/market/
   * platform/trade_type 同时作为**表单初值**（不只是列表筛选）。不带该参数时语义
   * 不变：仅筛选列表，表单初值仍为空（「查看全部」路径行为零变化）。
   */
  initialAction?: string;
  initialPendingOnly?: boolean;
}

interface TradeFilters {
  statusFilter: string | undefined;
  tradeTypeFilter: string | undefined;
  productFilters: ProductSelection[] | undefined;
  platformFilter: string | undefined;
  tradeRange: DateRange | undefined;
  confirmRange: DateRange | undefined;
}

type ConfirmState =
  | { action: "confirm"; id: number }
  | { action: "cancel"; id: number }
  | { action: "unconfirm"; id: number }
  | { action: "delete"; id: number }
  | null;

/**
 * 调仓 CASH 腿判定（#493 §3.4.5）：现金孤儿行不得露出调仓 CASH 生命周期操作按钮——
 * 这类腿只能由基金腿驱动，直接 confirm/unconfirm/cancel/delete 一律 `CASH_TRADE_FORBIDDEN`。
 * 组号分类口径取自 `cashLegOrigin`（#527：曾与 `cashOrphanLabel` 各写一份）。
 */
function isRebalCashLeg(trade: Trade): boolean {
  return isCashLeg(trade) && cashLegOrigin(trade) === "rebalance";
}

const CONFIRM_TEXT: Record<ConfirmState extends infer S ? S extends { action: string } ? S["action"] : never : never, { title: string; desc: string }> = {
  confirm: { title: "确认交易", desc: "确定要确认该交易吗？" },
  cancel: { title: "取消交易", desc: "确定要取消该交易吗？" },
  unconfirm: { title: "取消确认", desc: "取消后可以修改或删除。是否继续？" },
  delete: { title: "删除交易", desc: "删除将同时删除配对的现金记录，且不可恢复。是否继续？" },
};

/** 默认交易日期区间 = 快捷项「近1年」（#126 决策⑤，区间语义与 DateRangePicker 快捷项一致） */
function defaultTradeRange(): DateRange {
  return { from: subYears(new Date(), 1), to: new Date() };
}

function createDefaultTradeFilters(): TradeFilters {
  return {
    statusFilter: undefined,
    tradeTypeFilter: undefined,
    productFilters: undefined,
    platformFilter: undefined,
    tradeRange: defaultTradeRange(),
    confirmRange: undefined,
  };
}

/** 与默认区间一致（isSameDay 双端比较）→ 视为「无筛选」默认态，用于重置按钮显隐与空态文案 */
function isDefaultTradeRange(range: DateRange | undefined): boolean {
  if (!range?.from || !range.to) return false;
  const d = defaultTradeRange();
  return !!d.from && !!d.to && isSameDay(range.from, d.from) && isSameDay(range.to, d.to);
}

/**
 * 调仓交易页内容（桌面/移动共用）。
 * 抽离自原 app/portfolio/[code]/trades/page.tsx，用 AlertDialog 替换原生 confirm/alert。
 * 双端渲染同一张表格：横向滚动来自 components/ui/table.tsx 的无条件 `overflow-auto`
 * 容器（不分端），variant 只改筛选栏折叠与控件宽度，不改表格形态。
 */
export default function TradesContent({
  basePath,
  variant = "desktop",
  initialProduct,
  initialPlatform,
  initialTradeType,
  initialAction,
  initialPendingOnly = false,
}: TradesContentProps) {
  const theme = useChartTheme();
  const params = useParams();
  const code = params.code as string;
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { isAdmin } = useRoleCheck();

  // #789 只读详情深链：URL 为事实源（`?trade=<id>`），行内按钮 = push 带参（保留其他
  // 筛选），弹窗关闭 = replace 清 trade 参（不新增历史条目）。trade **不进**上方
  // TradesContent 的 key 重挂载机制——初值一次性契约只管预填筛选，详情开关联动重挂载
  // 会丢用户已改的筛选/翻页。直达深链即使交易不在当前筛选内也成立：弹窗数据走
  // useTrade(id) 独立取数，不依赖列表行。后退 = URL 参数没了 → 弹窗随事实源关闭。
  const detailTradeId = Number(searchParams.get("trade")) || null;
  const openTradeDetail = (id: number) => {
    const qs = new URLSearchParams(searchParams.toString());
    qs.set("trade", String(id));
    router.push(`${pathname}?${qs.toString()}`);
  };
  const closeTradeDetail = () => {
    const qs = new URLSearchParams(searchParams.toString());
    qs.delete("trade");
    const s = qs.toString();
    router.replace(s ? `${pathname}?${s}` : pathname);
  };

  // #638 L2 S6 预填归一：products 参数是 (code, market) 精确匹配，缺 market 段宁可不筛
  //（空串段 = 要求 market == ""，静默空列表）；trade_type 只认 Select 实际提供的 buy/sell。
  const normalizedInitialProduct = initialProduct?.market ? initialProduct : undefined;
  const normalizedInitialTradeType =
    initialTradeType === "buy" || initialTradeType === "sell" ? initialTradeType : undefined;
  // #646：只认 create；其它值（含空串/拼错）一律视为无录入意图，不静默开弹窗
  const createIntent = initialAction === "create";

  // 筛选状态（#126 服务端筛选）：桌面即时应用，移动 sheet 内先编辑草稿。
  // #595：initial* 仅作 useDraftFilters 初值（一次性），用户进入后可自行清空/改选。
  const filterDefaults = useMemo(() => createDefaultTradeFilters(), []);
  const {
    applied: appliedFilters,
    draft: draftFilters,
    isOpen: isFilterOpen,
    error: filterError,
    isValid: isFilterValid,
    setApplied,
    setDraft,
    openDraft,
    discardDraft,
    resetDraft,
    resetApplied,
    apply,
  } = useDraftFilters<TradeFilters>(
    {
      ...filterDefaults,
      statusFilter: initialPendingOnly ? "pending" : undefined,
      tradeRange: initialPendingOnly ? undefined : filterDefaults.tradeRange,
      tradeTypeFilter: normalizedInitialTradeType,
      productFilters: normalizedInitialProduct ? [normalizedInitialProduct] : undefined,
      platformFilter: initialPlatform || undefined,
    },
    createDefaultTradeFilters,
    (draft) => filterDateRangeError(draft.tradeRange, draft.confirmRange)
  );
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const {
    statusFilter,
    tradeTypeFilter,
    productFilters,
    platformFilter,
    tradeRange,
    confirmRange,
  } = appliedFilters;

  // 空筛选字段为 undefined，axios 不传参；产品多选拼 `code|market` 逗号分隔（market 段可空，
  // 如 `CASH|`），与后端 products 参数契约一致（#155，与 product_code/market 互斥不同传）
  const listParams: TradeListParams = {
    portfolio_code: code,
    page,
    page_size: pageSize,
    status: statusFilter,
    trade_type: tradeTypeFilter,
    products: productFilters?.length
      ? productFilters.map((p) => `${p.code}|${p.market}`).join(",")
      : undefined,
    platform_code: platformFilter,
    trade_date_start: tradeRange?.from ? toDateOnly(tradeRange.from) : undefined,
    trade_date_end: tradeRange?.to ? toDateOnly(tradeRange.to) : undefined,
    confirm_date_start: confirmRange?.from ? toDateOnly(confirmRange.from) : undefined,
    confirm_date_end: confirmRange?.to ? toDateOnly(confirmRange.to) : undefined,
  };
  const {
    data,
    isLoading,
    isFetching,
    isError: tradesError,
    error: tradesErr,
    refetch: refetchTrades,
  } = useTradeList(listParams);
  const createTrade = useCreateTrade();
  const confirmTrade = useConfirmTrade();
  const cancelTrade = useCancelTrade();
  const unconfirmTrade = useUnconfirmTrade();
  const deleteTradeMutation = useDeleteTrade();
  const { data: platformsData } = usePlatformList({ page_size: 100 });
  const {
    data: portfolio,
    isLoading: portfolioLoading,
    isError: portfolioError,
    error: portfolioErr,
    refetch: refetchPortfolio,
  } = usePortfolio(code);

  const trades = data?.items || [];
  const total = data?.total ?? 0;
  // #752 按组分页：一页可能多带同组剩余腿，总页数不等于 ceil(total / pageSize)，
  // 页数一律取后端折算值；失败期 data 为空 ⇒ undefined，PaginationBar 自行回落并不渲染
  const totalPages = data?.total_pages;
  const platforms = platformsData?.items || [];

  // 结对视图行（#126 决策⑧）：保持后端组锚点排序序（#734），同组两腿跨日也恒相邻成对
  const tradeRows = groupTradeRows(trades);

  // 平台 name 映射（#124 模式）：平台列主次双行 + 现金子行「现金扣款/到账 · 平台名」复用
  const platformNameMap = useMemo(
    () => new Map((platformsData?.items ?? []).map((plat) => [plat.code, plat.name])),
    [platformsData?.items]
  );
  // 非默认筛选判定（默认集 = 仅 tradeRange 为最近 1 年）：驱动「重置」按钮显隐与空态文案
  const hasNonDefaultFilter =
    statusFilter !== undefined ||
    tradeTypeFilter !== undefined ||
    productFilters !== undefined ||
    platformFilter !== undefined ||
    confirmRange !== undefined ||
    tradeRange === undefined ||
    !isDefaultTradeRange(tradeRange);
  const activeFilterCount =
    (statusFilter ? 1 : 0) +
    (tradeTypeFilter ? 1 : 0) +
    (productFilters?.length ? 1 : 0) +
    (platformFilter ? 1 : 0) +
    (confirmRange ? 1 : 0) +
    (tradeRange === undefined || !isDefaultTradeRange(tradeRange) ? 1 : 0);

  const resetFilters = () => {
    resetApplied();
    setPage(1);
  };

  // #646：录入意图下挂载即开 Dialog（受控 open，不靠 DialogTrigger 点击）。
  // 一次性语义由 page 的 key 重挂载保证：query 变 → 重挂载 → 重新按 action 判定
  const [isDialogOpen, setIsDialogOpen] = useState(createIntent);
  // 提交交易表单内嵌「新增产品」弹窗（受控，创建成功后自动选中）
  const [productFormOpen, setProductFormOpen] = useState(false);
  // #646：方向按来源页预填（此前恒 "buy"，从产品详情页点「卖出」进来会被重置成买入）
  const [tradeType, setTradeType] = useState<"buy" | "sell">(
    createIntent && normalizedInitialTradeType ? normalizedInitialTradeType : "buy"
  );
  const [formData, setFormData] = useState({
    // #646：录入意图下按来源页预填产品/市场/平台；扣款平台（cash_platform_code）
    // 一律不预填，由用户自选。
    // 已知限制：自动开的 Dialog 里 SearchableProductSelect 名称缓存尚未建立（懒加载
    // enabled:hasOpened，#165），产品先回显「code·市场名」，打开下拉才补名称——不影响
    // 提交（落账走 code+market，名称仅在确认弹窗显示），勿为此预填加「先拉名称再放行」。
    product_code: createIntent ? normalizedInitialProduct?.code ?? "" : "",
    market: createIntent ? normalizedInitialProduct?.market ?? "" : "",
    platform_code: createIntent ? initialPlatform || "" : "",
    cash_platform_code: "",
    shares: "",
    amount: "",
    net_amount: "",
    price: "",
    fee: "",
    trade_date: toDateOnly(new Date()),
  });
  // 买入金额联动锚点（#193）：记录最后手改的字段，fee 变化时按锚点重算另一字段
  const [amountAnchor, setAmountAnchor] = useState<"actual" | "net">("actual");
  const [confirmState, setConfirmState] = useState<ConfirmState>(null);
  // 编辑提示（confirmed 行原 alert 改为内部状态展示）
  const [editHint, setEditHint] = useState(false);
  // pending 交易编辑（#174）：editingTrade 非空即打开编辑 Dialog
  const [editingTrade, setEditingTrade] = useState<Trade | null>(null);
  const [editFormData, setEditFormData] = useState({
    amount: "",
    net_amount: "",
    shares: "",
    price: "",
    fee: "",
    trade_date: toDateOnly(new Date()),
    notes: "",
  });
  const [editAmountAnchor, setEditAmountAnchor] = useState<"actual" | "net">("actual");
  // 已确认卖出的窄例外（#493 §3.4.5）：只开放「到账日期 + 备注」，
  // 其他财务字段仍走「先取消确认」提示（与后端 PUT 的字段白名单一一对应）
  const [arrivalTrade, setArrivalTrade] = useState<Trade | null>(null);
  const [arrivalFormData, setArrivalFormData] = useState({ cash_confirm_date: "", notes: "" });
  // 顶层无条件调用（hooks 规则）；id=0 时 mutate 不会被触发（Dialog 打开时必有 id）
  const editTradeId = editingTrade?.id ?? arrivalTrade?.id ?? 0;
  const updateTrade = useUpdateTrade(editTradeId);
  // 命中 DUPLICATE_TRADE 时暂存待重试的交易，由确认框引导 allow_duplicate 重试
  const [duplicateTrade, setDuplicateTrade] = useState<TradeCreate | null>(null);
  const addToast = useUIStore((state) => state.addToast);

  const resetTradeForm = () => {
    setIsDialogOpen(false);
    setFormData({ product_code: "", market: "", platform_code: "", cash_platform_code: "", shares: "", amount: "", net_amount: "", price: "", fee: "", trade_date: toDateOnly(new Date()) });
    setAmountAnchor("actual");
  };

  // 买入金额双字段联动（#193）：手改字段保留原始输入并记锚点，另一字段回填埋入量化派生值；
  // fee 变更按锚点重算。创建与编辑表单同构，仅状态载体不同
  const onBuyFieldChange = (changed: "actual" | "net", value: string) => {
    setAmountAnchor(changed);
    const fields = changed === "actual"
      ? { actual: value, net: formData.net_amount, fee: formData.fee }
      : { actual: formData.amount, net: value, fee: formData.fee };
    const r = applyBuyAmountLinkage(changed, changed, fields);
    setFormData({ ...formData, amount: r.actual, net_amount: r.net });
  };

  const onBuyFeeChange = (value: string) => {
    const r = applyBuyAmountLinkage("fee", amountAnchor, {
      actual: formData.amount,
      net: formData.net_amount,
      fee: value,
    });
    setFormData({ ...formData, fee: value, amount: r.actual, net_amount: r.net });
  };

  const onEditBuyFieldChange = (changed: "actual" | "net", value: string) => {
    setEditAmountAnchor(changed);
    const fields = changed === "actual"
      ? { actual: value, net: editFormData.net_amount, fee: editFormData.fee }
      : { actual: editFormData.amount, net: value, fee: editFormData.fee };
    const r = applyBuyAmountLinkage(changed, changed, fields);
    setEditFormData({ ...editFormData, amount: r.actual, net_amount: r.net });
  };

  const onEditBuyFeeChange = (value: string) => {
    const r = applyBuyAmountLinkage("fee", editAmountAnchor, {
      actual: editFormData.amount,
      net: editFormData.net_amount,
      fee: value,
    });
    setEditFormData({ ...editFormData, fee: value, amount: r.actual, net_amount: r.net });
  };

  // 派生量与阻断校验（#193）：买入净额 ≤ 0 阻断提交；卖出有价时展示毛额/到手、到手 ≤ 0 阻断
  //（镜像后端 trade_service 口径：买入净额=实付−手续费，卖出到手=quantize(份额×价格)−手续费）
  const createBuyNet = netFromActual(formData.amount, formData.fee);
  const createBuyNetInvalid = tradeType === "buy" && createBuyNet !== null && createBuyNet <= 0;
  const createSellDerived =
    tradeType === "sell"
      ? sellDerivedAmounts(formData.shares, formData.price, formData.fee)
      : null;
  const createSellNetInvalid =
    tradeType === "sell" && createSellDerived !== null && createSellDerived.actualReceived <= 0;
  const editBuyNet = netFromActual(editFormData.amount, editFormData.fee);
  const editBuyNetInvalid =
    editingTrade?.trade_type === "buy" && editBuyNet !== null && editBuyNet <= 0;
  const editSellDerived =
    editingTrade?.trade_type === "sell"
      ? sellDerivedAmounts(editFormData.shares, editFormData.price, editFormData.fee)
      : null;
  const editSellNetInvalid =
    editingTrade?.trade_type === "sell" &&
    editSellDerived !== null &&
    editSellDerived.actualReceived <= 0;

  // #1012：买入弹窗有效扣款平台（显式扣款平台，留空回退交易平台）的当前可用现金提示。
  // 只认有效平台：产品不进 query key，金额/手续费变更不触发请求；平台切换即新 key 查询。
  const effectiveCashPlatform =
    tradeType === "buy" ? formData.cash_platform_code || formData.platform_code || "" : "";
  const {
    data: availableCash,
    isLoading: cashLoading,
    isError: cashIsError,
    error: cashError,
    refetch: refetchCash,
  } = useAvailableCash(code, effectiveCashPlatform, isDialogOpen && tradeType === "buy");

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!formData.platform_code) {
      // 原生 select 替换为自定义组件后浏览器校验失效，须手动拦截（与 SubscriptionsContent 同口径）
      addToast({ type: "error", title: "表单校验失败", message: "请选择平台" });
      return;
    }
    const payload: TradeCreate = {
      portfolio_code: code,
      product_code: formData.product_code,
      market: formData.market || undefined,
      platform_code: formData.platform_code || undefined,
      // 扣款平台仅买入可传（#493）：卖出到账平台改在确认弹窗录入，创建期传会被后端
      // 以 CASH_PLATFORM_NOT_ALLOWED 拒绝，故此处按方向直接不发
      cash_platform_code:
        tradeType === "buy" ? formData.cash_platform_code || undefined : undefined,
      trade_type: tradeType,
      trade_date: formData.trade_date,
      price: formData.price ? parseFloat(formData.price) : undefined,
      fee: formData.fee ? parseFloat(formData.fee) : 0,
      ...(tradeType === "buy"
        ? { amount: parseFloat(formData.amount) }
        : { shares: parseFloat(formData.shares) }),
    };
    createTrade.mutate(payload, {
      onSuccess: resetTradeForm,
      onError: (error: unknown) => {
        // 重复交易：弹确认框引导 allow_duplicate 重试（hook 层已抑制该错误码的 toast）
        if (error instanceof ApiException && error.code === "DUPLICATE_TRADE") {
          setDuplicateTrade(payload);
        }
      },
    });
  };

  // 打开编辑 Dialog 并按方向预填（#174）：买入预填金额、卖出预填份额
  // 买入预填双维度（#193）：实际=actual_amount（#182 D1 含费口径）、净投入=amount，
  // 两持久化值差恒为 fee（后端不变量），锚点默认实际字段
  const openEditDialog = (trade: Trade) => {
    setEditingTrade(trade);
    setEditAmountAnchor("actual");
    setEditFormData({
      amount:
        trade.trade_type === "buy" ? String(trade.actual_amount ?? trade.amount ?? "") : "",
      net_amount:
        trade.trade_type === "buy" && trade.amount != null ? String(trade.amount) : "",
      shares: trade.trade_type === "sell" ? String(trade.shares ?? "") : "",
      price: trade.price != null ? String(trade.price) : "",
      fee: trade.fee ? String(trade.fee) : "",
      trade_date: trade.trade_date,
      notes: trade.notes ?? "",
    });
  };

  const handleEditSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingTrade) return;
    // 仅组装非空字段：空串不入 payload（exclude_unset 语义下避免误清）
    const payload: TradeUpdate = {};
    if (editingTrade.trade_type === "buy" && editFormData.amount) {
      payload.amount = parseFloat(editFormData.amount);
    }
    if (editingTrade.trade_type === "sell" && editFormData.shares) {
      payload.shares = parseFloat(editFormData.shares);
    }
    if (editFormData.price) payload.price = parseFloat(editFormData.price);
    if (editFormData.fee) payload.fee = parseFloat(editFormData.fee);
    if (editFormData.trade_date) payload.trade_date = editFormData.trade_date;
    if (editFormData.notes) payload.notes = editFormData.notes;
    // 失败时 hook 已 toast，Dialog 保持打开可重试（不挂 onError 关闭逻辑）
    updateTrade.mutate(payload, { onSuccess: () => setEditingTrade(null) });
  };

  // 已确认卖出的窄表单（#493 §3.4.5）：只提交 cash_confirm_date + notes 子集，
  // 与后端 PUT 的窄例外一致（混入其他字段整体拒绝 → 故此处绝不带其他财务字段）
  const openArrivalDialog = (trade: Trade) => {
    setArrivalTrade(trade);
    setArrivalFormData({
      cash_confirm_date: trade.cash_confirm_date ?? "",
      notes: trade.notes ?? "",
    });
  };

  const handleArrivalSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!arrivalTrade || !arrivalFormData.cash_confirm_date) return;
    const payload: TradeUpdate = { cash_confirm_date: arrivalFormData.cash_confirm_date };
    // 备注只在有值时随行：空串不入 payload（exclude_unset 语义下避免误清）
    if (arrivalFormData.notes) payload.notes = arrivalFormData.notes;
    updateTrade.mutate(payload, { onSuccess: () => setArrivalTrade(null) });
  };

  // confirm 动作由 TradeConfirmDialog 内部触发（#248），此处仅处理其余三个动作
  // （#493：三个动作都是**整组**口径，故 portfolio_code 从 mutation variables 传，
  //   不依赖响应里不存在的字段——cancel/unconfirm 只回 {message}、delete 无响应体）
  const runConfirm = () => {
    if (!confirmState) return;
    const { action, id } = confirmState;
    if (action === "cancel") cancelTrade.mutate({ id, portfolioCode: code });
    else if (action === "unconfirm") unconfirmTrade.mutate({ id, portfolioCode: code });
    else if (action === "delete") deleteTradeMutation.mutate({ id, portfolioCode: code });
    setConfirmState(null);
  };

  // #248 确认信息弹窗派生：被确认交易取自当前页列表（含读侧 product_name）；
  // #493：现金平台/到账日一律读基金腿的读侧派生字段（后端按配对 CASH 腿批量派生），
  // 不再从当前页里寻找配对 CASH 行——分页/状态筛选拆散或半确认组时同样完整
  const confirmingTrade =
    confirmState?.action === "confirm"
      ? trades.find((t) => t.id === confirmState.id) ?? null
      : null;
  // 行掉出当前列表时（refetch/翻页/他端确认）同步清空 confirmState：open 以「行在
  // 列表中」门控属被动关闭（onOpenChange 不触发），不清 state 行重现时弹窗会自发重开
  useEffect(() => {
    if (confirmState?.action === "confirm" && !confirmingTrade) {
      setConfirmState(null);
    }
  }, [confirmState, confirmingTrade]);

  // 筛选栏控件（visual-spec §9）：顺序 = 交易日期区间 → 确认日期区间 → 状态 → 产品 → 平台 → 类型；
  // 控件统一 h-9（桌面）/h-10（移动 sheet），下拉走 ui/select（「全部 X」用 "all" 哨兵，Radix SelectItem 不允许空串值）；
  // 平台为 SearchablePlatformSelect（Popover，null 哨兵）；
  // 产品为 ProductFilterDialog 多选弹窗触发按钮（#155），outline 风格同筛选栏。
  // 同一份控件渲染器只替换值来源与更新回调：桌面写 applied，移动写 draft。
  const renderFilterControls = (
    values: TradeFilters,
    update: (patch: Partial<TradeFilters>) => void,
    mobile: boolean,
    onReset?: () => void
  ) => {
    const rangeWidth = mobile ? "h-10 w-full" : "h-9 w-auto min-w-[180px] max-w-[320px]";
    const selectWidth = mobile ? "h-10 w-full" : "h-9 w-[150px]";
    const productSelectWidth = mobile ? "h-10 w-full" : "h-9 w-[220px]";
    return (
      <>
        <DateRangePicker
          value={values.tradeRange}
          onChange={(r) => update({ tradeRange: r })}
          label="交易日期"
          numberOfMonths={mobile ? 1 : 2}
          className={rangeWidth}
        />
        <DateRangePicker
          value={values.confirmRange}
          onChange={(r) => update({ confirmRange: r })}
          label="确认日期"
          numberOfMonths={mobile ? 1 : 2}
          className={rangeWidth}
        />
        <Select
          value={values.statusFilter ?? "all"}
          onValueChange={(v) => update({ statusFilter: v === "all" ? undefined : v })}
        >
          <SelectTrigger className={selectWidth}>
            <SelectValue placeholder="全部状态" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部状态</SelectItem>
            <SelectItem value="pending">待确认</SelectItem>
            <SelectItem value="confirmed">已确认</SelectItem>
            <SelectItem value="cancelled">已取消</SelectItem>
          </SelectContent>
        </Select>
        <ProductFilterSelect
          variant={mobile ? "mobile" : "desktop"}
          value={values.productFilters ?? []}
          onChange={(selection) => {
            // 空选择归一为 undefined（= 全部产品），与非默认筛选判定口径一致
            update({ productFilters: selection.length ? selection : undefined });
          }}
          className={productSelectWidth}
        />
        <SearchablePlatformSelect
          platforms={platforms}
          value={values.platformFilter ?? null}
          onChange={(v) => update({ platformFilter: v ?? undefined })}
          specialOptionLabel="全部平台"
          className={selectWidth}
        />
        <Select
          value={values.tradeTypeFilter ?? "all"}
          onValueChange={(v) => update({ tradeTypeFilter: v === "all" ? undefined : v })}
        >
          <SelectTrigger className={selectWidth}>
            <SelectValue placeholder="全部类型" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部类型</SelectItem>
            <SelectItem value="buy">买入</SelectItem>
            <SelectItem value="sell">卖出</SelectItem>
          </SelectContent>
        </Select>
        {hasNonDefaultFilter && !mobile && (
          <Button variant="ghost" size="sm" className="h-9" onClick={onReset}>
            重置
          </Button>
        )}
      </>
    );
  };

  const updateAppliedFilters = (patch: Partial<TradeFilters>) => {
    setApplied(patch);
    setPage(1);
  };

  const isMobile = variant === "mobile";

  // 操作按钮矩阵单点（#907：桌面操作列与移动卡操作行共用，避免两处漂移）：
  // #789 只读详情入口**每一行**都有（含 CASH 腿）；详情弹窗无写操作，不触碰生命周期矩阵。
  // 生命周期对齐后端允许矩阵（#176）：pending=编辑/确认/取消（场内无取消，与 cancel_trade 的
  // CANNOT_CANCEL_EXCHANGE 一致）/删除；confirmed=取消确认/修改引导，无删除。
  // #493：调仓 CASH 腿（含孤儿行）不露出任何生命周期按钮——后端对其 confirm/unconfirm/cancel/delete
  // 一律 CASH_TRADE_FORBIDDEN，唯一驱动入口是基金腿。
  const renderTradeActions = (trade: Trade) => (
    <>
      <RowActionButton
        icon={Info}
        label="详情"
        onClick={() => openTradeDetail(trade.id)}
      />
      {isAdmin && !isRebalCashLeg(trade) && (
        <>
          {trade.status === "pending" && (
            <>
              <RowActionButton
                icon={Pencil}
                label="编辑"
                onClick={() => openEditDialog(trade)}
              />
              <RowActionButton
                icon={CheckCircle}
                label="确认"
                onClick={() => setConfirmState({ action: "confirm", id: trade.id })}
                disabled={confirmTrade.isPending}
              />
              {trade.market !== "CN_EXCHANGE" && (
                <RowActionButton
                  icon={XCircle}
                  label="取消"
                  destructive
                  onClick={() => setConfirmState({ action: "cancel", id: trade.id })}
                  disabled={cancelTrade.isPending}
                />
              )}
              <RowActionButton
                icon={Trash2}
                label="删除"
                destructive
                onClick={() => setConfirmState({ action: "delete", id: trade.id })}
                disabled={deleteTradeMutation.isPending}
              />
            </>
          )}
          {trade.status === "confirmed" && (
            <>
              <RowActionButton
                icon={Undo}
                label="取消确认"
                destructive
                onClick={() => setConfirmState({ action: "unconfirm", id: trade.id })}
              />
              {canEditArrivalDate(trade) ? (
                // 已确认**基金**卖出的窄例外（#493）：只开放到账日期 + 备注，其他财务字段
                // 仍先取消确认。CASH 卖出腿（赎回 sub_ 腿 / 现金转移主腿）走 #525 门控排除：
                // 它们没有可改的到账日语义（后端 PUT 一律 CASH_TRADE_FORBIDDEN，读侧派生
                // 的 cash_confirm_date 恒 null），露出按钮即死路入口
                <RowActionButton
                  icon={CalendarClock}
                  label="修改到账日期"
                  onClick={() => openArrivalDialog(trade)}
                />
              ) : (
                <RowActionButton icon={Pencil} label="修改" onClick={() => setEditHint(true)} />
              )}
            </>
          )}
        </>
      )}
    </>
  );

  // 主行（普通单行 / 结对主行共用）；结对主行去下边框使主+子视觉成组（规范 §8 结对行）
  // keepCashSourceLabel（#719）：派生 pair 的主行就是那条现金腿本身，产品列**保持来源标注**
  // （现金 · 调仓）而非换成「现金类资产」——补出对手腿时读的是资金去向，不是产品名，
  // 且主行列结构按 issue 口径不动。真实转移对（双 CASH，sell 主）不走这里，形态照旧。
  const renderMainRow = (trade: Trade, isPairMain: boolean, keepCashSourceLabel = false) => (
    <TableRow key={trade.id} className={isPairMain ? "border-b-0" : undefined}>
      <TableCell>
        {/* CASH 孤儿单行：产品列改显示业务来源（§5.8 简化口径）；结对主行/基金单行走 ProductCell 双行 */}
        {isCashLeg(trade) && (!isPairMain || keepCashSourceLabel) ? (
          <span className="text-sm">{cashOrphanLabel(trade)}</span>
        ) : (
          <ProductCell
            code={trade.product_code}
            name={trade.product_name}
            market={trade.market}
            displayCode={trade.display_code}
          />
        )}
      </TableCell>
      <TableCell>
        {trade.platform_code ? <NameCodeCell code={trade.platform_code} nameMap={platformNameMap} /> : "--"}
      </TableCell>
      <TableCell>
        {/* 方向标识无状态语义：neutral badge + 方向色圆点（lib/colors，#127） */}
        <Badge variant="neutral">
          <span
            className="mr-1.5 h-1.5 w-1.5 rounded-full"
            style={{ background: tradeDirectionColors(theme)[trade.trade_type === "buy" ? "buy" : "sell"] }}
          />
          {trade.trade_type === "buy" ? "买入" : "卖出"}
        </Badge>
      </TableCell>
      {/* 金额=净额 amount（#173 口径：买入 金额+手续费=实扣、卖出 金额−手续费=实到）；
          真 0 正常显示 ¥0.00 / 0.00 份，空值由 format 函数 fallback 出 --（#249） */}
      <TableCell className="number-cell">
        {formatCurrency(trade.amount)}
      </TableCell>
      {/* 现金腿无份额/净值语义（shares=NULL、price 恒为记账单位 1）：传 null 交回 formatter
          出 `--` 占位（§12），不把 1.0000 渲成现金的「净值」（#732） */}
      <TableCell className="number-cell">
        {formatSharesUnit(isCashLeg(trade) ? null : trade.shares)}
      </TableCell>
      <TableCell className="number-cell">
        {formatCurrency(trade.fee)}
      </TableCell>
      <TableCell className="number-cell">{formatNav(isCashLeg(trade) ? null : trade.price)}</TableCell>
      <TableCell>
        {/* 成对日期合并单列（#355）：上行交易日、下行确认日；pending 的确认日是预计值，下行内联标注 */}
        <DatePairCell
          topLabel="交易日期"
          topValue={formatDate(trade.trade_date)}
          bottomLabel="确认日期"
          bottomValue={trade.confirm_date ? formatDate(trade.confirm_date) : "--"}
          estimated={trade.status === "pending" && !!trade.confirm_date}
        />
      </TableCell>
      <TableCell>
        <Badge variant={getStatusBadgeVariant(trade.status)}>
          {getTradeStatusLabel(trade.status)}
        </Badge>
      </TableCell>
      <TableCell className="text-right">{renderTradeActions(trade)}</TableCell>
    </TableRow>
  );

  // 现金子行（规范 §8，**仅限结果集里的真实现金腿**；派生对手腿走 renderCounterpartSubRow）：
  // 首列 pl-8、整行 bg-muted/50、内容 text-xs；金额 text-foreground 手工 +/- 前缀
  // （资金流向非涨跌语义，禁用 gain/loss token）；操作列空、不单独响应 hover。
  // 首列标签 nowrap（#733）：首列是表内最窄的一档，CJK 默认可逐字断行，会把「华宝证券」
  // 这类平台名/产品名切成两行读成两个词——与同函数兄弟节点（生效日、份额 @ 净值）同纪律。
  const renderCashSubRow = (main: Trade, sub: SubLeg) => {
    // #493 + 评审加固：现金腿生效日未到、或生效日已到但**仍未 confirmed**（跨天转移的
    // 转入腿到期未确认时是 pending、不计入可用现金）→ 标注「现金待到账」——状态列显示的是
    // 主行（基金腿）的已确认，故须在子行显式区分，避免把尚未到账的现金标成已经到账
    const meta = cashSubMeta(main, { arrived: cashLegArrived(sub) });
    const platformName = sub.platform_code ? platformNameMap.get(sub.platform_code) : undefined;
    return (
      <TableRow
        key={`cash-${sub.id}`}
        data-testid="trade-cash-subrow"
        className="bg-muted/50 hover:bg-muted/50"
      >
        <TableCell className="pl-8">
          <span className="whitespace-nowrap text-xs text-muted-foreground">
            {meta.label}
            {platformName ? ` · ${platformName}` : ""}
          </span>
        </TableCell>
        {/* 空占位以 colSpan 折叠（#355）：主行 10 列 = 产品·平台·类型·金额·份额·手续费·价格·日期·状态·操作，
            子行 = 标签(1) + 平台·类型(2) + 金额(1) + 份额·手续费·价格(3) + 生效日(1) + 状态·操作(2) = 10。
            子行槽位纯位置耦合、tsc/lint 拦不住，折叠后 span 写错会立刻在视觉上暴露而非静默错一列 */}
        <TableCell colSpan={2} />
        <TableCell className="number-cell">
          <span className="text-xs text-foreground">
            {meta.sign}
            {formatCurrency(sub.amount ?? 0)}
          </span>
        </TableCell>
        <TableCell colSpan={3} />
        {/* 现金腿生效日（#493）：买入=扣款日 T、卖出=到账日 A；与主行「交易/确认日期」同列对齐 */}
        <TableCell>
          <span className="whitespace-nowrap text-xs text-muted-foreground">
            {sub.confirm_date ? formatDate(sub.confirm_date) : ""}
          </span>
        </TableCell>
        <TableCell colSpan={2} />
      </TableRow>
    );
  };

  /**
   * 对手腿子行（#719「只补信息、不补行」的渲染端）：同组对手腿被筛选/分页挡在
   * 结果集外时，用后端只读快照 `paired_leg` 合成这一行。**派生 pair 一律走这里**，
   * 包括对手腿是另一条现金腿的平台间转移（§8 派生形态：`↳ 转出/转入 平台名`、
   * 金额不带 +/-）——现金对手腿若走 renderCashSubRow 会渲成「现金到账 · 平台 +¥N」，
   * 与三处详情卡（同取 counterpartSubLabel 现金分支）两种形态，且规范承诺的列表
   * 形态不可达（#721 评审 S1）。
   * 与现金子行同一副列位（1 + 2 + 1 + 3 + 1 + 2 = 10，#355 colSpan 折叠算式），差别只在：
   * ① 金额取对手腿的 `amount`（基金腿=买入扣费后净投入/卖出成交额，#173 口径）且
   *   **不加 +/- 前缀**——前缀讲的是资金流向，只属于真实现金子行；实扣/实到在本行主行的现金金额处读；
   * ② 首列带 `↳` 前缀（#719 视觉稿），标明这是「另一条腿」而非本行的现金子记录；
   * ③ 无操作入口（派生快照不是可导航的真实行），不响应 hover。
   */
  const renderCounterpartSubRow = (sub: SubLeg) => {
    const platformName = sub.platform_code ? platformNameMap.get(sub.platform_code) : undefined;
    const label = counterpartSubLabel(sub, platformName);
    if (!label) return null;
    return (
      <TableRow
        key={`counterpart-${sub.id}`}
        data-testid="trade-counterpart-subrow"
        className="bg-muted/50 hover:bg-muted/50"
      >
        <TableCell className="pl-8">
          <span className="whitespace-nowrap text-xs text-muted-foreground">{label}</span>
        </TableCell>
        <TableCell colSpan={2} />
        <TableCell className="number-cell">
          <span className="text-xs text-foreground">{formatCurrency(sub.amount ?? 0)}</span>
        </TableCell>
        {/* 份额·价格·手续费合并槽位：现金腿无份额无净值语义，只在对手是基金腿时填 */}
        <TableCell colSpan={3} className="text-right">
          {!isCashLeg(sub) && sub.shares != null && (
            <span className="whitespace-nowrap text-xs text-muted-foreground tabular-nums">
              {formatSharesUnit(sub.shares)} @ {formatNav(sub.price)}
              {sub.fee ? ` · 费 ${formatCurrency(sub.fee)}` : ""}
            </span>
          )}
        </TableCell>
        <TableCell>
          <span className="whitespace-nowrap text-xs text-muted-foreground">
            {counterpartDateText(sub)}
          </span>
        </TableCell>
        <TableCell colSpan={2} />
      </TableRow>
    );
  };

  // ── 移动卡分支（#907，visual-spec §8 流水卡解剖）─────────────────────────────
  // 与桌面表格同一份语义、同一组 format/tradePairs 单点；桌面 Table JSX 不动。
  // 子块文案/状态判据消费 tradePairs（cashSubMeta+cashLegArrived / counterpartSubLabel /
  // counterpartDateText）：± 只给真现金腿、派生金额无 ±、子块无操作入口，与桌面子行同纪律。

  // 现金子块（仅限结果集里的真实现金腿）：标签 nowrap + 金额 text-foreground 手工 ± + 生效日
  // （买入=扣款日 T、卖出=到账日 A；无生效日留空不渲，与桌面子行空串例外一致）。
  const renderCashSubBlock = (main: Trade, sub: SubLeg) => {
    const meta = cashSubMeta(main, { arrived: cashLegArrived(sub) });
    const platformName = sub.platform_code ? platformNameMap.get(sub.platform_code) : undefined;
    // #986：拼成字符串供展开控件生成可访问名；渲染结果与两段文本节点逐字一致。
    const labelText = [meta.label, platformName].filter(Boolean).join(" · ");
    return (
      <FlowCardSubBlock testId="trade-cash-subrow" label={labelText}>
        <span data-testid="trade-cash-amount" className="whitespace-nowrap text-foreground">{meta.sign}{formatCurrency(sub.amount ?? 0)}</span>
        {sub.confirm_date && (
          <span className="whitespace-nowrap text-muted-foreground">{formatDate(sub.confirm_date)}</span>
        )}
      </FlowCardSubBlock>
    );
  };

  // 派生对手子块（#719）：↳ 标签 + 金额无 ± + 份额@净值·费（仅基金对手）+ 生效日（counterpartDateText）。
  // 标签为 null（转移腿两侧平台名都取不到）→ 不渲子块，与桌面 renderCounterpartSubRow 一致。
  const renderCounterpartSubBlock = (sub: SubLeg) => {
    const platformName = sub.platform_code ? platformNameMap.get(sub.platform_code) : undefined;
    const label = counterpartSubLabel(sub, platformName);
    if (!label) return null;
    const dateText = counterpartDateText(sub);
    return (
      <FlowCardSubBlock testId="trade-counterpart-subrow" label={label}>
        <span className="whitespace-nowrap text-foreground">{formatCurrency(sub.amount ?? 0)}</span>
        {!isCashLeg(sub) && sub.shares != null && (
          <>
            <span
              data-testid="trade-counterpart-shares"
              className="whitespace-nowrap text-muted-foreground tabular-nums"
            >
              {formatSharesUnit(sub.shares)} @ {formatNav(sub.price)}
            </span>
            {sub.fee ? (
              // #986 L2 N2：费片段自身带语义前缀，换行到行首不会留下孤立的「·」；
              // 与份额片段之间的间隔由槽位统一 gap-x-2 提供。
              <span
                data-testid="trade-counterpart-fee"
                className="whitespace-nowrap text-muted-foreground"
              >
                费 {formatCurrency(sub.fee)}
              </span>
            ) : null}
          </>
        )}
        {dateText && <span className="whitespace-nowrap text-muted-foreground">{dateText}</span>}
      </FlowCardSubBlock>
    );
  };

  // 主卡：头行（名称 + code·市场·平台次行 / 类型 chip neutral / 状态 badge）→ 常显金额
  // → 份额/手续费/价格核对明细 → 日期行（交易/确认，pending 预计）→ 操作行（仅主行）。
  // 结对主行卡内追加子块（现金腿/派生对手），与桌面主+子成组同语义。
  const renderTradeCard = (row: TradeRow) => {
    const trade = row.kind === "pair" ? row.main : row.trade;
    const isPairMain = row.kind === "pair";
    const keepCashSourceLabel = row.kind === "pair" ? row.derived : false;
    const isCash = isCashLeg(trade);
    const platformName = trade.platform_code ? platformNameMap.get(trade.platform_code) : undefined;
    const codeText = formatProductCodeLabel(trade.display_code, trade.product_code, trade.market);
    const marketName = trade.market ? formatMarketName(trade.market) : "";
    const showCashSource = isCash && (!isPairMain || keepCashSourceLabel);
    const title = showCashSource ? cashOrphanLabel(trade) : trade.product_name || codeText;
    const metaParts = showCashSource ? [] : [trade.product_name ? codeText : "", marketName];
    if (trade.platform_code) metaParts.push(platformName || trade.platform_code);
    const meta = metaParts.filter(Boolean).join(" · ");
    return (
      <FlowCard key={trade.id} testId="trade-card">
        <FlowCardHeader
          title={title}
          meta={meta || undefined}
          aside={
            <>
              <Badge variant="neutral">
                <span
                  className="mr-1.5 h-1.5 w-1.5 rounded-full"
                  style={{ background: tradeDirectionColors(theme)[trade.trade_type === "buy" ? "buy" : "sell"] }}
                />
                {trade.trade_type === "buy" ? "买入" : "卖出"}
              </Badge>
              <Badge variant={getStatusBadgeVariant(trade.status)}>{getTradeStatusLabel(trade.status)}</Badge>
            </>
          }
        />
        <FlowCardKVGrid
          items={[
            { label: "金额", value: formatCurrency(trade.amount) },
          ]}
          secondaryItems={[
            { label: "份额", value: formatSharesUnit(isCash ? null : trade.shares), testId: "trade-card-shares" },
            { label: "手续费", value: formatCurrency(trade.fee) },
            { label: "价格", value: formatNav(isCash ? null : trade.price), testId: "trade-card-price" },
          ]}
          detailsTestId="trade-card-details"
        />
        <div>
          <DatePairCell
            topLabel="交易日期"
            topValue={formatDate(trade.trade_date)}
            bottomLabel="确认日期"
            bottomValue={trade.confirm_date ? formatDate(trade.confirm_date) : "--"}
            estimated={trade.status === "pending" && !!trade.confirm_date}
            showLabels
          />
        </div>
        <FlowCardActions>{renderTradeActions(trade)}</FlowCardActions>
        {row.kind === "pair" &&
          (row.derived || !isCashLeg(row.sub)
            ? renderCounterpartSubBlock(row.sub)
            : renderCashSubBlock(row.main, row.sub))}
      </FlowCard>
    );
  };

  if (portfolioLoading) return <LoadingState />;
  if (portfolioError) return <QueryErrorState error={portfolioErr} onRetry={refetchPortfolio} />;
  if (!portfolio) return <LoadingState />;
  if (isLoading) return <LoadingState />;

  return (
    <div className={isMobile ? "space-y-4" : "space-y-6"}>
      <PageHeader
        variant={variant}
        crumbs={[
          { href: basePath, label: "组合", ariaLabel: "返回组合列表" },
          { href: `${basePath}/${code}`, label: portfolio.name, ariaLabel: "返回组合详情" },
        ]}
        title="调仓交易"
        meta={`组合代码: ${code}`}
        actions={isAdmin && <Dialog open={isDialogOpen} onOpenChange={setIsDialogOpen} modal={false}>
          <DialogTrigger asChild>
            <Button>
              <Plus className="mr-2 h-4 w-4" />
              提交交易
            </Button>
          </DialogTrigger>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>提交交易</DialogTitle>
              <DialogDescription>提交买入或卖出交易</DialogDescription>
            </DialogHeader>
            <form onSubmit={handleSubmit}>
              <div className="space-y-4 py-4">
                <div className="flex gap-2">
                  <Button
                    type="button"
                    variant={tradeType === "buy" ? "default" : "outline"}
                    onClick={() => setTradeType("buy")}
                    className="flex-1"
                  >
                    买入
                  </Button>
                  <Button
                    type="button"
                    variant={tradeType === "sell" ? "default" : "outline"}
                    onClick={() => setTradeType("sell")}
                    className="flex-1"
                  >
                    卖出
                  </Button>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="product_code">产品</Label>
                  {/* 可搜索单选下拉（粒度 code|market，消除按 code 猜测市场的歧义）+ 新建入口 */}
                  <div className="flex gap-2">
                    <div className="min-w-0 flex-1">
                      <SearchableProductSelect
                        id="product_code"
                        activeOnly
                        value={
                          formData.product_code
                            ? { code: formData.product_code, market: formData.market }
                            : null
                        }
                        onChange={(v) =>
                          setFormData({
                            ...formData,
                            product_code: v?.code ?? "",
                            market: v?.market ?? "",
                          })
                        }
                      />
                    </div>
                    <Button
                      type="button"
                      variant="outline"
                      size="icon"
                      className="h-10 w-10 shrink-0"
                      aria-label="新增产品"
                      title="新增产品"
                      onClick={() => setProductFormOpen(true)}
                    >
                      <Plus className="h-4 w-4" />
                    </Button>
                  </div>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="platform_code">交易平台</Label>
                  <SearchablePlatformSelect
                    platforms={platforms}
                    value={formData.platform_code || null}
                    onChange={(v) => setFormData({ ...formData, platform_code: v ?? "" })}
                    placeholder="请选择平台"
                    id="platform_code"
                  />
                </div>
                {/* 现金平台只在买入侧出现（#493）：买入=扣款平台、创建即扣款；
                    卖出的到账平台与到账日一律在确认弹窗录入（创建期传入后端直接拒绝） */}
                {tradeType === "buy" && (
                  <div className="space-y-2">
                    <Label htmlFor="cash_platform_code">扣款平台（可选）</Label>
                    <SearchablePlatformSelect
                      platforms={platforms}
                      value={formData.cash_platform_code || null}
                      onChange={(v) => setFormData({ ...formData, cash_platform_code: v ?? "" })}
                      specialOptionLabel="同交易平台"
                      id="cash_platform_code"
                    />
                  </div>
                )}
                {/* #1012：有效扣款平台的当前可用现金提示（只读、不阻断提交，后端仍是权威）。
                    失败态整行替换（不保留旧金额、不显示 0），重试成功后恢复金额行。
                    判序「加载 → 失败 → 成功」是 Q1-A 护栏：「同 key 后台重取失败且已有缓存金额」
                    分支暂无 E2E 覆盖（需等过 staleTime 10s），勿调换 cashIsError 与 availableCash 顺序。
                    重试按钮不压缩高度（保持 size="sm" 触控目标，visual-spec §8/§14 ≥24px）。 */}
                {tradeType === "buy" && isDialogOpen && effectiveCashPlatform && (
                  <div data-testid="buy-available-cash-hint">
                    {cashLoading ? (
                      <p className="flex items-center gap-2 text-xs text-muted-foreground">
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        可用现金查询中…
                      </p>
                    ) : cashIsError ? (
                      <Alert variant="destructive" data-testid="buy-available-cash-error">
                        <AlertDescription className="flex flex-wrap items-center gap-x-2 gap-y-1">
                          <span>可用量查询失败：{getErrorMessage(cashError, "请稍后重试")}</span>
                          <Button
                            type="button"
                            variant="link"
                            size="sm"
                            onClick={() => refetchCash()}
                          >
                            重试
                          </Button>
                        </AlertDescription>
                      </Alert>
                    ) : availableCash ? (
                      <p className="text-xs text-muted-foreground">
                        该平台当前可用现金：
                        <span className="tabular-nums">{formatCurrency(availableCash.available_cash)}</span>
                      </p>
                    ) : null}
                  </div>
                )}
                {/* 买入创建即记账（#493 决策 1）：扣款腿当场 confirmed、基金份额待确认。
                    不写清楚会让用户误以为「提交≠扣钱」而重复下单 */}
                {tradeType === "buy" && (
                  <Alert data-testid="buy-deduct-hint">
                    <Info className="h-4 w-4" />
                    <AlertDescription>
                      提交即记扣款：现金按所选扣款平台当场扣减，基金份额仍待确认（等待确认日）。
                    </AlertDescription>
                  </Alert>
                )}
                {tradeType === "sell" && (
                  <Alert data-testid="sell-arrival-hint">
                    <Info className="h-4 w-4" />
                    <AlertDescription>
                      卖出到账平台与到账日在确认时录入，缺省为到账日=基金确认日、平台=交易平台。
                    </AlertDescription>
                  </Alert>
                )}
                {tradeType === "buy" ? (
                  <>
                    <div className="space-y-2">
                      <Label htmlFor="amount">实际支付金额（含费，元）</Label>
                      <Input
                        id="amount"
                        type="number"
                        step="0.01"
                        value={formData.amount}
                        onChange={(e) => onBuyFieldChange("actual", e.target.value)}
                        required
                      />
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor="net_amount">净投入金额（扣费后，元）</Label>
                      <Input
                        id="net_amount"
                        type="number"
                        step="0.01"
                        value={formData.net_amount}
                        onChange={(e) => onBuyFieldChange("net", e.target.value)}
                        required
                      />
                      <p className="text-xs text-muted-foreground">
                        净投入 = 实付 − 手续费，双向自动联动；提交以实付（含费）为准
                      </p>
                    </div>
                    {createBuyNetInvalid && (
                      <Alert variant="destructive">
                        <AlertDescription>
                          净投入金额需大于 0：手续费不能不小于实际支付金额
                        </AlertDescription>
                      </Alert>
                    )}
                  </>
                ) : (
                  <>
                    <div className="space-y-2">
                      <Label htmlFor="shares">份额</Label>
                      <Input
                        id="shares"
                        type="number"
                        step="0.01"
                        value={formData.shares}
                        onChange={(e) => setFormData({ ...formData, shares: e.target.value })}
                        required
                      />
                    </div>
                    {/* 卖出金额为纯派生量（#190）：只读展示毛额/到手，与后端落库口径一致；场外未填价不展示 */}
                    {createSellDerived && (
                      <div className="space-y-1 rounded-md bg-muted p-3 text-sm">
                        <div className="flex items-center justify-between">
                          <span className="text-muted-foreground">毛额（份额×价格）</span>
                          <span>{formatCurrency(createSellDerived.gross)}</span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-muted-foreground">实际到账（毛额−手续费）</span>
                          <span>{formatCurrency(createSellDerived.actualReceived)}</span>
                        </div>
                      </div>
                    )}
                    {createSellNetInvalid && (
                      <Alert variant="destructive">
                        <AlertDescription>
                          实际到账需大于 0：手续费不能不小于卖出毛额
                        </AlertDescription>
                      </Alert>
                    )}
                  </>
                )}
                <div className="space-y-2">
                  <Label htmlFor="price">价格</Label>
                  <Input
                    id="price"
                    type="number"
                    step="0.0001"
                    value={formData.price}
                    onChange={(e) => setFormData({ ...formData, price: e.target.value })}
                    placeholder="可选，确认时填写"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="fee">手续费（元）</Label>
                  <Input
                    id="fee"
                    type="number"
                    step="0.01"
                    value={formData.fee}
                    onChange={(e) =>
                      tradeType === "buy"
                        ? onBuyFeeChange(e.target.value)
                        : setFormData({ ...formData, fee: e.target.value })
                    }
                    placeholder="默认 0"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="trade_date">交易日期</Label>
                  <DatePicker
                    id="trade_date"
                    date={parseDateOnly(formData.trade_date)}
                    onSelect={(date) => {
                      setFormData({ ...formData, trade_date: toDateOnly(date) });
                    }}
                  />
                </div>
              </div>
              <DialogFooter>
                <Button
                  type="submit"
                  disabled={
                    createTrade.isPending ||
                    !formData.product_code ||
                    createBuyNetInvalid ||
                    createSellNetInvalid
                  }
                >
                  {createTrade.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  提交交易
                </Button>
              </DialogFooter>
            </form>
          </DialogContent>
        </Dialog>}
      />

      <section aria-labelledby="trade-records-heading" className="space-y-4 border-t border-foreground/20 pt-4">
        <div>
          <h2 id="trade-records-heading" className="text-base font-semibold leading-6">交易记录</h2>
          <p className="text-sm text-muted-foreground">买入和卖出记录</p>
        </div>
        <div data-testid="trade-list-card-content">
          {/* 筛选栏（规范 §9）；移动端为底部 sheet + 激活计数 Badge（#904 P1c，控件 h-10） */}
          {variant === "mobile" ? (
            <MobileFilterSheet
              trigger={
                <Button variant="outline" size="sm" className="h-10">
                  <Filter className="mr-2 h-4 w-4" />
                  筛选
                  {activeFilterCount > 0 && (
                    <Badge variant="default" className="ml-2">
                      {activeFilterCount}
                    </Badge>
                  )}
                </Button>
              }
              open={isFilterOpen}
              onOpenChange={(next) => next ? openDraft() : discardDraft()}
              canApply={isFilterValid}
              error={filterError}
              onReset={resetDraft}
              onApply={() => {
                if (apply()) setPage(1);
              }}
            >
              <div className="grid grid-cols-1 gap-3">
                {renderFilterControls(draftFilters, setDraft, true)}
              </div>
            </MobileFilterSheet>
          ) : (
            <div className="mb-3 flex flex-wrap items-center gap-2">
              {renderFilterControls(appliedFilters, updateAppliedFilters, false, resetFilters)}
            </div>
          )}
          {/* 规范 §14：筛选/翻页局部刷新保留旧数据，右上角小 spinner 标记更新 */}
          <div className="relative">
            {isFetching && (
              <Loader2 className="absolute right-2 top-2 z-10 h-4 w-4 animate-spin text-muted-foreground" />
            )}
            {isMobile ? (
              <div
                className="space-y-3"
                aria-busy={isFetching}
                data-testid="trade-card-list"
              >
                {tradeRows.map((row) => renderTradeCard(row))}
              </div>
            ) : (
            <Table aria-busy={isFetching}>
              <TableHeader className="lg:bg-background">
                <TableRow>
                  <TableHead>产品</TableHead>
                  <TableHead>平台</TableHead>
                  <TableHead>类型</TableHead>
                  <TableHead className="number-cell">金额</TableHead>
                  <TableHead className="number-cell">份额</TableHead>
                  <TableHead className="number-cell">手续费</TableHead>
                  <TableHead className="number-cell">价格</TableHead>
                  <TableHead>交易/确认日期</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead className="text-right">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {tradeRows.map((row) =>
                  row.kind === "pair" ? (
                    <Fragment key={row.main.id}>
                      {renderMainRow(row.main, true, row.derived)}
                      {/* 子行两条渲染路径（#719 + #721 评审 S1）：真实腿配对且配对腿是现金 →
                          资金流向子行（± 前缀，既有形态）；派生 pair 一律走对手腿子行
                          （基金对手 `↳ 买入/卖出 产品名（状态）`、现金对手 `↳ 转出/转入 平台名`） */}
                      {row.derived || !isCashLeg(row.sub)
                        ? renderCounterpartSubRow(row.sub)
                        : renderCashSubRow(row.main, row.sub)}
                    </Fragment>
                  ) : (
                    renderMainRow(row.trade, false)
                  )
                )}
              </TableBody>
            </Table>
            )}
          </div>
          {/* #683C 判序承重：失败 → 有筛选为空 → 无筛选为空，三支各自成立，**失败不并入任一 EmptyState**。
              本页失败若落进带筛选那一支，会连带给出「重置筛选」按钮——把后端故障引导成「你筛错了」，
              比同页无筛选的形态更具误导性。
              `trades.length === 0` 前件原样保留（#663⑤ 口径：实测首取/换键失败时 react-query 清空 data，
              前件恒真、判序不可观测）；但失败臂写在外层三元而非塞进该前件之内——同键后台重取失败时
              data **保留**，嵌套形在那一态下失败块不可达。
              不传 className（区块级缺省，与相邻两个 EmptyState 同尺寸，docs/design/visual-spec.md §14）。
              筛选栏那个「重置」按钮不因失败隐藏：它与「重试」是两个动作（改参数重查 vs 原参数重查），
              故障期没收退出口更糟。PaginationBar 失败期自行不渲染（totalPages 回落成 1 页）。 */}
          {tradesError ? (
            <QueryErrorState error={tradesErr} onRetry={refetchTrades} />
          ) : (
            trades.length === 0 &&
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
              <EmptyState message="暂无交易记录" />
            ))
          )}
          <PaginationBar
            page={page}
            pageSize={pageSize}
            total={total}
            totalPages={totalPages}
            variant={variant}
            onPageChange={setPage}
            onPageSizeChange={(size) => {
              setPageSize(size);
              setPage(1);
            }}
          />
        </div>
      </section>

      {/* pending 交易编辑 Dialog（#174）：产品/平台/方向后端不支持改，只读展示 */}
      <Dialog open={!!editingTrade} onOpenChange={(open) => !open && setEditingTrade(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>编辑交易</DialogTitle>
            <DialogDescription>仅待确认交易可编辑，产品/平台/方向不可修改</DialogDescription>
          </DialogHeader>
          {editingTrade && (
            <form onSubmit={handleEditSubmit}>
              <div className="space-y-4 py-4">
                <div className="space-y-2 text-sm">
                  <div className="flex items-center justify-between">
                    <span className="text-muted-foreground">产品</span>
                    <span>
                      {formatProductName(
                        editingTrade.product_name,
                        editingTrade.product_code,
                        editingTrade.display_code
                      )}
                    </span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-muted-foreground">平台</span>
                    <span>
                      {editingTrade.platform_code
                        ? `${platformNameMap.get(editingTrade.platform_code) ?? editingTrade.platform_code}（${editingTrade.platform_code}）`
                        : "--"}
                    </span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-muted-foreground">方向</span>
                    <Badge variant="neutral">
                      <span
                        className="mr-1.5 h-1.5 w-1.5 rounded-full"
                        style={{ background: tradeDirectionColors(theme)[editingTrade.trade_type === "buy" ? "buy" : "sell"] }}
                      />
                      {editingTrade.trade_type === "buy" ? "买入" : "卖出"}
                    </Badge>
                  </div>
                </div>
                {editingTrade.trade_type === "buy" ? (
                  <>
                    <div className="space-y-2">
                      <Label htmlFor="edit_amount">实际支付金额（含费，元）</Label>
                      <Input
                        id="edit_amount"
                        type="number"
                        step="0.01"
                        value={editFormData.amount}
                        onChange={(e) => onEditBuyFieldChange("actual", e.target.value)}
                      />
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor="edit_net_amount">净投入金额（扣费后，元）</Label>
                      <Input
                        id="edit_net_amount"
                        type="number"
                        step="0.01"
                        value={editFormData.net_amount}
                        onChange={(e) => onEditBuyFieldChange("net", e.target.value)}
                      />
                      <p className="text-xs text-muted-foreground">
                        净投入 = 实付 − 手续费，双向自动联动；保存以实付（含费）为准
                      </p>
                    </div>
                    {editBuyNetInvalid && (
                      <Alert variant="destructive">
                        <AlertDescription>
                          净投入金额需大于 0：手续费不能不小于实际支付金额
                        </AlertDescription>
                      </Alert>
                    )}
                  </>
                ) : (
                  <>
                    <div className="space-y-2">
                      <Label htmlFor="edit_shares">份额</Label>
                      <Input
                        id="edit_shares"
                        type="number"
                        step="0.01"
                        value={editFormData.shares}
                        onChange={(e) => setEditFormData({ ...editFormData, shares: e.target.value })}
                      />
                    </div>
                    {editSellDerived && (
                      <div className="space-y-1 rounded-md bg-muted p-3 text-sm">
                        <div className="flex items-center justify-between">
                          <span className="text-muted-foreground">毛额（份额×价格）</span>
                          <span>{formatCurrency(editSellDerived.gross)}</span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-muted-foreground">实际到账（毛额−手续费）</span>
                          <span>{formatCurrency(editSellDerived.actualReceived)}</span>
                        </div>
                      </div>
                    )}
                    {editSellNetInvalid && (
                      <Alert variant="destructive">
                        <AlertDescription>
                          实际到账需大于 0：手续费不能不小于卖出毛额
                        </AlertDescription>
                      </Alert>
                    )}
                  </>
                )}
                <div className="space-y-2">
                  <Label htmlFor="edit_price">价格</Label>
                  <Input
                    id="edit_price"
                    type="number"
                    step="0.0001"
                    value={editFormData.price}
                    onChange={(e) => setEditFormData({ ...editFormData, price: e.target.value })}
                    placeholder="可选，确认时填写"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="edit_fee">手续费（元）</Label>
                  <Input
                    id="edit_fee"
                    type="number"
                    step="0.01"
                    value={editFormData.fee}
                    onChange={(e) =>
                      editingTrade.trade_type === "buy"
                        ? onEditBuyFeeChange(e.target.value)
                        : setEditFormData({ ...editFormData, fee: e.target.value })
                    }
                    placeholder="默认 0"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="edit_trade_date">交易日期</Label>
                  <DatePicker
                    id="edit_trade_date"
                    date={parseDateOnly(editFormData.trade_date)}
                    onSelect={(date) => {
                      setEditFormData({ ...editFormData, trade_date: toDateOnly(date) });
                    }}
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="edit_notes">备注</Label>
                  <Input
                    id="edit_notes"
                    value={editFormData.notes}
                    onChange={(e) => setEditFormData({ ...editFormData, notes: e.target.value })}
                  />
                </div>
              </div>
              <DialogFooter>
                <Button
                  type="submit"
                  disabled={updateTrade.isPending || editBuyNetInvalid || editSellNetInvalid}
                >
                  {updateTrade.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  保存修改
                </Button>
              </DialogFooter>
            </form>
          )}
        </DialogContent>
      </Dialog>

      {/* 已确认卖出的窄表单（#493 §3.4.5）：只改到账日期（+备注），
          其他财务字段仍走「先取消确认」——与后端 PUT 的窄例外字段白名单一一对应 */}
      <Dialog open={!!arrivalTrade} onOpenChange={(open) => !open && setArrivalTrade(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>修改到账日期</DialogTitle>
            <DialogDescription>
              仅可修改到账日期与备注；其他字段请先「取消确认」再修改
            </DialogDescription>
          </DialogHeader>
          {arrivalTrade && (
            <form onSubmit={handleArrivalSubmit}>
              <div className="space-y-4 py-4">
                <div className="space-y-2 text-sm">
                  <div className="flex items-center justify-between">
                    <span className="text-muted-foreground">产品</span>
                    <span>
                      {formatProductName(
                        arrivalTrade.product_name,
                        arrivalTrade.product_code,
                        arrivalTrade.display_code
                      )}
                    </span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-muted-foreground">份额 / 到手金额</span>
                    <span>
                      {formatSharesUnit(arrivalTrade.shares)} / {formatCurrency(arrivalTrade.actual_amount)}
                    </span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-muted-foreground">确认日期</span>
                    <span>{arrivalTrade.confirm_date ? formatDate(arrivalTrade.confirm_date) : "--"}</span>
                  </div>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="arrival_cash_confirm_date">到账日期</Label>
                  <DatePicker
                    id="arrival_cash_confirm_date"
                    date={parseDateOnly(arrivalFormData.cash_confirm_date)}
                    onSelect={(date) =>
                      setArrivalFormData({ ...arrivalFormData, cash_confirm_date: toDateOnly(date) })
                    }
                    showTradingDays
                    // #525：A 早于基金确认日 C 后端必 422（INVALID_DATE_ORDER），
                    // 与确认弹窗同口径提前到选择时硬禁用；C 缺失（异常数据）时不加下界、不臆造
                    dayDisabled={(day) =>
                      !!arrivalTrade.confirm_date && toDateOnly(day) < arrivalTrade.confirm_date
                    }
                  />
                  <p className="text-xs text-muted-foreground">
                    到账日之前该笔资金计入「卖出在途」，不计入可用现金；组内确认日及之后已有快照时须先删除快照。
                  </p>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="arrival_notes">备注</Label>
                  <Input
                    id="arrival_notes"
                    value={arrivalFormData.notes}
                    onChange={(e) =>
                      setArrivalFormData({ ...arrivalFormData, notes: e.target.value })
                    }
                  />
                </div>
              </div>
              <DialogFooter>
                <Button
                  type="submit"
                  disabled={updateTrade.isPending || !arrivalFormData.cash_confirm_date}
                >
                  {updateTrade.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  保存修改
                </Button>
              </DialogFooter>
            </form>
          )}
        </DialogContent>
      </Dialog>

      {/* #789 只读交易详情弹窗：开关事实源是 URL `?trade=`（见组件头注释） */}
      <TradeDetailDialog
        portfolioCode={code}
        tradeId={detailTradeId}
        open={detailTradeId !== null}
        onOpenChange={(open) => !open && closeTradeDetail()}
      />

      {/* #248：确认动作改为信息核对弹窗（完整记录 + 后端预览值），弹窗内二次确认才发起请求。
          #493：到账日期/到账平台在弹窗内录入，由弹窗回传有效选项（缺省不传 → 后端取 A=C、同基金平台） */}
      <TradeConfirmDialog
        open={confirmState?.action === "confirm" && !!confirmingTrade}
        onOpenChange={(open) => !open && setConfirmState(null)}
        trade={confirmingTrade}
        platforms={platforms}
        isConfirming={confirmTrade.isPending}
        onConfirm={(params) => {
          if (confirmState?.action !== "confirm") return;
          confirmTrade.mutate(
            { id: confirmState.id, params },
            { onSuccess: () => setConfirmState(null) }
          );
        }}
      />

      <AlertDialog
        open={!!confirmState && confirmState.action !== "confirm"}
        onOpenChange={(open) => !open && setConfirmState(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{confirmState ? CONFIRM_TEXT[confirmState.action].title : ""}</AlertDialogTitle>
            <AlertDialogDescription>{confirmState ? CONFIRM_TEXT[confirmState.action].desc : ""}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction
              onClick={(e) => {
                e.preventDefault();
                runConfirm();
              }}
              className="bg-destructive-solid text-white hover:bg-destructive-solid/90"
            >
              确认
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={editHint} onOpenChange={setEditHint}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>无法直接修改</AlertDialogTitle>
            <AlertDialogDescription>
              请先点击「取消确认」按钮（↩️图标），将交易状态改为 pending 后再修改
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogAction>知道了</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* DUPLICATE_TRADE 确认重试 */}
      <AlertDialog open={!!duplicateTrade} onOpenChange={(open) => !open && setDuplicateTrade(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>检测到重复交易</AlertDialogTitle>
            <AlertDialogDescription>
              存在同组合/产品/方向/交易日且金额或份额相同的交易，是否仍要提交？
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                if (duplicateTrade) {
                  createTrade.mutate(
                    { ...duplicateTrade, allow_duplicate: true },
                    { onSuccess: resetTradeForm }
                  );
                }
                setDuplicateTrade(null);
              }}
            >
              仍要提交
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      {/* 新增产品：创建成功后自动选中（列表缓存失效由 hook 自带） */}
      <ProductFormDialog
        open={productFormOpen}
        onOpenChange={setProductFormOpen}
        onSuccess={(p) =>
          setFormData((prev) => ({ ...prev, product_code: p.code, market: p.market ?? "" }))
        }
      />
    </div>
  );
}
