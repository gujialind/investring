"use client";

import PageHeader from "@/components/shared/PageHeader";

import { useEffect, useMemo, useState } from "react";
import { useParams } from "next/navigation";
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
import { DatePicker } from "@/components/ui/date-picker";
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
import { Badge } from "@/components/ui/badge";
import { formatCurrency, formatSharesUnit, formatDate, toDateOnly, parseDateOnly, getStatusBadgeVariant, formatProductCodeLabel, formatMarketName } from "@/lib/utils";
import { Plus, Loader2, CheckCircle, XCircle, Undo, Filter, Pencil, Info } from "lucide-react";
import RowActionButton from "@/components/shared/RowActionButton";
import { ShareChangeEventCreate, ApiException, getErrorMessage } from "@/lib/api";
import { platformApi } from "@/lib/api";
import { EventType } from "@/types/common";
import type { ShareChangeEvent } from "@/types/share-change-event";
import { useUIStore } from "@/stores/uiStore";
import { usePortfolio } from "@/hooks/usePortfolio";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  useShareChangeEventList,
  useCreateShareChangeEvent,
  useUpdateShareChangeEvent,
  useConfirmShareChangeEvent,
  useUnconfirmShareChangeEvent,
  useCancelShareChangeEvent,
  useEntitlementShares,
} from "@/hooks/useShareChangeEvent";
import { queryKeys } from "@/lib/queryKeys";
import {
  PLATFORM_LEVEL_EVENT_TYPES,
  attachEntitlementShares,
  buildEntitlementQueryParams,
  isEntitlementResponseCurrent,
  parseEntitlementSharesInput,
} from "@/lib/shareEventEntitlement";
import { useCreateDividendConfig } from "@/hooks/useDividendConfig";
import { DateRangePicker } from "@/components/ui/date-range-picker";
import type { DateRange } from "react-day-picker";
import PaginationBar from "@/components/shared/PaginationBar";
import LoadingState from "@/components/shared/LoadingState";
import QueryErrorState from "@/components/shared/QueryErrorState";
import ProductFilterSelect from "@/components/shared/ProductFilterSelect";
import { ProductSelection } from "@/components/shared/ProductFilterDialog";
import EmptyState from "@/components/shared/EmptyState";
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
import SearchablePlatformSelect from "@/components/shared/SearchablePlatformSelect";
import SearchableProductSelect from "@/components/shared/SearchableProductSelect";
import { CREATABLE_EVENT_TYPES, EVENT_TYPE_LABELS, EventConfirmDialog } from "@/components/shared/event-confirm-dialog";
import { EventEditDialog } from "@/components/shared/event-edit-dialog";
import { EVENT_STATUS_LABELS, EventDetailDialog } from "@/components/shared/event-detail-dialog";
import NameCodeCell from "@/components/shared/NameCodeCell";
import ProductCell from "@/components/shared/ProductCell";
import DatePairCell from "@/components/shared/DatePairCell";
import { FlowCard, FlowCardHeader, FlowCardKVGrid, FlowCardActions } from "@/components/shared/FlowCard";
import MobileFilterSheet from "@/components/shared/MobileFilterSheet";
import { useDraftFilters } from "@/hooks/useDraftFilters";
import { filterDateRangeError } from "@/lib/draftFilter";
import { buildDuplicateRetryPayload } from "@/lib/dedupeRetry";

interface ShareChangeEventsContentProps {
  /** 链接前缀：桌面 "/portfolio"，移动 "/m/portfolio" */
  basePath: string;
  variant?: "desktop" | "mobile";
  /**
   * #646 三级详情页「事件」按钮预填：来源页经 URL 传入
   * （`?product=<code>&market=<market>[&platform=<code>][&action=create]`）。
   * 只作 useState 初值（一次性），用户进入后可自行改选。
   */
  initialProduct?: ProductSelection;
  initialPlatform?: string;
  /** `action=create` = 录入意图：挂载即打开录入 Dialog 并按上面的参数预填表单 */
  initialAction?: string;
  initialPendingOnly?: boolean;
}

const PLATFORM_LEVEL_TYPES: EventType[] = PLATFORM_LEVEL_EVENT_TYPES;
const ENTITLEMENT_QUERY_FIELDS = [
  "product_code",
  "market",
  "event_type",
  "platform_code",
  "entitlement_date",
] as const;

/** 命中 DUPLICATE_SHARE_EVENT 时暂存原 payload、提交上下文与已有记录标识（#995） */
interface DuplicateShareEventState {
  data: ShareChangeEventCreate;
  forceCover: boolean;
  message: string;
  existingId?: number;
  existingStatus?: string;
  existingEventType?: string;
}

interface ShareChangeEventFilters {
  status: string | undefined;
  eventType: string | undefined;
  products: ProductSelection[] | undefined;
  platform: string | undefined;
  exRange: DateRange | undefined;
}

function createDefaultEventFilters(): ShareChangeEventFilters {
  return {
    status: undefined,
    eventType: undefined,
    products: undefined,
    platform: undefined,
    exRange: undefined,
  };
}

// 状态徽标统一走 Badge variant 语义映射（#127，visual-spec §1.3）；
// 文案单点迁至 event-detail-dialog 的 EVENT_STATUS_LABELS（#754，列表列与详情弹窗共用）

/**
 * 份额变动事件页内容（桌面/移动共用，#276）。
 * 抽离自原 app/portfolio/[code]/share-change-events/page.tsx；
 * 移动端同步继承 #274 的筛选/分页/取消确认能力。
 */
