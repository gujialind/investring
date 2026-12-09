"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { ArrowUpDown, Building2, Check, ChevronDown, Filter, Loader2, MoreHorizontal, Pencil, Plus, RefreshCw, Search, Tags, Trash2, X } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Sheet, SheetTrigger, SheetClose, SheetContent, SheetHeader, SheetTitle, SheetBody } from "@/components/ui/sheet";
import PageHeader from "@/components/shared/PageHeader";
import ConfirmDialog from "@/components/shared/dialogs/ConfirmDialog";
import BatchDataSourceDialog from "@/components/shared/dialogs/BatchDataSourceDialog";
import BatchProductTagsDialog from "@/components/shared/dialogs/BatchProductTagsDialog";
import ProductFormDialog from "@/components/shared/ProductFormDialog";
import ProductCell from "@/components/shared/ProductCell";
import { PRODUCT_RETURN_PERIODS, ProductClassificationChips, ProductIntervalReturn, ProductLatestValue } from "@/components/shared/ProductListMetrics";
import MobileFilterSheet from "@/components/shared/MobileFilterSheet";
import EmptyState from "@/components/shared/EmptyState";
import QueryErrorState from "@/components/shared/QueryErrorState";
import PaginationBar from "@/components/shared/PaginationBar";
import { useAssetClassifications } from "@/hooks/useAssetClassification";
import { useDraftFilters } from "@/hooks/useDraftFilters";
import { useProductList, useDeleteProduct } from "@/hooks/useProduct";
import { useRunTask, useWatchedTaskExecution } from "@/hooks/useTask";
import { DIMENSION_LABELS, RULE_DIMENSIONS, clearInapplicableDims, getDimensionOptions } from "@/lib/dimensions";
import type { DimensionFilterKey, DimensionFilters } from "@/lib/dimensions";
import { MARKET_OPTIONS } from "@/lib/market";
import { DATA_SOURCE_OPTIONS } from "@/lib/dataSource";
import { cn } from "@/lib/utils";
import { queryKeys } from "@/lib/queryKeys";
import type { ProductListParams } from "@/lib/api";
import type { Product, ProductReturnPeriod, ProductSort } from "@/types/product";

interface ProductsContentProps {
  variant?: "desktop" | "mobile";
  basePath?: "" | "/m";
}

interface ProductFilters {
  market?: string;
  productType?: string;
  confirmDays?: number;
  navLagDays?: number;
  dataSource?: string;
  isQdii?: boolean;
  dimFilters: DimensionFilters;
}

const defaultFilters = (): ProductFilters => ({ dimFilters: {} });
const VIRTUAL_PRODUCT_TYPES = ["CASH", "IN_TRANSIT"];
const PRODUCT_TYPE_OPTIONS = [
  { value: "ETF", label: "ETF" },
  { value: "OEF", label: "开放式基金" },
  { value: "LOF", label: "LOF" },
  { value: "CASH", label: "现金" },
];
const SORT_OPTIONS: { value: ProductSort; label: string }[] = [
  { value: "created", label: "新建优先" },
  { value: "return_desc", label: "收益从高到低" },
  { value: "return_asc", label: "收益从低到高" },
];
const BATCH_MAX = 50;
const EMPTY_SELECTION = new Set<string>();
const rowKey = (product: Product) => `${product.code}|${product.market ?? ""}`;
type Selection = { scope: string; keys: Set<string> };

