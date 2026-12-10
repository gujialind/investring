import { test, expect, type Locator, type Page, type Request } from "@playwright/test";
import { collectPageErrors, openPopover, settlePopovers, openFilterPanelIfMobile, closeFilterPanelIfMobile } from "./helpers";
import type { Product, ProductReturnPeriod } from "../src/types/product";

const PRODUCTS: Product[] = Array.from({ length: 25 }, (_, index) => ({
  code: `R942${String(index).padStart(2, "0")}.OF`,
  market: "CN_OTC",
  name: `区间比较基金${index}`,
  product_type: "OEF",
  display_code: `R942${String(index).padStart(2, "0")}`,
  confirm_days: 1,
  nav_lag_days: 0,
  is_qdii: false,
  is_active: true,
  data_source_status: "success",
  asset_class_code: "ASSET_STOCK",
  region_code: "REGION_CN",
  style_code: "STYLE_BALANCED",
  size_code: "SIZE_LARGE",
  segment_code: "SEG_COMPOSITE",
  market_summary: {
    latest_value: 1.2345,
    latest_value_date: "2026-12-01",
    value_basis: "unit",
    interval_returns: { m3: 24 - index, y1: index - 12, y3: null },
    return_reasons: { m3: null, y1: null, y3: "history_insufficient" },
    return_basis: "accumulated",
    return_as_of: "2026-11-30",
  },
}));

async function mockProducts(page: Page, products = PRODUCTS) {
  await page.route(/\/api\/products(\?|$)/, (route) => {
    if (route.request().method() !== "GET") return route.continue();
    const params = new URL(route.request().url()).searchParams;
    const keyword = params.get("keyword") ?? "";
    const period = (params.get("return_period") ?? "y1") as ProductReturnPeriod;
    const sort = params.get("sort") ?? "created";
    const items = products.filter((product) => product.name.includes(keyword) || product.code.includes(keyword));
    if (sort !== "created") items.sort((a, b) => {
      const av = a.market_summary?.interval_returns[period] ?? null;
      const bv = b.market_summary?.interval_returns[period] ?? null;
      if (av === null && bv !== null) return 1;
      if (bv === null && av !== null) return -1;
      return av === bv ? a.code.localeCompare(b.code) : (av! - bv!) * (sort === "return_desc" ? -1 : 1);
    });
    const pageNumber = Number(params.get("page") ?? 1);
    const pageSize = Number(params.get("page_size") ?? 20);
    return route.fulfill({ status: 200, json: {
      items: items.slice((pageNumber - 1) * pageSize, pageNumber * pageSize),
      total: items.length, page: pageNumber, page_size: pageSize,
    } });
  });
}

function matchesQuery(expected: Record<string, string>) {
  return (request: Request) => {
    const url = new URL(request.url());
    return request.method() === "GET" && url.pathname === "/api/products" &&
      Object.entries(expected).every(([key, value]) => url.searchParams.get(key) === value);
  };
}

function rows(page: Page) {
  return page.getByTestId("products-results").locator("[data-code]");
}

async function pickPeriod(page: Page, label: string) {
  const listbox = page.getByRole("listbox");
  await openPopover(page, page.getByTestId("products-return-period"), listbox);
  await listbox.getByRole("option", { name: label, exact: true }).click();
  await settlePopovers(page);
}

async function pickSort(page: Page, value: string) {
  const option = page.getByTestId(`products-sort-${value}`);
  await openPopover(page, page.getByTestId("products-sort"), option);
  await option.click();
  await expect(option).toHaveCount(0);
  await settlePopovers(page);
}

async function showInfo(page: Page, trigger: Locator, info: Locator) {
  await openPopover(page, trigger, info);
}