export default function ShareChangeEventsContent({
  basePath,
  variant = "desktop",
  initialProduct,
  initialPlatform,
  initialAction,
  initialPendingOnly = false,
}: ShareChangeEventsContentProps) {
  const params = useParams();
  const code = params.code as string;
  const addToast = useUIStore((state) => state.addToast);

  // #646：预填归一与 TradesContent 同口径——product 是 (code, market) 精确匹配，
  // 缺 market 段宁可不填（空串段会静默匹配不上）；action 只认 create，其它值不开弹窗
  const normalizedInitialProduct = initialProduct?.market ? initialProduct : undefined;
  const createIntent = initialAction === "create";

  // #646：录入意图下挂载即开 Dialog（受控 open）；一次性语义由 page 的 key 重挂载保证
  const [isDialogOpen, setIsDialogOpen] = useState(createIntent);
  const [formData, setFormData] = useState<ShareChangeEventCreate>({
    portfolio_code: code,
    // 默认类型属 PLATFORM_LEVEL_TYPES，平台控件会渲染，来源页平台预填可回显
    event_type: "cash_dividend",
    ex_date: toDateOnly(new Date()),
    entitlement_date: toDateOnly(new Date()),
    platform_code: createIntent ? initialPlatform || "" : "",
    product_code: createIntent ? normalizedInitialProduct?.code ?? "" : "",
    market: createIntent ? normalizedInitialProduct?.market ?? "" : "",
    div_cash: 0,
    reinvest_nav: undefined,
    ratio: 0,
    shares_change: 0,
    cash_change: 0,
    notes: "",
  });
  // #764：每份分红金额的内联校验错误（0/负值），改字段或切换事件类型时清除
  const [divCashError, setDivCashError] = useState<string | null>(null);
  // #999：登记日权益份额（只读参考）手改状态与字段级校验错误
  const [entitlementManual, setEntitlementManual] = useState(false);
  const [entitlementManualInput, setEntitlementManualInput] = useState("");
  const [entitlementSharesError, setEntitlementSharesError] = useState<string | null>(null);
  const queryClient = useQueryClient();

  const resetEntitlementField = () => {
    setEntitlementManual(false);
    setEntitlementManualInput("");
    setEntitlementSharesError(null);
  };

  // 切换查询相关字段时重置手改标记，允许新参数结果重新带出
  const updateCreateForm = (patch: Partial<ShareChangeEventCreate>) => {
    const queryChanged = ENTITLEMENT_QUERY_FIELDS.some(
      (key) => key in patch && formData[key] !== patch[key]
    );
    setFormData({ ...formData, ...patch });
    if (queryChanged) resetEntitlementField();
  };

  // 筛选状态（#274 服务端筛选）：除息日区间默认不带条件、展示全部事件（#346）。
  // #656 L2 S1：URL 的 product/platform 与 trades 页同口径——既喂录入表单初值，
  // 也喂列表筛选；否则同一组参数在两页含义分裂（trades 过滤、事件页不过滤）。
  // 移动端只改草稿，应用后才更新列表（#944 Phase 8.2）。
  const {
    applied: appliedFilters,
    draft: draftFilters,
    isOpen,
    error,
    isValid,
    setApplied,
    setDraft,
    openDraft,
    discardDraft,
    resetDraft,
    resetApplied,
    apply: applyFilters,
  } = useDraftFilters<ShareChangeEventFilters>(
    {
      status: initialPendingOnly ? "pending" : undefined,
      eventType: undefined,
      products: normalizedInitialProduct ? [normalizedInitialProduct] : undefined,
      platform: initialPlatform || undefined,
      exRange: undefined,
    },
    createDefaultEventFilters,
    (draft) => filterDateRangeError(draft.exRange)
  );
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);

  // 查询份额变动事件列表（服务端筛选 + 分页，#274）
  const listParams = {
    portfolio_code: code,
    page,
    page_size: pageSize,
    status: appliedFilters.status,
    event_type: appliedFilters.eventType,
    products: appliedFilters.products?.length
      ? appliedFilters.products.map((p) => `${p.code}|${p.market}`).join(",")
      : undefined,
    platform_code: appliedFilters.platform,
    ex_date_start: appliedFilters.exRange?.from ? toDateOnly(appliedFilters.exRange.from) : undefined,
    ex_date_end: appliedFilters.exRange?.to ? toDateOnly(appliedFilters.exRange.to) : undefined,
  };
  const { data: eventsData, isLoading, isFetching } = useShareChangeEventList(code, listParams);
  const {
    data: portfolio,
    isLoading: portfolioLoading,
    isError: portfolioError,
    error: portfolioErr,
    refetch: refetchPortfolio,
  } = usePortfolio(code);

  // 非默认筛选判定（默认集 = 无任何筛选）：驱动「重置」按钮显隐与空态文案
  const hasNonDefaultFilter =
    appliedFilters.status !== undefined ||
    appliedFilters.eventType !== undefined ||
    appliedFilters.products !== undefined ||
    appliedFilters.platform !== undefined ||
    appliedFilters.exRange !== undefined;
  const activeFilterCount =
    (appliedFilters.status ? 1 : 0) +
    (appliedFilters.eventType ? 1 : 0) +
    (appliedFilters.products?.length ? 1 : 0) +
    (appliedFilters.platform ? 1 : 0) +
    (appliedFilters.exRange !== undefined ? 1 : 0);

  const resetFilters = () => {
    resetApplied();
    setPage(1);
  };
  const updateAppliedFilters = (patch: Partial<ShareChangeEventFilters>) => {
    setApplied(patch);
    setPage(1);
  };

  // 查询平台列表
  const { data: platformsData } = useQuery({
    queryKey: ["platforms"],
    queryFn: () => platformApi.list({ page_size: 100 }),
  });

  // #999：仅新建事件弹窗、必填参数齐备且登记日合法时查询登记日权益份额；
  // query key 纳入全部参数 + AbortSignal，切换参数后旧响应不会覆盖当前表单
  const entitlementParams = useMemo(
    () => buildEntitlementQueryParams(formData, isDialogOpen),
    [formData, isDialogOpen]
  );
  const {
    data: entitlementData,
    isLoading: entitlementLoading,
    isFetching: entitlementFetching,
    isError: entitlementQueryFailed,
    error: entitlementQueryError,
  } = useEntitlementShares(entitlementParams, isDialogOpen && !!entitlementParams);
  const currentEntitlement = isEntitlementResponseCurrent(
    entitlementData,
    entitlementParams
  )
    ? entitlementData
    : undefined;
  const autoEntitlementValue =
    currentEntitlement?.source === "snapshot" &&
    currentEntitlement.entitlement_shares != null
      ? String(currentEntitlement.entitlement_shares)
      : "";
  const entitlementInputValue = entitlementManual
    ? entitlementManualInput
    : autoEntitlementValue;
  const entitlementBusy = entitlementLoading || entitlementFetching;

  const platforms = platformsData?.items || [];

  const events = eventsData?.items || [];
  const total = eventsData?.total ?? 0;

  // #248 确认信息核对弹窗：确认按钮先开弹窗，弹窗内二次点击才发起确认
  const [confirmEventId, setConfirmEventId] = useState<number | null>(null);
  const confirmingEvent = events.find((e) => e.id === confirmEventId && e.status === "pending") ?? null;
  // 行掉出当前列表或已非 pending 时（refetch/他端确认）同步清空 confirmEventId：
  // 被动关闭不触发 onOpenChange，不清 state 行重现时弹窗会自发重开
  useEffect(() => {
    if (confirmEventId !== null && !confirmingEvent) {
      setConfirmEventId(null);
    }
  }, [confirmEventId, confirmingEvent]);
  const platformNameMap = useMemo(
    () => new Map((platformsData?.items ?? []).map((plat) => [plat.code, plat.name])),
    [platformsData?.items]
  );

  // 创建/更新/确认/取消确认/取消走统一 hooks
  const createEvent = useCreateShareChangeEvent(code);
  const confirmEvent = useConfirmShareChangeEvent(code);
  // A13 沉淀：确认成功后按「记住」勾选写 explicit 配置（与配置页同一 POST/审计）。
  const rememberConfig = useCreateDividendConfig();
  const unconfirmEvent = useUnconfirmShareChangeEvent(code);
  const cancelEvent = useCancelShareChangeEvent(code);
  // 编辑入口（#342）：仅 pending 父记录可编辑；顶层持 hook（弹窗关闭时 id=0 不触发）
  const [editingEvent, setEditingEvent] = useState<ShareChangeEvent | null>(null);
  const updateEvent = useUpdateShareChangeEvent(code, editingEvent?.id ?? 0);
  // 取消确认二次确认弹窗（#274；后端保护：SNAPSHOT_DEPENDENCY / CANNOT_UNCONFIRM_CHILD）
  const [unconfirmEventId, setUnconfirmEventId] = useState<number | null>(null);
  // 取消二次确认弹窗（#845，语义对齐同组件取消确认）
  const [cancelEventId, setCancelEventId] = useState<number | null>(null);
  // 查看详情（#754）：按 id 从当前行集派生——确认/取消确认等 mutation 经 invalidate
  // 刷新列表后，打开中的弹窗数据随之新鲜（spec §3.1）；行消失（筛选变化）即关闭
  const [detailEventId, setDetailEventId] = useState<number | null>(null);
  const detailEvent = events.find((e) => e.id === detailEventId) ?? null;
  // 命中 PLATFORM_NOT_COVERED 时暂存待强制提交的数据，由确认框引导 force_cover 重试
  const [forceCoverData, setForceCoverData] = useState<ShareChangeEventCreate | null>(null);
  const [forceCoverMessage, setForceCoverMessage] = useState("");
  // 命中 DUPLICATE_SHARE_EVENT 时暂存待重试数据与已有记录摘要（#995）
  const [duplicateEvent, setDuplicateEvent] = useState<DuplicateShareEventState | null>(null);

  const resetForm = () => {
    setFormData({
      portfolio_code: code,
      event_type: "cash_dividend",
      ex_date: toDateOnly(new Date()),
      entitlement_date: toDateOnly(new Date()),
      platform_code: "",
      product_code: "",
      market: "",
      div_cash: 0,
      reinvest_nav: undefined,
      ratio: 0,
      shares_change: 0,
      cash_change: 0,
      notes: "",
    });
    setDivCashError(null);
    resetEntitlementField();
    queryClient.removeQueries({ queryKey: queryKeys.shareChangeEvents.entitlementRoot });
  };

  const handleCreateDialogOpenChange = (open: boolean) => {
    setIsDialogOpen(open);
    if (!open) resetForm();
  };

  const submitCreate = (data: ShareChangeEventCreate, forceCover = false) => {
    createEvent.mutate(
      { data, forceCover },
      {
        onSuccess: () => {
          setIsDialogOpen(false);
          resetForm();
        },
        onError: (error: unknown) => {
          // 重复事件：弹确认框；重试已带 allow_duplicate 仍撞车则交给 hook 常规 toast
          if (
            !data.allow_duplicate &&
            error instanceof ApiException &&
            error.code === "DUPLICATE_SHARE_EVENT"
          ) {
            const details = error.details ?? {};
            setDuplicateEvent({
              data,
              forceCover,
              message: error.message,
              existingId:
                typeof details.existing_id === "number" ? details.existing_id : undefined,
              existingStatus:
                typeof details.existing_status === "string" ? details.existing_status : undefined,
              existingEventType:
                typeof details.existing_event_type === "string"
                  ? details.existing_event_type
                  : undefined,
            });
            return;
          }
          // 平台覆盖不全：弹确认框引导 force_cover 强制提交
          if (!forceCover && error instanceof ApiException && error.code === "PLATFORM_NOT_COVERED") {
            setForceCoverData(data);
            setForceCoverMessage(error.message);
          }
        },
      }
    );
  };

  const retryDuplicateEvent = () => {
    if (!duplicateEvent) return;
    const payload = buildDuplicateRetryPayload(duplicateEvent.data);
    const { forceCover } = duplicateEvent;
    setDuplicateEvent(null);
    submitCreate(payload, forceCover);
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();

    if (!formData.product_code) {
      addToast({
        type: "error",
        title: "表单校验失败",
        message: "请填写产品代码",
      });
      return;
    }

    if (PLATFORM_LEVEL_TYPES.includes(formData.event_type) && !formData.platform_code) {
      // 与申赎 R1 同口径：自定义平台控件无原生 required，须手动拦截
      addToast({
        type: "error",
        title: "表单校验失败",
        message: "请选择平台",
      });
      return;
    }

    // #999：手填权益份额仅前端校验（有限且 >= 0），非法值字段级拦截、不发送 POST
    if (entitlementManual) {
      const parsed = parseEntitlementSharesInput(entitlementManualInput);
      if (!parsed.ok) {
        setEntitlementSharesError(parsed.error);
        return;
      }
    }

    const isReinvest = formData.event_type === "reinvest_dividend";
    const isDividend = formData.event_type === "cash_dividend" || isReinvest;
    // #764：分红类事件的每份分红金额必须为正（0/负值后端 422 INVALID_PARAM，负值还会算出
    // 负向份额）。表单初值即 0，故用内联错误就地提示，不混入本文件其他校验的 toast 形态。
    // 与紧邻的 reinvest_nav 门禁（走 toast）是**刻意分叉**：div_cash 初值即 0，不就地拦住
    // 就会让每条分红事件都先发一次注定 422 的请求；reinvest_nav 初值为空、只有用户主动填了
    // 非正值才可能违规，toast 足够。编辑弹窗两条都是内联（初值取自既有记录，不存在「初值即
    // 违规」），故那里没有这个分叉，也不打算把这里的 reinvest_nav 改成内联。
    if (isDividend && !((formData.div_cash ?? 0) > 0)) {
      setDivCashError("每份分红金额必须大于 0");
      return;
    }

    // #744：再投资净值可留空（确认时取除息日净值），填写则必须为正
    if (isReinvest && formData.reinvest_nav !== undefined && !(formData.reinvest_nav > 0)) {
      addToast({
        type: "error",
        title: "表单校验失败",
        message: "再投资净值必须大于 0；净值未发布可留空",
      });
      return;
    }

    // #743：份额确认日（份额到账日）须严格晚于除息日，与后端 INVALID_DATE_ORDER 同口径；
    // 交易日校验（INVALID_SHARE_CONFIRM_DATE）交后端，前端无逐日日历可判
    if (
      isReinvest &&
      formData.share_confirm_date &&
      formData.share_confirm_date <= formData.ex_date
    ) {
      addToast({
        type: "error",
        title: "表单校验失败",
        message: "再投资份额确认日必须晚于除息日",
      });
      return;
    }

    // #765：同日登记/除息的现金分红必须携带严格晚于除息日的到账日（后端同口径 422）——
    // 确认需要除息日快照做基数，到账日缺失或同日会互相等待
    if (
      formData.event_type === "cash_dividend" &&
      formData.entitlement_date === formData.ex_date &&
      !(formData.cash_pay_date && formData.cash_pay_date > formData.ex_date)
    ) {
      addToast({
        type: "error",
        title: "表单校验失败",
        message: "同日登记/除息的现金分红，现金到账日必须晚于除息日",
      });
      return;
    }

    // #343 双保险：基金级事件不渲染平台选择器，空串归一为 undefined 再提交
    //（后端 service 同口径归一，此处仅避免无效载荷）
    const basePayload: ShareChangeEventCreate = {
      ...formData,
      platform_code: formData.platform_code || undefined,
      cash_pay_date: formData.event_type === "cash_dividend" ? formData.cash_pay_date : undefined,
      reinvest_nav: isReinvest ? formData.reinvest_nav : undefined,
      // #743：确认日仅红利再投资可设，其他类型后端 422（INVALID_PARAM），不发无效载荷
      share_confirm_date: isReinvest ? formData.share_confirm_date || undefined : undefined,
    };
    // #999：未手改不提交 entitlement_shares（自动带出值仅展示）；手改值才随 POST 提交
    const { payload, error: entitlementError } = attachEntitlementShares(
      basePayload,
      entitlementManual,
      entitlementManualInput
    );
    if (entitlementError) {
      setEntitlementSharesError(entitlementError);
      return;
    }
    setEntitlementSharesError(null);
    submitCreate(payload);
  };

  // 筛选栏控件（visual-spec §9）：顺序 = 除息日区间 → 状态 → 事件类型 → 产品 → 平台；
  // 控件统一 h-9（桌面）/h-10（移动 sheet），「全部 X」用 "all" 哨兵
  const filterControls = (
    values: ShareChangeEventFilters,
    update: (patch: Partial<ShareChangeEventFilters>) => void,
    mobile: boolean,
    onReset?: () => void
  ) => {
    const rangeWidth = mobile ? "h-10 w-full" : "h-9 w-auto min-w-[180px] max-w-[320px]";
    const selectWidth = mobile ? "h-10 w-full" : "h-9 w-[150px]";
    const productSelectWidth = mobile ? "h-10 w-full" : "h-9 w-[220px]";
    return (
      <>
        <DateRangePicker
          value={values.exRange}
          onChange={(r) => update({ exRange: r })}
          label="除息日"
          numberOfMonths={mobile ? 1 : 2}
          className={rangeWidth}
        />
        <Select
          value={values.status ?? "all"}
          onValueChange={(v) => update({ status: v === "all" ? undefined : v })}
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
        <Select
          value={values.eventType ?? "all"}
          onValueChange={(v) => update({ eventType: v === "all" ? undefined : v })}
        >
          <SelectTrigger className={selectWidth}>
            <SelectValue placeholder="全部类型" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部类型</SelectItem>
            {Object.entries(EVENT_TYPE_LABELS).map(([value, label]) => (
              <SelectItem key={value} value={value}>
                {label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <ProductFilterSelect
          variant={mobile ? "mobile" : "desktop"}
          value={values.products ?? []}
          onChange={(selection) => update({ products: selection.length ? selection : undefined })}
          className={productSelectWidth}
        />
        <SearchablePlatformSelect
          platforms={platforms}
          value={values.platform ?? null}
          onChange={(v) => update({ platform: v ?? undefined })}
          specialOptionLabel="全部平台"
          className={selectWidth}
        />
        {!mobile && hasNonDefaultFilter && (
          <Button variant="ghost" size="sm" className="h-9" onClick={onReset}>
            重置
          </Button>
        )}
      </>
    );
  };

  // 表单双列布局窄屏降为单列（移动端控件全宽）
  const formGrid = variant === "mobile" ? "grid grid-cols-1 gap-4" : "grid grid-cols-2 gap-4";

  const isMobile = variant === "mobile";

  // 操作矩阵桌面/移动共用：详情全状态可读（#754）；pending 父记录可编辑/确认/取消（#342/#845）；
  // confirmed 父记录可取消确认（#274），子记录（基金级确认拆出）不展示推进入口。
  const renderEventActions = (event: ShareChangeEvent) => (
    <>
      <RowActionButton
        icon={Info}
        label="详情"
        testId={`event-detail-open-${event.id}`}
        onClick={() => setDetailEventId(event.id)}
      />
      {event.status === "pending" && (
        <>
          {!event.parent_event_id && (
            <RowActionButton icon={Pencil} label="编辑" onClick={() => setEditingEvent(event)} />
          )}
          <RowActionButton icon={CheckCircle} label="确认" onClick={() => setConfirmEventId(event.id)} />
          <RowActionButton
            icon={XCircle}
            label="取消"
            destructive
            onClick={() => setCancelEventId(event.id)}
            disabled={cancelEvent.isPending}
          />
        </>
      )}
      {event.status === "confirmed" && !event.parent_event_id && (
        <RowActionButton
          icon={Undo}
          label="取消确认"
          destructive
          onClick={() => setUnconfirmEventId(event.id)}
        />
      )}
    </>
  );

  // 移动流水卡（#907，visual-spec §8 流水卡解剖）：头行（产品名 + code·市场·平台次行 /
  // 事件类型 chip neutral / 状态 badge）→ kv（份额变化/现金变化，自动计算型 pending `--` #424）
  // → 权益登记/除息日 + 现金到账日（默认除息日次行）→ 操作行。平台级事件无产品时以事件类型为
  // 主行名称、平台（或「全部」）为次行。卡容器与值槽保留桌面 E2E testid（share-event-/event-*）。
  const renderEventCard = (event: ShareChangeEvent) => {
    const hasProduct = !!event.product_code;
    const platformName = event.platform_code ? platformNameMap.get(event.platform_code) : undefined;
    const platformLabel = event.platform_code ? platformName || event.platform_code : "全部";
    const codeText = event.product_code
      ? formatProductCodeLabel(event.display_code, event.product_code, event.market)
      : "";
    const marketName = event.market ? formatMarketName(event.market) : "";
    const typeLabel = EVENT_TYPE_LABELS[event.event_type] || event.event_type;
    const title = hasProduct ? event.product_name || codeText : typeLabel;
    const meta = (hasProduct ? [event.product_name ? codeText : "", marketName, platformLabel] : [platformLabel])
      .filter(Boolean)
      .join(" · ");
    const cashPayDateText = formatDate(
      event.event_type === "cash_dividend" ? event.cash_pay_date ?? event.ex_date : "",
    );
    const showDefaultNote = event.event_type === "cash_dividend" && event.cash_pay_date == null;
    return (
      <FlowCard key={event.id} testId={`share-event-${event.id}`}>
        <FlowCardHeader
          title={title}
          meta={meta || undefined}
          aside={
            <>
              {hasProduct && <Badge variant="neutral">{typeLabel}</Badge>}
              <Badge variant={getStatusBadgeVariant(event.status)}>
                {EVENT_STATUS_LABELS[event.status] || event.status}
              </Badge>
            </>
          }
        />
        <FlowCardKVGrid
          items={[
            { label: "份额变化", value: formatSharesUnit(event.shares_change), testId: "event-shares-change" },
            { label: "现金变化", value: formatCurrency(event.cash_change), testId: "event-cash-change" },
          ]}
        />
        <div>
          <DatePairCell
            topLabel="权益登记日"
            topValue={formatDate(event.entitlement_date)}
            bottomLabel="除息日"
            bottomValue={formatDate(event.ex_date)}
            showLabels
          />
        </div>
        <div className="flex items-baseline justify-between gap-2">
          <span className="text-xs text-muted-foreground">现金到账日</span>
          <div data-testid="event-cash-pay-date" className="text-right">
            <div className="whitespace-nowrap text-sm" title="现金到账日">
              {cashPayDateText}
            </div>
            {showDefaultNote && (
              <div className="whitespace-nowrap text-xs text-muted-foreground">默认除息日</div>
            )}
          </div>
        </div>
        <FlowCardActions>{renderEventActions(event)}</FlowCardActions>
      </FlowCard>
    );
  };

  if (portfolioLoading) return <LoadingState />;
  if (portfolioError) return <QueryErrorState error={portfolioErr} onRetry={refetchPortfolio} />;
  if (!portfolio) return <LoadingState />;

  return (
    <div className={isMobile ? "space-y-4" : "space-y-6"}>
      <PageHeader
        variant={variant}
        crumbs={[
          { href: basePath, label: "组合", ariaLabel: "返回组合列表" },
          { href: `${basePath}/${code}`, label: portfolio.name, ariaLabel: "返回组合详情" },
        ]}
        title="份额变动事件"
        meta={`组合代码: ${code}`}
        actions={
        <Dialog open={isDialogOpen} onOpenChange={handleCreateDialogOpenChange} modal={false}>
          <DialogTrigger asChild>
            <Button>
              <Plus className="mr-2 h-4 w-4" />
              新建事件
            </Button>
          </DialogTrigger>
          {/* 创建框 modal=false（产品/平台可搜索弹层需要）；重复确认框打开期间拦住
              外部关闭，「返回核对」才能真正回到保留输入的创建框（#995，口径同 #994）。 */}
          <DialogContent
            className="max-w-2xl"
            onInteractOutside={(event) => {
              if (duplicateEvent) event.preventDefault();
            }}
          >
            <DialogHeader>
              <DialogTitle>新建份额变动事件</DialogTitle>
              <DialogDescription>
                记录基金分红、拆分、合并等份额变动事件
              </DialogDescription>
            </DialogHeader>
            <form onSubmit={handleSubmit}>
              <div className="space-y-4 py-4">
                <div className={formGrid}>
                  <div className="space-y-2">
                    <Label htmlFor="event_type">事件类型</Label>
                    <Select
                      value={formData.event_type}
                      onValueChange={(value) => {
                        setDivCashError(null);
                        updateCreateForm({
                          event_type: value as EventType,
                          cash_pay_date: undefined,
                          // #743：类型切换清空专属日期，避免切到非再投资类型仍带确认日提交
                          share_confirm_date: undefined,
                        });
                      }}
                    >
                      <SelectTrigger id="event_type">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {CREATABLE_EVENT_TYPES.map((type) => (
                          <SelectItem key={type} value={type}>
                            {EVENT_TYPE_LABELS[type]}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="product_code">产品代码</Label>
                    <SearchableProductSelect
                      id="product_code"
                      value={
                        formData.product_code
                          ? { code: formData.product_code, market: formData.market ?? "" }
                          : null
                      }
                      onChange={(v) =>
                        updateCreateForm({
                          product_code: v?.code ?? "",
                          market: v?.market ?? "",
                        })
                      }
                    />
                  </div>
                </div>

                {/* 平台选择器：仅平台级事件显示 */}
                {PLATFORM_LEVEL_TYPES.includes(formData.event_type) && (
                  <div className="space-y-2">
                    <Label htmlFor="platform_code">平台</Label>
                    <SearchablePlatformSelect
                      platforms={platforms}
                      value={formData.platform_code || null}
                      onChange={(v) => updateCreateForm({ platform_code: v ?? "" })}
                      placeholder="选择平台"
                      id="platform_code"
                    />
                  </div>
                )}

                {/* 日期字段顺序 = 业务时序（#355）：权益登记日先于除息日，与确认弹窗既有顺序一致。
                    后端默认强制 ex_date > entitlement_date；两种例外允许同日——红利再投资填了
                    「份额确认日」（#743，份额改在确认日到账），或现金分红填了严格晚于除息日的
                    「现金到账日」（#765，现金改在到账日入账）。例外未满足仍返回 422 */}
                <div className={formGrid}>
                  <div className="space-y-2">
                    <Label htmlFor="entitlement_date">权益登记日</Label>
                    <DatePicker
                      id="entitlement_date"
                      date={parseDateOnly(formData.entitlement_date)}
                      onSelect={(date) => {
                        updateCreateForm({ entitlement_date: toDateOnly(date) })
                      }}
                    />
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="ex_date">除息日</Label>
                    <DatePicker
                      id="ex_date"
                      date={parseDateOnly(formData.ex_date)}
                      onSelect={(date) => {
                        updateCreateForm({ ex_date: toDateOnly(date) })
                      }}
                    />
                  </div>
                </div>

                {/* #999：登记日权益份额只读参考（仅新建弹窗；查询不阻断其他字段填写） */}
                <div
                  className="space-y-2"
                  aria-busy={entitlementBusy}
                  data-testid="entitlement-shares-field"
                >
                  <div className="flex items-center justify-between gap-2">
                    <Label htmlFor="entitlement_shares">权益份额（登记日快照，录入参考）</Label>
                    {entitlementManual && currentEntitlement && (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-7 px-2 text-xs"
                        data-testid="entitlement-shares-restore"
                        onClick={resetEntitlementField}
                      >
                        恢复快照值
                      </Button>
                    )}
                  </div>
                  <Input
                    id="entitlement_shares"
                    data-testid="entitlement-shares-input"
                    type="text"
                    inputMode="decimal"
                    autoComplete="off"
                    placeholder="自动带出，可手动修改"
                    value={entitlementInputValue}
                    onChange={(e) => {
                      setEntitlementManual(true);
                      setEntitlementManualInput(e.target.value);
                      setEntitlementSharesError(null);
                    }}
                  />
                  {entitlementSharesError && (
                    <p
                      className="text-xs text-destructive"
                      data-testid="entitlement-shares-error"
                    >
                      {entitlementSharesError}
                    </p>
                  )}
                  <div
                    className="space-y-1 text-xs text-muted-foreground"
                    data-testid="entitlement-shares-hint"
                  >
                    {entitlementBusy && (
                      <p
                        className="flex items-center gap-1"
                        data-testid="entitlement-shares-loading"
                      >
                        <Loader2 className="h-3 w-3 animate-spin" />
                        正在查询登记日快照…
                      </p>
                    )}
                    {currentEntitlement?.source === "snapshot" && (
                      <>
                        <p data-testid="entitlement-shares-source">
                          来源：登记日快照（{formatDate(currentEntitlement.as_of ?? currentEntitlement.entitlement_date)}
                          ，{currentEntitlement.position_count} 条持仓行）；确认时以后端按登记日重算为准。
                        </p>
                        {currentEntitlement.entitlement_shares === 0 && (
                          <p data-testid="entitlement-shares-zero">快照存在但当前口径无正份额</p>
                        )}
                      </>
                    )}
                    {currentEntitlement?.source === "missing_snapshot" && (
                      <p data-testid="entitlement-shares-missing">
                        登记日无持仓快照，无法自动带出；请先补快照，或手动填写后核对。手动值仅用于创建暂存，确认时仍按登记日快照重算。
                      </p>
                    )}
                    {currentEntitlement?.source === "position_not_found" && (
                      <p data-testid="entitlement-shares-position-not-found">
                        登记日无该平台持仓，请核对产品、市场、平台；也可手动填写后核对。
                      </p>
                    )}
                    {entitlementManual && currentEntitlement && (
                      <p data-testid="entitlement-shares-manual-note">
                        当前为手动填写值：仅用于创建暂存，确认时仍按登记日快照重算。
                      </p>
                    )}
                    {!currentEntitlement && entitlementQueryFailed && (
                      <p
                        className="text-destructive"
                        data-testid="entitlement-shares-query-error"
                      >
                        权益份额查询失败：
                        {getErrorMessage(entitlementQueryError, "请手动填写后核对")}
                      </p>
                    )}
                    {!currentEntitlement && !entitlementQueryFailed && !entitlementBusy && (
                      <p data-testid="entitlement-shares-idle">
                        选择产品、市场、事件类型、平台及登记日后自动带出（只读参考）
                      </p>
                    )}
                  </div>
                </div>

                {formData.event_type === "cash_dividend" && (
                  <div className="space-y-2" data-testid="cash-pay-date-field">
                    <Label htmlFor="cash_pay_date">
                      现金到账日{formData.entitlement_date === formData.ex_date ? "（必填）" : "（可选）"}
                    </Label>
                    <DatePicker
                      id="cash_pay_date"
                      date={parseDateOnly(formData.cash_pay_date ?? "")}
                      onSelect={(date) => updateCreateForm({ cash_pay_date: date ? toDateOnly(date) : undefined })}
                      placeholder="默认除息日"
                    />
                    <p className="text-xs text-muted-foreground">
                      {formData.entitlement_date === formData.ex_date ? (
                        <>同日登记/除息：到账日必须晚于除息日（#765）。可选非交易日；到账前计入在途，不计可用现金。</>
                      ) : (
                        <>
                          有效到账日：{formatDate(formData.cash_pay_date ?? formData.ex_date)}
                          {formData.cash_pay_date == null && "（默认除息日）"}。可选非交易日，不得早于除息日；到账前计入在途，不计可用现金。
                        </>
                      )}
                    </p>
                  </div>
                )}

                {/* 根据事件类型显示不同字段 */}
                {(formData.event_type === "cash_dividend" || formData.event_type === "reinvest_dividend") && (
                  <>
                    <div className={formGrid}>
                      <div className="space-y-2">
                        <Label htmlFor="div_cash">每份分红金额（元）</Label>
                        <Input
                          id="div_cash"
                          type="number"
                          step="0.0001"
                          value={formData.div_cash}
                          onChange={(e) => {
                            setDivCashError(null);
                            // `|| 0` 使「留空」落到 0 ⇒ 本弹窗产不出后端刻意放行的 NULL 形态：
                            // NULL 只经 CLI（`ir share-event update <ID> --json '{"div_cash":null}'`）
                            // 或分红检测（tushare/akshare，#881）直造进入，口径见 business-constraints 的 #rule-event。
                            // 补录场景不走这个弹窗，故这里不区分「留空」与「0」，两者都由 handleSubmit
                            // 的 #764 门禁一并拦成内联错误。
                            updateCreateForm({ div_cash: parseFloat(e.target.value) || 0 });
                          }}
                        />
                        {divCashError && <p className="text-xs text-destructive">{divCashError}</p>}
                      </div>
                      {formData.event_type === "reinvest_dividend" && (
                        <div className="space-y-2">
                          <Label htmlFor="reinvest_nav">再投资净值</Label>
                          <Input
                            id="reinvest_nav"
                            type="number"
                            step="0.0001"
                            min="0"
                            placeholder="留空则确认时取除息日净值（需先同步）"
                            value={formData.reinvest_nav ?? ""}
                            onChange={(e) =>
                              updateCreateForm({
                                reinvest_nav: e.target.value === "" ? undefined : Number(e.target.value),
                              })
                            }
                          />
                        </div>
                      )}
                    </div>
                  </>
                )}

                {/* 份额确认日：仅红利再投资显示（#743，其他类型后端 422 INVALID_PARAM） */}
                {formData.event_type === "reinvest_dividend" && (
                  <div className="space-y-2" data-testid="share-confirm-date-field">
                    <Label htmlFor="share_confirm_date">再投资份额确认日（可选）</Label>
                    <DatePicker
                      id="share_confirm_date"
                      date={parseDateOnly(formData.share_confirm_date ?? "")}
                      onSelect={(date) => updateCreateForm({ share_confirm_date: date ? toDateOnly(date) : undefined })}
                      placeholder="默认除息日到账"
                    />
                    <p className="text-xs text-muted-foreground">
                      份额到账日：须为交易日且晚于除息日；留空则份额按除息日到账。填写后除息日到确认日之间
                      红利记应收股利（计市值、不计份额），权益登记日也可与除息日同日。
                    </p>
                  </div>
                )}

                {(formData.event_type === "share_split" || formData.event_type === "share_merge" || formData.event_type === "bonus_share") && (
                  <div className="space-y-2">
                    <Label htmlFor="ratio">比例</Label>
                    <Input
                      id="ratio"
                      type="number"
                      step="0.0001"
                      value={formData.ratio}
                      onChange={(e) => updateCreateForm({ ratio: parseFloat(e.target.value) || 0 })}
                      placeholder="如：拆分比例 2.0 表示1份变2份"
                    />
                  </div>
                )}

                {formData.event_type === "forced_adjustment" && (
                  <div className={formGrid}>
                    <div className="space-y-2">
                      <Label htmlFor="shares_change">份额变化</Label>
                      <Input
                        id="shares_change"
                        type="number"
                        step="0.01"
                        value={formData.shares_change}
                        onChange={(e) => updateCreateForm({ shares_change: parseFloat(e.target.value) || 0 })}
                        placeholder="正数增加，负数减少（份额 2 位小数）"
                      />
                    </div>
                    <div className="space-y-2">
                      <Label htmlFor="cash_change">现金变化</Label>
                      <Input
                        id="cash_change"
                        type="number"
                        step="0.01"
                        value={formData.cash_change}
                        onChange={(e) => updateCreateForm({ cash_change: parseFloat(e.target.value) || 0 })}
                        placeholder="正数增加，负数减少"
                      />
                    </div>
                  </div>
                )}

                <div className="space-y-2">
                  <Label htmlFor="notes">备注</Label>
                  <Input
                    id="notes"
                    value={formData.notes}
                    onChange={(e) => updateCreateForm({ notes: e.target.value })}
                    placeholder="可选"
                  />
                </div>
              </div>
              <DialogFooter>
                <Button type="button" variant="outline" onClick={() => handleCreateDialogOpenChange(false)}>
                  取消
                </Button>
                <Button type="submit" disabled={createEvent.isPending}>
                  {createEvent.isPending && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                  创建
                </Button>
              </DialogFooter>
            </form>
          </DialogContent>
        </Dialog>
        }
      />

      <section aria-labelledby="event-records-heading" className="space-y-4 border-t border-foreground/20 pt-4">
        <div>
          <h2 id="event-records-heading" className="text-base font-semibold leading-6">事件列表</h2>
          <p className="text-sm text-muted-foreground">查看和管理份额变动事件</p>
        </div>
        <div data-testid="event-list-card-content">
          {/* 筛选栏（规范 §9）；移动端为草稿筛选 sheet + 激活计数 Badge */}
          {variant === "mobile" ? (
            <div className="mb-3 space-y-2">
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
                open={isOpen}
                onOpenChange={(open) => {
                  if (open) openDraft();
                  else discardDraft();
                }}
                canApply={isValid}
                error={error}
                onReset={resetDraft}
                onApply={() => {
                  if (applyFilters()) setPage(1);
                }}
              >
                <div className="grid grid-cols-1 gap-2">
                  {filterControls(draftFilters, setDraft, true)}
                </div>
              </MobileFilterSheet>
            </div>
          ) : (
            <div className="mb-3 flex flex-wrap items-center gap-2">
              {filterControls(appliedFilters, updateAppliedFilters, false, resetFilters)}
            </div>
          )}
          {isLoading ? (
            <div className="flex items-center justify-center py-8 text-muted-foreground">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
              加载中...
            </div>
          ) : (
            <>
              {/* 规范 §14：筛选/翻页局部刷新保留旧数据，右上角小 spinner 标记更新 */}
              <div className="relative">
                {isFetching && (
                  <Loader2 className="absolute right-2 top-2 z-10 h-4 w-4 animate-spin text-muted-foreground" />
                )}
                {isMobile ? (
                  <div
                    className="space-y-3"
                    aria-busy={isFetching}
                    data-testid="event-card-list"
                  >
                    {events.map((event) => renderEventCard(event))}
                  </div>
                ) : (
                <Table aria-busy={isFetching}>
                  <TableHeader className="lg:bg-background">
                    <TableRow>
                      {/* 纯 CJK 列无拉丁最小宽度，窄表（含空表仅表头）下会被压成一字宽竖排（#355 同族），
                          表头统一 nowrap 后溢出走横向滚动 */}
                      <TableHead className="whitespace-nowrap">事件类型</TableHead>
                      <TableHead className="whitespace-nowrap">产品</TableHead>
                      <TableHead className="whitespace-nowrap">平台</TableHead>
                      <TableHead className="whitespace-nowrap">权益登记/除息日</TableHead>
                      <TableHead className="whitespace-nowrap">现金到账日</TableHead>
                      <TableHead className="number-cell whitespace-nowrap">份额变化</TableHead>
                      <TableHead className="number-cell whitespace-nowrap">现金变化</TableHead>
                      <TableHead className="whitespace-nowrap">状态</TableHead>
                      <TableHead className="whitespace-nowrap">操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {events.map((event) => (
                      <TableRow key={event.id} data-testid={`share-event-${event.id}`}>
                        <TableCell className="whitespace-nowrap">
                          {EVENT_TYPE_LABELS[event.event_type] || event.event_type}
                        </TableCell>
                        <TableCell>
                          {event.product_code ? (
                            <ProductCell
                              code={event.product_code}
                              name={event.product_name}
                              market={event.market}
                              displayCode={event.display_code}
                            />
                          ) : (
                            "--"
                          )}
                        </TableCell>
                        <TableCell>
                          {event.platform_code ? (
                            <NameCodeCell code={event.platform_code} nameMap={platformNameMap} />
                          ) : (
                            "全部"
                          )}
                        </TableCell>
                        <TableCell>
                          {/* 成对日期合并单列（#355）：上行权益登记日、下行除息日，与业务时序一致 */}
                          <DatePairCell
                            topLabel="权益登记日"
                            topValue={formatDate(event.entitlement_date)}
                            bottomLabel="除息日"
                            bottomValue={formatDate(event.ex_date)}
                          />
                        </TableCell>
                        <TableCell data-testid="event-cash-pay-date">
                          <div className="whitespace-nowrap text-sm" title="现金到账日">
                            {formatDate(event.event_type === "cash_dividend" ? event.cash_pay_date ?? event.ex_date : "")}
                          </div>
                          {event.event_type === "cash_dividend" && event.cash_pay_date == null && (
                            <div className="whitespace-nowrap text-xs text-muted-foreground">默认除息日</div>
                          )}
                        </TableCell>
                        <TableCell className="number-cell" data-testid="event-shares-change">
                          {/* #424：自动计算型事件 pending 阶段两列为 NULL（confirm 时才计算
                              落库），NULL 由 formatter 兜底为 `--`，不显示误导性的 0.00；
                              forced_adjustment 的用户直填值在 pending 行照常显示（#460 评审），
                              自动计算型的预览值在确认弹窗内展示 */}
                          {formatSharesUnit(event.shares_change)}
                        </TableCell>
                        <TableCell className="number-cell" data-testid="event-cash-change">
                          {formatCurrency(event.cash_change)}
                        </TableCell>
                        <TableCell>
                          <Badge variant={getStatusBadgeVariant(event.status)}>
                            {EVENT_STATUS_LABELS[event.status] || event.status}
                          </Badge>
                        </TableCell>
                        <TableCell>
                          <div className="flex gap-2">{renderEventActions(event)}</div>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                )}
              </div>
              {/* 空态：默认筛选集下为空 = 暂无记录；非默认筛选下为空 = 引导重置（规范 §8 变体②） */}
              {events.length === 0 &&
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
                  <EmptyState message="暂无份额变动事件" />
                ))}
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
            </>
          )}
        </div>
      </section>

      {/* #248/#424：确认信息核对弹窗（弹窗内拉取 /preview 展示预期变动量），二次确认才发起请求 */}
      <EventConfirmDialog
        open={confirmingEvent !== null}
        onOpenChange={(open) => !open && setConfirmEventId(null)}
        event={confirmingEvent}
        platformNameMap={platformNameMap}
        isConfirming={confirmEvent.isPending}
        onConfirm={(selection, remember) => {
          if (confirmEventId === null) return;
          const ev = confirmingEvent;
          confirmEvent.mutate({ id: confirmEventId, selection }, {
            onSuccess: () => {
              setConfirmEventId(null);
              // A13：确认成功后、用户勾选「记住」才沉淀（独立 mutation，失败不回滚确认，
              // SPEC §7.2）。键=事件键，method=本次所选，effective_from=权益登记日。
              if (remember && selection && ev?.product_code && ev.platform_code && ev.market === "CN_OTC") {
                rememberConfig.mutate({
                  portfolio_code: code,
                  product_code: ev.product_code,
                  market: ev.market,
                  platform_code: ev.platform_code,
                  dividend_method: selection.event_type,
                  effective_from: ev.entitlement_date,
                  // S4 方案 B：沉淀生效日取 max(权益登记日, 业务当日)，消除 default 遮蔽
                  from_confirmation: true,
                });
              }
            },
          });
        }}
      />

      {/* #342：pending 事件编辑弹窗（PUT 直改，字段以 ShareChangeEventUpdate 为准） */}
      <EventEditDialog
        open={editingEvent !== null}
        onOpenChange={(open) => !open && setEditingEvent(null)}
        event={editingEvent}
        platformNameMap={platformNameMap}
        isSaving={updateEvent.isPending}
        onSubmit={(payload) =>
          updateEvent.mutate(payload, { onSuccess: () => setEditingEvent(null) })
        }
      />

      {/* #754：只读详情弹窗（走行数据、零新请求；全状态、父/子记录均可查） */}
      <EventDetailDialog
        open={detailEvent !== null}
        onOpenChange={(open) => !open && setDetailEventId(null)}
        event={detailEvent}
        platformNameMap={platformNameMap}
      />

      {/* DUPLICATE_SHARE_EVENT 重复录入确认（#995） */}
      <AlertDialog open={!!duplicateEvent} onOpenChange={(open) => !open && setDuplicateEvent(null)}>
        <AlertDialogContent data-testid="share-event-duplicate-dialog">
          <AlertDialogHeader>
            <AlertDialogTitle>检测到重复份额事件</AlertDialogTitle>
            <AlertDialogDescription>
              <span className="block">{duplicateEvent?.message}</span>
              {duplicateEvent?.existingId !== undefined && (
                <span className="mt-2 block">
                  已有记录 #{duplicateEvent.existingId}
                  {duplicateEvent.existingEventType
                    ? ` · ${EVENT_TYPE_LABELS[duplicateEvent.existingEventType as EventType] || duplicateEvent.existingEventType}`
                    : ""}
                  {duplicateEvent.existingStatus
                    ? ` · ${EVENT_STATUS_LABELS[duplicateEvent.existingStatus] || duplicateEvent.existingStatus}`
                    : ""}
                </span>
              )}
              {duplicateEvent?.data && (
                <span className="mt-1 block">
                  本次：{duplicateEvent.data.product_code} · 除息日 {duplicateEvent.data.ex_date} · 平台{" "}
                  {duplicateEvent.data.platform_code
                    ? platformNameMap.get(duplicateEvent.data.platform_code) || duplicateEvent.data.platform_code
                    : "—"}
                </span>
              )}
              {duplicateEvent?.existingEventType === "dividend_pending" && (
                <span className="mt-2 block">
                  建议先确认该待确认分红；如确为独立分红，仍要提交。
                </span>
              )}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>返回核对</AlertDialogCancel>
            <AlertDialogAction onClick={retryDuplicateEvent}>仍要提交</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* PLATFORM_NOT_COVERED 强制提交确认 */}
      <AlertDialog open={!!forceCoverData} onOpenChange={(open) => !open && setForceCoverData(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>平台覆盖不完整</AlertDialogTitle>
            <AlertDialogDescription>
              {forceCoverMessage || "平台级事件未覆盖全部有持仓的平台。"}
              确定要忽略此检查强制提交吗？
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            {/* #845：危险操作确认按钮标 solid destructive（visual-spec §14），行为不变 */}
            <AlertDialogAction
              className="bg-destructive-solid text-white hover:bg-destructive-solid/90"
              onClick={() => {
                if (forceCoverData) {
                  submitCreate(forceCoverData, true);
                }
                setForceCoverData(null);
              }}
            >
              强制提交
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* 取消确认二次确认（#274，语义对齐调仓页；后端保护经 getErrorMessage 透传） */}
      <AlertDialog
        open={unconfirmEventId !== null}
        onOpenChange={(open) => !open && setUnconfirmEventId(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>取消确认</AlertDialogTitle>
            <AlertDialogDescription>
              取消确认后事件回退为待确认状态，可重新修改或删除。是否继续？
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            {/* #845：危险操作确认按钮标 solid destructive（visual-spec §14），行为不变 */}
            <AlertDialogAction
              className="bg-destructive-solid text-white hover:bg-destructive-solid/90"
              onClick={() => {
                if (unconfirmEventId !== null) {
                  unconfirmEvent.mutate(unconfirmEventId, {
                    onSuccess: () => setUnconfirmEventId(null),
                  });
                }
              }}
            >
              确认
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* 取消二次确认（#845，语义对齐同组件取消确认；后端保护经 getErrorMessage 透传） */}
      <AlertDialog
        open={cancelEventId !== null}
        onOpenChange={(open) => !open && setCancelEventId(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>取消事件</AlertDialogTitle>
            <AlertDialogDescription>
              取消后该份额变动事件将标记为已取消，不再参与确认。是否继续？
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction
              className="bg-destructive-solid text-white hover:bg-destructive-solid/90"
              onClick={() => {
                if (cancelEventId !== null) {
                  cancelEvent.mutate(cancelEventId, {
                    onSuccess: () => setCancelEventId(null),
                  });
                }
              }}
            >
              确认
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