export default function ProductsContent({ variant = "desktop", basePath = "" }: ProductsContentProps) {
  const isMobile = variant === "mobile";
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [keywordInput, setKeywordInput] = useState("");
  const [keyword, setKeyword] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => setKeyword(keywordInput.trim()), 300);
    return () => clearTimeout(timer);
  }, [keywordInput]);

  const filters = useDraftFilters(defaultFilters(), defaultFilters);
  const { market, productType, confirmDays, navLagDays, dataSource, isQdii, dimFilters } = filters.applied;
  const [moreFilters, setMoreFilters] = useState(false);
  const [returnPeriod, setReturnPeriod] = useState<ProductReturnPeriod>("y1");
  const [sort, setSort] = useState<ProductSort>("created");
  const [sortOpen, setSortOpen] = useState(false);
  const listParams: ProductListParams = {
    page,
    page_size: pageSize,
    keyword: keyword || undefined,
    market,
    product_type: productType,
    confirm_days: confirmDays,
    nav_lag_days: navLagDays,
    data_source: dataSource,
    is_qdii: isQdii,
    asset_class_code: dimFilters.asset_class,
    region_code: dimFilters.region,
    style_code: dimFilters.style,
    size_code: dimFilters.size,
    segment_code: dimFilters.segment,
    include_virtual: true,
    include_metrics: true,
    return_period: returnPeriod,
    sort,
  };
  const { data, isLoading, isFetching, isError, error, refetch } =
    useProductList(listParams);
  const products = isError ? [] : data?.items ?? [];
  const total = data?.total ?? 0;
  const listBusy = isLoading || isFetching || isError || keywordInput.trim() !== keyword;
  const selectionScope = JSON.stringify([listParams, keywordInput]);
  const [batchMode, setBatchMode] = useState(false);
  const [selection, setSelection] = useState<Selection>({ scope: "", keys: new Set() });
  const selectedKeys = selection.scope === selectionScope && batchMode ? selection.keys : EMPTY_SELECTION;
  const selectedProducts = products.filter((product) => selectedKeys.has(rowKey(product)));
  const selectableRows = products.filter((product) => !VIRTUAL_PRODUCT_TYPES.includes(product.product_type));
  const allPageSelected = selectableRows.length > 0 && selectableRows.every((product) => selectedKeys.has(rowKey(product)));
  const [batchOpen, setBatchOpen] = useState(false);
  const [sourceSelection, setSourceSelection] = useState<Selection | null>(null);
  const [tagsSession, setTagsSession] = useState<{ id: number; selection: Selection } | null>(null);
  const tagsSessionId = useRef(0);

  useEffect(() => {
    setSelection({ scope: selectionScope, keys: new Set() });
  }, [selectionScope, batchMode]);

  const clearSelection = () => setSelection({ scope: selectionScope, keys: new Set() });
  const toggleRow = (product: Product) => {
    if (listBusy || !batchMode || VIRTUAL_PRODUCT_TYPES.includes(product.product_type)) return;
    const keys = new Set(selectedKeys);
    const key = rowKey(product);
    if (keys.has(key)) keys.delete(key);
    else if (keys.size < BATCH_MAX) keys.add(key);
    setSelection({ scope: selectionScope, keys });
  };
  const toggleAllPage = () => {
    if (listBusy || !batchMode) return;
    setSelection({ scope: selectionScope, keys: allPageSelected || selectedKeys.size >= BATCH_MAX ? new Set() : new Set(selectableRows.slice(0, BATCH_MAX).map(rowKey)) });
  };
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  useEffect(() => {
    if (data && !isFetching && !isError && page > totalPages) setPage(totalPages);
  }, [data, isFetching, isError, page, totalPages]);

  const dictionary = useAssetClassifications();
  const dictItems = useMemo(() => dictionary.data?.items ?? [], [dictionary.data?.items]);
  const activeFilterCount = [market, productType, confirmDays, navLagDays, dataSource, isQdii, ...Object.values(dimFilters)]
    .filter((value) => value !== undefined).length;
  const hasNonDefaultFilter = activeFilterCount > 0 || keyword !== "" || keywordInput.trim() !== "";
  const resetFilters = () => {
    setKeywordInput("");
    setKeyword("");
    filters.resetApplied();
    setPage(1);
  };

  const deleteProduct = useDeleteProduct();
  const [isDialogOpen, setIsDialogOpen] = useState(false);
  const [editingProduct, setEditingProduct] = useState<Product | null>(null);
  const [pendingDelete, setPendingDelete] = useState<{ code: string; market?: string } | null>(null);
  const [navSyncConfirmOpen, setNavSyncConfirmOpen] = useState(false);
  const runTask = useRunTask();
  const { track: trackExecution, runningCode, watching } = useWatchedTaskExecution();
  const navSyncRunning = runningCode === "nav_sync";
  const queryClient = useQueryClient();
  const wasWatching = useRef(false);
  useEffect(() => {
    if (wasWatching.current && !watching) queryClient.invalidateQueries({ queryKey: queryKeys.products.root });
    wasWatching.current = watching;
  }, [watching, queryClient]);

  const controlFilters = isMobile ? filters.draft : filters.applied;
  const updateFilter = (patch: Partial<ProductFilters>) => {
    if (isMobile) filters.setDraft(patch);
    else {
      filters.setApplied(patch);
      setPage(1);
    }
  };
  const selectWidth = isMobile ? "h-10 w-full" : "h-9 w-[140px]";
  const dimensionControl = (dimension: DimensionFilterKey) => (
    <Select
      key={dimension}
      value={controlFilters.dimFilters[dimension] ?? "all"}
      onValueChange={(value) => updateFilter({
        dimFilters: dimension === "asset_class"
          ? clearInapplicableDims(controlFilters.dimFilters, value === "all" ? undefined : value, dictItems)
          : { ...controlFilters.dimFilters, [dimension]: value === "all" ? undefined : value },
      })}
    >
      <SelectTrigger className={selectWidth} aria-label={`筛选${DIMENSION_LABELS[dimension]}`} data-testid={`products-${dimension}-filter`}>
        <SelectValue placeholder={`全部${DIMENSION_LABELS[dimension]}`} />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value="all">全部{DIMENSION_LABELS[dimension]}</SelectItem>
        {getDimensionOptions(dictItems, dimension, dimension === "asset_class" ? undefined : controlFilters.dimFilters.asset_class).map((item) => (
          <SelectItem key={item.code} value={item.code}>{item.name}</SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
  const filterControls = (
    <>
      {isMobile && <>{dimensionControl("asset_class")}{dimensionControl("region")}</>}
      <Select value={controlFilters.market ?? "all"} onValueChange={(value) => updateFilter({ market: value === "all" ? undefined : value })}>
        <SelectTrigger className={selectWidth} aria-label="筛选市场"><SelectValue placeholder="全部市场" /></SelectTrigger>
        <SelectContent>
          <SelectItem value="all">全部市场</SelectItem>
          {MARKET_OPTIONS.map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}
        </SelectContent>
      </Select>
      <Select value={controlFilters.productType ?? "all"} onValueChange={(value) => updateFilter({ productType: value === "all" ? undefined : value })}>
        <SelectTrigger className={selectWidth} data-testid="products-type-filter" aria-label="筛选类型"><SelectValue placeholder="全部类型" /></SelectTrigger>
        <SelectContent>
          <SelectItem value="all">全部类型</SelectItem>
          {PRODUCT_TYPE_OPTIONS.map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}
        </SelectContent>
      </Select>
      <Select value={controlFilters.confirmDays === undefined ? "all" : String(controlFilters.confirmDays)} onValueChange={(value) => updateFilter({ confirmDays: value === "all" ? undefined : Number(value) })}>
        <SelectTrigger className={selectWidth} aria-label="筛选确认天数"><SelectValue placeholder="确认天数" /></SelectTrigger>
        <SelectContent>
          <SelectItem value="all">全部确认天数</SelectItem>
          {[0, 1, 2].map((value) => <SelectItem key={value} value={String(value)}>{value} 天</SelectItem>)}
        </SelectContent>
      </Select>
      <Select value={controlFilters.navLagDays === undefined ? "all" : String(controlFilters.navLagDays)} onValueChange={(value) => updateFilter({ navLagDays: value === "all" ? undefined : Number(value) })}>
        <SelectTrigger className={selectWidth} aria-label="筛选估值滞后"><SelectValue placeholder="估值滞后" /></SelectTrigger>
        <SelectContent>
          <SelectItem value="all">全部估值滞后</SelectItem>
          <SelectItem value="0">T</SelectItem><SelectItem value="1">T-1</SelectItem>
        </SelectContent>
      </Select>
      <Select value={controlFilters.dataSource ?? "all"} onValueChange={(value) => updateFilter({ dataSource: value === "all" ? undefined : value })}>
        <SelectTrigger className={selectWidth} aria-label="筛选数据源"><SelectValue placeholder="数据源" /></SelectTrigger>
        <SelectContent>
          <SelectItem value="all">全部数据源</SelectItem>
          {DATA_SOURCE_OPTIONS.map((value) => <SelectItem key={value} value={value}>{value}</SelectItem>)}
        </SelectContent>
      </Select>
      <Select value={controlFilters.isQdii === undefined ? "all" : String(controlFilters.isQdii)} onValueChange={(value) => updateFilter({ isQdii: value === "all" ? undefined : value === "true" })}>
        <SelectTrigger className={selectWidth} aria-label="筛选QDII"><SelectValue placeholder="QDII" /></SelectTrigger>
        <SelectContent><SelectItem value="all">全部 QDII</SelectItem><SelectItem value="true">是 QDII</SelectItem><SelectItem value="false">非 QDII</SelectItem></SelectContent>
      </Select>
      {RULE_DIMENSIONS.filter((dimension) => dimension !== "region").map(dimensionControl)}
    </>
  );

  const changeSort = (value: ProductSort) => {
    setSort(value);
    setPage(1);
    setSortOpen(false);
  };
  const sortLabel = SORT_OPTIONS.find((option) => option.value === sort)?.label;
  const periodLabel = PRODUCT_RETURN_PERIODS.find((option) => option.value === returnPeriod)?.label;
  const periodControl = (
    <Select value={returnPeriod} onValueChange={(value: ProductReturnPeriod) => {
      setReturnPeriod(value);
      if (sort !== "created") setPage(1);
    }}>
      <SelectTrigger className={isMobile ? "h-10 w-20 shrink-0 px-2" : "h-9 w-24 border-0 px-1 shadow-none"} data-testid="products-return-period" aria-label="收益区间">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>{PRODUCT_RETURN_PERIODS.map((option) => <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>)}</SelectContent>
    </Select>
  );
  const sortControl = isMobile ? (
    <Sheet open={sortOpen} onOpenChange={setSortOpen}>
      <SheetTrigger asChild>
        <Button variant="outline" className="h-10 min-w-0 flex-1 gap-1 px-2" data-testid="products-sort" aria-label={`排序方式：${sortLabel}`}>
          <span className="min-w-0 flex-1 truncate text-left">{sortLabel}</span><ChevronDown className="h-4 w-4 shrink-0" />
        </Button>
      </SheetTrigger>
      <SheetContent aria-describedby={undefined} data-testid="products-sort-sheet">
        <SheetHeader><SheetTitle>排序方式</SheetTitle><SheetClose asChild><Button variant="ghost" size="icon" className="h-11 w-11" aria-label="关闭"><X className="h-4 w-4" /></Button></SheetClose></SheetHeader>
        <SheetBody>
          <div role="radiogroup" aria-label="排序方式" className="space-y-1">
            {SORT_OPTIONS.map((option) => (
              <Button key={option.value} variant="ghost" className={cn("h-12 w-full justify-between px-2", sort === option.value && "bg-muted text-primary")} role="radio" aria-checked={sort === option.value} data-testid={`products-sort-${option.value}`} onClick={() => changeSort(option.value)}>
                {option.label}{sort === option.value && <Check className="h-4 w-4" />}
              </Button>
            ))}
          </div>
          <p className="mt-3 border-t pt-3 text-xs leading-4.5 text-muted-foreground">切换区间保留排序方向。<br />按收益排序时，无收益数据产品排在最后。</p>
        </SheetBody>
      </SheetContent>
    </Sheet>
  ) : (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="sm" className="h-8 w-8 p-0" data-testid="products-sort" title="排序方式" aria-label={`排序方式：${sortLabel}`}>
          <ArrowUpDown className={cn("h-4 w-4", sort !== "created" && "text-primary")} />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {SORT_OPTIONS.map((option) => (
          <DropdownMenuItem key={option.value} role="menuitemradio" aria-checked={sort === option.value} data-testid={`products-sort-${option.value}`} onSelect={() => changeSort(option.value)} className="justify-between gap-3">
            {option.label}{sort === option.value && <Check className="h-4 w-4" />}
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <p className="max-w-60 px-2 py-1.5 text-xs leading-4.5 text-muted-foreground">切换区间保留排序方向；仅收益排序时，无收益数据排在最后。</p>
      </DropdownMenuContent>
    </DropdownMenu>
  );
  const batchTrigger = (
    <Button variant="outline" size="sm" className={isMobile ? "h-10 shrink-0 px-2 text-xs" : "ml-auto h-9"} data-testid="batch-mode-trigger" aria-pressed={batchMode} onClick={() => { clearSelection(); setBatchMode(!batchMode); }}>
      {batchMode ? "退出批量" : "批量修改"}
    </Button>
  );
  const selectAll = (
    <Checkbox checked={allPageSelected ? true : selectedProducts.length > 0 ? "indeterminate" : false} onCheckedChange={toggleAllPage} disabled={listBusy || selectableRows.length === 0} aria-label="全选当前页可切换产品" data-testid="batch-select-all" />
  );
  const rowCheckbox = (product: Product) => (
    <Checkbox
      checked={selectedKeys.has(rowKey(product))}
      onCheckedChange={() => toggleRow(product)}
      disabled={VIRTUAL_PRODUCT_TYPES.includes(product.product_type) || listBusy || (!selectedKeys.has(rowKey(product)) && selectedKeys.size >= BATCH_MAX)}
      title={VIRTUAL_PRODUCT_TYPES.includes(product.product_type) ? "系统虚拟产品不参与批量修改" : undefined}
      aria-label={`选择 ${product.code} 批量修改`}
      data-testid="batch-row-checkbox"
    />
  );
  const productIdentity = (product: Product) => {
    const identity = <ProductCell code={product.code} name={product.name} market={product.market} displayCode={product.display_code} inactive={!product.is_active} />;
    return VIRTUAL_PRODUCT_TYPES.includes(product.product_type) ? identity : (
      <Link href={`${basePath}/products/${encodeURIComponent(product.code)}?market=${encodeURIComponent(product.market ?? "")}`} className="hover:text-primary" data-testid="product-detail-link">{identity}</Link>
    );
  };
  const rowMenu = (product: Product) => (
    <DropdownMenu>
      <DropdownMenuTrigger asChild><Button variant="ghost" size="sm" className="h-8 w-8 p-0" title="更多操作" aria-label="更多操作"><MoreHorizontal className="h-4 w-4" /></Button></DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem onClick={() => { setEditingProduct(product); setIsDialogOpen(true); }}><Pencil className="mr-2 h-4 w-4" />编辑</DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem className="text-destructive focus:text-destructive" onClick={() => setPendingDelete({ code: product.code, market: product.market })} disabled={deleteProduct.isPending}><Trash2 className="mr-2 h-4 w-4" />删除</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );

  return (
    <div className={cn("mx-auto w-full max-w-[1120px]", isMobile ? "space-y-4" : "space-y-6")}>
      <PageHeader
        variant={variant}
        title="产品管理"
        meta={isMobile ? undefined : "查找产品、比较表现与维护分类"}
        actions={
          <>
            {isMobile ? (
              <Sheet>
                <SheetTrigger asChild><Button variant="ghost" size="icon" className="h-11 w-11" data-testid="products-more-trigger" aria-label="页面更多操作"><MoreHorizontal className="h-4 w-4" /></Button></SheetTrigger>
                <SheetContent>
                  <SheetHeader><SheetTitle>更多操作</SheetTitle><SheetClose asChild><Button variant="ghost" size="icon" className="h-11 w-11" aria-label="关闭"><X className="h-4 w-4" /></Button></SheetClose></SheetHeader>
                  <SheetBody>
                    <Link href={`${basePath}/platforms`} className="flex h-11 items-center gap-2 text-sm"><Building2 className="h-4 w-4 text-muted-foreground" />平台管理</Link>
                    <Link href={`${basePath}/asset-classifications`} className="flex h-11 items-center gap-2 text-sm"><Tags className="h-4 w-4 text-muted-foreground" />资产分类管理</Link>
                    <SheetClose asChild><Button variant="ghost" className="h-11 w-full justify-start px-0" data-testid="batch-nav-sync" onClick={() => setNavSyncConfirmOpen(true)} disabled={runTask.isPending || navSyncRunning}>{navSyncRunning ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <RefreshCw className="mr-2 h-4 w-4 text-muted-foreground" />}批量净值同步</Button></SheetClose>
                  </SheetBody>
                </SheetContent>
              </Sheet>
            ) : (
              <>
                <Button asChild variant="ghost" className="text-muted-foreground"><Link href={`${basePath}/platforms`}><Building2 className="mr-2 h-4 w-4" />平台管理</Link></Button>
                <Button asChild variant="ghost" className="text-muted-foreground"><Link href={`${basePath}/asset-classifications`}><Tags className="mr-2 h-4 w-4" />资产分类管理</Link></Button>
                <Button variant="outline" data-testid="batch-nav-sync" onClick={() => setNavSyncConfirmOpen(true)} disabled={runTask.isPending || navSyncRunning}>{navSyncRunning ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <RefreshCw className="mr-2 h-4 w-4" />}批量净值同步</Button>
              </>
            )}
            <ProductFormDialog open={isDialogOpen} onOpenChange={setIsDialogOpen} editingProduct={editingProduct} trigger={<Button size={isMobile ? "sm" : "default"} onClick={() => setEditingProduct(null)}><Plus className="mr-2 h-4 w-4" />添加产品</Button>} />
          </>
        }
      />

      <Card data-testid="products-list-card" className={isMobile ? "border-0 bg-transparent" : undefined}>
        <CardContent className={isMobile ? "space-y-3 p-0" : "space-y-3 p-6"}>
          <div className="flex flex-wrap items-center gap-2">
            <div className={cn("relative", isMobile ? "min-w-0 flex-1" : "w-[260px]")}>
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <Input value={keywordInput} onChange={(event) => { setKeywordInput(event.target.value); setPage(1); }} placeholder="搜索产品代码/名称" aria-label="搜索产品代码/名称" data-testid="products-search" className={cn("bg-card pl-9", isMobile ? "h-11" : "h-9")} />
            </div>
            {isMobile ? (
              <MobileFilterSheet
                open={filters.isOpen}
                onOpenChange={(open) => open ? filters.openDraft() : filters.discardDraft()}
                trigger={<Button variant="outline" className="h-11 px-3" data-testid="products-filter-trigger"><Filter className="mr-2 h-4 w-4" />筛选{activeFilterCount > 0 && <Badge variant="default" className="ml-2">{activeFilterCount}</Badge>}</Button>}
                canApply={filters.isValid}
                error={filters.error}
                onReset={filters.resetDraft}
                onApply={() => { if (filters.apply()) setPage(1); }}
              ><div className="grid grid-cols-1 gap-3">{filterControls}</div></MobileFilterSheet>
            ) : (
              <>
                {dimensionControl("asset_class")}{dimensionControl("region")}
                <Button variant="outline" size="sm" className="h-9" data-testid="products-filter-trigger" aria-expanded={moreFilters} onClick={() => setMoreFilters(!moreFilters)}><Filter className="mr-2 h-4 w-4" />更多筛选{activeFilterCount > 0 && <Badge variant="default" className="ml-2">{activeFilterCount}</Badge>}</Button>
                {batchTrigger}
              </>
            )}
          </div>
          {!isMobile && moreFilters && <div className="flex flex-wrap gap-2" data-testid="products-more-filters">{filterControls}</div>}
          {isMobile && <div className="flex items-center gap-2">{periodControl}{sortControl}{batchTrigger}</div>}
          <div className="flex min-h-6 items-center justify-between gap-2 text-xs text-muted-foreground">
            <div className="flex items-center gap-3"><span>{isError ? "产品读取失败" : data ? `${total} 只产品` : "正在读取产品"}</span>{hasNonDefaultFilter && <Button variant="ghost" size="sm" className="h-8 px-2 text-xs" onClick={resetFilters}>重置筛选</Button>}</div>
            {!isMobile && <span className="flex items-center gap-1"><ArrowUpDown className="h-3.5 w-3.5" />{sortLabel}</span>}
          </div>
          {dictionary.isError && <QueryErrorState error={dictionary.error} onRetry={dictionary.refetch} className="py-3" />}
          {batchMode && (
            <div className="flex flex-wrap items-center gap-2 rounded-md border bg-muted/40 px-3 py-2" data-testid="batch-action-bar">
              {isMobile && <label className="flex items-center gap-2 text-xs">{selectAll}本页全选</label>}
              <span className="text-sm">已选 {selectedProducts.length} 只{selectedKeys.size >= BATCH_MAX ? "（已达上限 50）" : ""}</span>
              <Button size="sm" variant="outline" disabled={listBusy || selectedProducts.length === 0} data-testid="batch-tags-button" onClick={() => setTagsSession({ id: ++tagsSessionId.current, selection })}>修改分类</Button>
              <Button size="sm" variant="outline" disabled={listBusy || selectedProducts.length === 0} data-testid="batch-switch-button" onClick={() => { setSourceSelection(selection); setBatchOpen(true); }}>批量修改数据源</Button>
              <Button size="sm" variant="ghost" onClick={clearSelection}>清空选择</Button>
              <p className="w-full text-xs text-muted-foreground">仅当前页，最多 50 只；系统虚拟产品不参与批量修改。</p>
            </div>
          )}
          <div className="relative" aria-busy={isFetching} data-testid="products-results">
            {isFetching && !isLoading && <Loader2 role="status" aria-label="更新中" className="absolute right-2 top-2 z-10 h-4 w-4 animate-spin text-muted-foreground" />}
            {isMobile ? (
              <div className="space-y-3" data-testid="products-card-list">
                {products.map((product) => (
                  <div key={rowKey(product)} className="space-y-2 rounded-lg border bg-card p-3" data-testid="product-card" data-code={product.code} data-market={product.market ?? ""}>
                    <div className="flex items-start gap-2">{batchMode && rowCheckbox(product)}<div className="min-w-0 flex-1" data-testid="product-name-cell">{productIdentity(product)}</div>{rowMenu(product)}</div>
                    <ProductClassificationChips product={product} items={dictItems} />
                    {VIRTUAL_PRODUCT_TYPES.includes(product.product_type) ? <p className="text-xs text-muted-foreground">系统虚拟产品，不适用行情与区间收益。</p> : (
                      <div className="grid grid-cols-2 gap-3 pt-1">
                        <div><span className="block text-xs text-muted-foreground">{product.market_summary?.value_basis === "price" ? "最新收盘价" : "最新净值"}</span><ProductLatestValue product={product} mobile /></div>
                        <div className="text-right"><span className="block text-xs text-muted-foreground">{periodLabel}</span><ProductIntervalReturn product={product} period={returnPeriod} mobile /></div>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <Table className="min-w-[760px] table-fixed [&_th]:px-2 [&_th]:font-normal [&_td]:px-2">
                <colgroup>{batchMode && <col className="w-8" />}<col /><col className="w-[26%]" /><col className="w-36" /><col className="w-36" /><col className="w-12" /></colgroup>
                <TableHeader><TableRow>
                  {batchMode && <TableHead>{selectAll}</TableHead>}
                  <TableHead>产品名称</TableHead><TableHead>分类</TableHead><TableHead className="number-cell">最新净值 / 价格</TableHead>
                  <TableHead className="number-cell" aria-sort={sort === "created" ? "none" : sort === "return_desc" ? "descending" : "ascending"}><div className="flex items-center justify-end">{periodControl}{sortControl}</div></TableHead>
                  <TableHead className="whitespace-nowrap text-right">操作</TableHead>
                </TableRow></TableHeader>
                <TableBody>{products.map((product) => (
                  <TableRow key={rowKey(product)} data-code={product.code} data-market={product.market ?? ""}>
                    {batchMode && <TableCell>{rowCheckbox(product)}</TableCell>}
                    <TableCell data-testid="product-name-cell">{productIdentity(product)}</TableCell>
                    <TableCell><ProductClassificationChips product={product} items={dictItems} /></TableCell>
                    <TableCell className="number-cell"><ProductLatestValue product={product} /></TableCell>
                    <TableCell className="number-cell"><ProductIntervalReturn product={product} period={returnPeriod} /></TableCell>
                    <TableCell className="text-right">{rowMenu(product)}</TableCell>
                  </TableRow>
                ))}</TableBody>
              </Table>
            )}
            {isLoading ? <div className="flex items-center justify-center gap-2 py-8 text-sm text-muted-foreground"><Loader2 className="h-5 w-5 animate-spin" />正在加载产品</div> : isError ? (
              <QueryErrorState error={error} onRetry={refetch} />
            ) : products.length === 0 && (hasNonDefaultFilter ? (
              <EmptyState message="无符合筛选条件的记录" action={<Button variant="ghost" size="sm" onClick={resetFilters}>重置筛选</Button>} />
            ) : <EmptyState message="暂无产品" />)}
          </div>
          <PaginationBar page={page} pageSize={pageSize} total={total} variant={variant} onPageChange={setPage} onPageSizeChange={(size) => { setPageSize(size); setPage(1); }} />
        </CardContent>
      </Card>
      <p className="text-xs leading-4.5 text-muted-foreground">区间收益非年化；按各产品有效数据计算，点击数值查看完整日期与口径。当前比值并非严格分红再投资总回报。</p>
      <ConfirmDialog open={!!pendingDelete} onOpenChange={(open) => !open && setPendingDelete(null)} title="删除产品" description="确定要删除该产品吗？已被持仓或交易引用的产品无法删除。" confirmText="删除" onConfirm={() => { if (pendingDelete) deleteProduct.mutate(pendingDelete); setPendingDelete(null); }} />
      <ConfirmDialog open={navSyncConfirmOpen} onOpenChange={setNavSyncConfirmOpen} title="批量净值同步" description="将同步全部产品净值，耗时数十秒到数分钟，期间不可取消。确定继续吗？" confirmText="开始同步" onConfirm={() => { setNavSyncConfirmOpen(false); runTask.mutate("nav_sync", { onSuccess: (accepted) => trackExecution("nav_sync", accepted.execution_id) }); }} />
      <BatchDataSourceDialog open={batchOpen} onOpenChange={setBatchOpen} products={selectedProducts} listBusy={listBusy || !batchMode || sourceSelection !== selection} onFinished={() => setSelection((current) => current === sourceSelection ? { scope: current.scope, keys: new Set() } : current)} />
      {tagsSession && (
        <BatchProductTagsDialog key={tagsSession.id} products={selectedProducts} listBusy={listBusy || !batchMode || tagsSession.selection !== selection || selection.scope !== selectionScope} onClose={() => setTagsSession(null)} onFinished={() => setSelection((current) => current === tagsSession.selection ? { scope: current.scope, keys: new Set() } : current)} />
      )}
    </div>
  );
}