test.describe("产品列表单区间表现（#942）", () => {
  test("默认近1年新建优先、五列/双端同字段、批量选择默认隐藏", async ({ page }, testInfo) => {
    const errors = collectPageErrors(page);
    await mockProducts(page);
    const query = page.waitForRequest(matchesQuery({ include_metrics: "true", return_period: "y1", sort: "created", page: "1" }));
    await page.goto("/products");
    await query;
    await expect(rows(page)).toHaveCount(20);
    await expect(rows(page).first()).toHaveAttribute("data-code", "R94200.OF");
    await expect(page.getByTestId("products-search")).toBeVisible();
    await expect(page.getByTestId("batch-row-checkbox")).toHaveCount(0);
    await expect(page.getByTestId("products-return-period")).toContainText("近1年");
    await expect(page.getByTestId("products-sort")).toHaveAttribute("aria-label", "排序方式：新建优先");
    await expect(rows(page).first().getByTestId("product-classification-chips")).toContainText("股票");
    await expect(rows(page).first().getByTestId("product-latest-value")).toContainText("1.2345");
    await expect(rows(page).first().getByTestId("product-interval-return")).toContainText("-12.00%");
    if (testInfo.project.name !== "mobile") {
      await expect(page.getByRole("columnheader")).toHaveCount(5);
      await expect(page.getByRole("columnheader", { name: "最新净值 / 价格" })).toBeVisible();
    }
    await page.getByTestId("batch-mode-trigger").click();
    await expect(page.getByTestId("batch-row-checkbox")).toHaveCount(20);
    await page.getByTestId("batch-mode-trigger").click();
    await expect(page.getByTestId("batch-row-checkbox")).toHaveCount(0);
    expect(errors).toEqual([]);
  });

  test("新建优先换区间保留页码；收益排序换区间保留方向并回首页", async ({ page }) => {
    await mockProducts(page);
    await page.goto("/products");
    await expect(rows(page)).toHaveCount(20);
    await page.getByRole("button", { name: "下一页", exact: true }).click();
    await expect(rows(page).first()).toHaveAttribute("data-code", "R94220.OF");
    const keepPage = page.waitForRequest(matchesQuery({ page: "2", sort: "created", return_period: "m3" }));
    await pickPeriod(page, "近3月");
    await keepPage;
    await expect(rows(page)).toHaveCount(5);
    await expect(rows(page).first()).toHaveAttribute("data-code", "R94220.OF");
    const descending = page.waitForRequest(matchesQuery({ page: "1", sort: "return_desc", return_period: "m3" }));
    await pickSort(page, "return_desc");
    await descending;
    await expect(rows(page).first()).toHaveAttribute("data-code", "R94200.OF");
    await page.getByRole("button", { name: "下一页", exact: true }).click();
    await expect(rows(page)).toHaveCount(5);
    const changeWindow = page.waitForRequest(matchesQuery({ page: "1", sort: "return_desc", return_period: "y1" }));
    await pickPeriod(page, "近1年");
    await changeWindow;
    await expect(rows(page).first()).toHaveAttribute("data-code", "R94224.OF");
    await expect(page.getByTestId("products-sort")).toHaveAttribute("aria-label", "排序方式：收益从高到低");
    await pickSort(page, "return_asc");
    await expect(rows(page).first()).toHaveAttribute("data-code", "R94200.OF");
  });

  test("批量仅限当前页与50只，翻页、区间、排序和退出均清空选择", async ({ page }, testInfo) => {
    await mockProducts(page, Array.from({ length: 125 }, (_, index) => ({
      ...PRODUCTS[0], code: `LIMIT${index}.OF`, display_code: `LIMIT${index}`, name: `选择边界基金${index}`,
    })));
    await page.goto("/products");
    await expect(rows(page)).toHaveCount(20);
    if (testInfo.project.name !== "mobile") {
      const listbox = page.getByRole("listbox");
      await openPopover(page, page.getByRole("combobox").filter({ hasText: "20 条/页" }), listbox);
      await listbox.getByRole("option", { name: "100 条/页", exact: true }).click();
      await settlePopovers(page);
      await expect(rows(page)).toHaveCount(100);
    }
    await page.getByTestId("batch-mode-trigger").click();
    await page.getByTestId("batch-select-all").click();
    const selected = testInfo.project.name === "mobile" ? 20 : 50;
    await expect(page.getByTestId("batch-action-bar")).toContainText(`已选 ${selected} 只`);
    if (selected === 50) {
      await expect(rows(page).nth(50).getByTestId("batch-row-checkbox")).toBeDisabled();
      await expect(rows(page).first().getByTestId("batch-row-checkbox")).toBeEnabled();
    }
    await page.getByRole("button", { name: "下一页", exact: true }).click();
    await expect(page.getByTestId("batch-action-bar")).toContainText("已选 0 只");
    await expect(page.getByTestId("batch-tags-button")).toBeDisabled();
    await rows(page).first().getByTestId("batch-row-checkbox").click();
    await pickPeriod(page, "近3月");
    await expect(page.getByTestId("batch-action-bar")).toContainText("已选 0 只");
    await rows(page).first().getByTestId("batch-row-checkbox").click();
    await pickSort(page, "return_desc");
    await expect(page.getByTestId("batch-action-bar")).toContainText("已选 0 只");
    await rows(page).first().getByTestId("batch-row-checkbox").click();
    await page.getByTestId("batch-mode-trigger").click();
    await expect(page.getByTestId("batch-row-checkbox")).toHaveCount(0);
    await page.getByTestId("batch-mode-trigger").click();
    await expect(page.getByTestId("batch-action-bar")).toContainText("已选 0 只");
  });

  test("零收益不当缺失，行情日期与收益截止日分开，历史不足不替代成成立以来", async ({ page }) => {
    await mockProducts(page, [PRODUCTS[12]]);
    await page.goto("/products");
    const row = rows(page).first();
    await expect(row.getByTestId("product-interval-return")).toHaveText("0.00%");
    await showInfo(page, row.getByTestId("product-latest-value"), page.getByTestId("product-value-info"));
    await expect(page.getByTestId("product-value-info")).toContainText("行情日期：2026-12-01");
    await page.keyboard.press("Escape");
    await showInfo(page, row.getByTestId("product-interval-return"), page.getByTestId("product-return-info"));
    await expect(page.getByTestId("product-return-info")).toContainText("收益截止日：2026-11-30");
    await expect(page.getByTestId("product-return-info")).toContainText("最新行情日：2026-12-01");
    await expect(page.getByTestId("product-return-info")).toContainText("不是严格分红再投资总回报");
    await page.keyboard.press("Escape");
    await pickPeriod(page, "近3年");
    await expect(row.getByTestId("product-interval-return")).toContainText("历史不足");
    await expect(row.getByTestId("product-interval-return")).toContainText("--");
    await showInfo(page, row.getByTestId("product-interval-return"), page.getByTestId("product-return-info"));
    await expect(page.getByTestId("product-return-info")).toContainText("不以成立以来收益替代完整区间");
  });

  test("无行情与系统产品不伪造数值，系统产品保留原有编辑入口", async ({ page }) => {
    await mockProducts(page, [
      { ...PRODUCTS[0], market_summary: { ...PRODUCTS[0].market_summary!, latest_value: null, latest_value_date: null, interval_returns: { m3: null, y1: null, y3: null }, return_reasons: { m3: "missing", y1: "missing", y3: "missing" }, return_basis: null, return_as_of: null } },
      { ...PRODUCTS[1], code: "CASH", market: "", name: "现金类资产", product_type: "CASH", market_summary: null },
    ]);
    await page.goto("/products");
    await expect(rows(page).first().getByTestId("product-interval-return")).toContainText("暂无行情");
    const cash = rows(page).filter({ hasText: "现金类资产" });
    await expect(cash).toContainText("不适用");
    await expect(cash.getByTestId("product-detail-link")).toHaveCount(0);
    await expect(cash.getByTestId("product-latest-value")).toHaveCount(0);
    await openPopover(page, cash.getByRole("button", { name: "更多操作" }), page.getByRole("menu"));
    await expect(page.getByRole("menuitem", { name: "编辑" })).toBeVisible();
  });

  test("常驻搜索即时生效，移动分类筛选仍是草稿应用", async ({ page }, testInfo) => {
    await mockProducts(page);
    await page.goto("/products");
    await expect(rows(page)).toHaveCount(20);
    const search = page.waitForRequest(matchesQuery({ keyword: "基金24", page: "1" }));
    await page.getByTestId("products-search").fill("基金24");
    await search;
    await expect(rows(page)).toHaveCount(1);
    await expect(rows(page).first()).toHaveAttribute("data-code", "R94224.OF");
    let applied = false;
    const premature: Request[] = [];
    page.on("request", (request) => { if (!applied && matchesQuery({ region_code: "REGION_CN" })(request)) premature.push(request); });
    await openFilterPanelIfMobile(page, testInfo);
    const listbox = page.getByRole("listbox");
    const response = testInfo.project.name === "mobile" ? undefined : page.waitForRequest(matchesQuery({ region_code: "REGION_CN" }));
    await openPopover(page, page.getByTestId("products-region-filter"), listbox);
    await listbox.getByRole("option", { name: "中国", exact: true }).click();
    await settlePopovers(page);
    if (testInfo.project.name === "mobile") {
      const request = page.waitForRequest(matchesQuery({ region_code: "REGION_CN" }));
      applied = true;
      await closeFilterPanelIfMobile(page, testInfo);
      await request;
      expect(premature).toHaveLength(0);
    } else await response;
  });

  test("列表读取失败有重试入口，不降级成无行情或空产品", async ({ page }) => {
    let fail = true;
    await page.route(/\/api\/products(\?|$)/, (route) => route.fulfill(fail ? {
      status: 500, json: { detail: { error: "INTERNAL_ERROR", message: "行情摘要读取故障" } },
    } : { status: 200, json: { items: [PRODUCTS[0]], total: 1, page: 1, page_size: 20 } }));
    await page.goto("/products");
    await expect(page.getByTestId("products-results")).toContainText("行情摘要读取故障", { timeout: 15_000 });
    await expect(page.getByTestId("products-results")).not.toContainText("暂无产品");
    await expect(rows(page)).toHaveCount(0);
    fail = false;
    await page.getByTestId("products-results").getByRole("button", { name: "重试" }).click();
    await expect(rows(page)).toHaveCount(1);
  });
});
