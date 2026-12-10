import { test, expect, type Page, type Request, type Locator } from "@playwright/test";
import type { Product } from "../src/types/product";
import { openPopover, settlePopovers } from "./helpers";

// 产品与写端点由 mock 隔离，字典读取真实种子；事务原子性与持久化由后端集成测试
// （tests/integration/test_products_batch_tags.py）覆盖。本文件不做真实建档联调：
// `POST /api/products` 必带上游连通探测，E2E 无隔离数据源，会真实打 tushare/akshare。
const LIST_URL = /\/api\/products(\?|$)/;
const TAGS_URL = /\/api\/products\/batch-tags(\?|$)/;
const DICTIONARY_URL = /\/api\/asset-classifications(\?|$)/;
const DIMENSIONS = ["asset_class", "region", "style", "size", "segment"] as const;
type Dimension = (typeof DIMENSIONS)[number];
type TestProduct = Product & { market: string };

const P1: TestProduct = {
  code: "161017.SZ",
  market: "CN_OTC",
  name: "批量分类LOF",
  display_code: "161017",
  product_type: "LOF",
  hk_sale_code: null,
  confirm_days: 1,
  nav_lag_days: 0,
  is_qdii: false,
  is_active: true,
  data_source: "tushare",
  data_source_status: "success",
  created_at: "2025-01-01T00:00:00",
  asset_class_code: "ASSET_STOCK",
  region_code: "REGION_CN",
  style_code: "STYLE_BALANCED",
  size_code: "SIZE_LARGE",
  segment_code: "SEG_COMPOSITE",
  market_summary: null,
};
// 同机器码、不同市场：不得按 code 去重，也不能把显示码作为请求键。
const P2: TestProduct = { ...P1, market: "CN_EXCHANGE", confirm_days: 0 };
const P3: TestProduct = {
  ...P1, code: "000942.OF", display_code: "000942", name: "分类对照基金", product_type: "OEF",
};
const PRODUCTS = [P1, P2, P3];

const productKey = (product: TestProduct) => ({ code: product.code, market: product.market });
const listBody = (items: TestProduct[]) => ({ items, total: items.length, page: 1, page_size: 20 });
const dialog = (page: Page) => page.getByTestId("batch-tags-dialog");
const isListRequest = (request: Request) => request.method() === "GET" && LIST_URL.test(request.url());
const isTagsRequest = (request: Request) => request.method() === "POST" && TAGS_URL.test(request.url());

function gate() {
  let release!: () => void;
  const promise = new Promise<void>((resolve) => { release = resolve; });
  return { promise, release };
}

function watchPosts(page: Page) {
  const posts: Request[] = [];
  page.on("request", (request) => {
    if (isTagsRequest(request)) posts.push(request);
  });
  return posts;
}

function productRow(page: Page, product: TestProduct) {
  // 桌面行与移动卡片共用复合键属性；DOM 定位也可断言 modal 背后的选中态。
  return page.getByTestId("products-list-card")
    .locator(`[data-code="${product.code}"][data-market="${product.market}"]`);
}

function rowCheckbox(page: Page, product: TestProduct) {
  return productRow(page, product).getByTestId("batch-row-checkbox");
}

async function mockProducts(page: Page, items: () => TestProduct[] = () => PRODUCTS) {
  await page.route(LIST_URL, (route) => {
    expect(route.request().method()).toBe("GET");
    return route.fulfill({ status: 200, json: listBody(items()) });
  });
}

async function gotoProducts(page: Page) {
  await page.goto("/products"); // mobile 由 UA 自动重定向到 /m/products。
  await expect(productRow(page, P1)).toBeVisible();
  await expect(page.getByTestId("products-results")).toHaveAttribute("aria-busy", "false");
  await expect(page.getByTestId("batch-row-checkbox")).toHaveCount(0);
  await expect(page.getByTestId("batch-select-all")).toHaveCount(0);
  await page.getByTestId("batch-mode-trigger").click();
  await expect(page.getByTestId("batch-tags-button")).toBeDisabled();
}

async function openTags(page: Page, products: TestProduct[]) {
  for (const product of products) await rowCheckbox(page, product).check();
  await expect(page.getByTestId("batch-action-bar")).toContainText(`已选 ${products.length} 只`);
  await page.getByTestId("batch-tags-button").click();
  await expect(dialog(page)).toBeVisible();
  return dialog(page);
}

async function pickTag(page: Page, dlg: Locator, dimension: Dimension, label: string) {
  const trigger = dlg.getByTestId(`batch-tags-${dimension}`);
  await expect(trigger).toBeEnabled();
  const listbox = page.getByRole("listbox");
  await openPopover(page, trigger, listbox);
  await listbox.getByRole("option", { name: label, exact: true }).click();
  await settlePopovers(page);
  await expect(trigger).toHaveText(label);
}

async function openPreview(dlg: Locator) {
  const preview = dlg.getByTestId("batch-tags-preview");
  await preview.locator("summary").click();
  await expect(preview).toHaveAttribute("open", "");
  return preview;
}

async function reconnectAfterStale(page: Page, age: number) {
  // 只推进 Date 时钟越过 query staleTime，不睡眠、不访问 React Query 内部实例。
  // 浏览器恢复联网触发真实 refetch；后续以请求 gate/aria-busy 同步。
  await page.clock.setFixedTime(await page.evaluate(() => Date.now()) + age);
  await page.evaluate(() => {
    window.dispatchEvent(new Event("offline"));
    window.dispatchEvent(new Event("online"));
  });
}

test.describe("产品原子批量分类（#942）", () => {
  test.beforeEach(async ({ page }) => {
    // 后注册的精确列表/批量 mock 优先；意外落到逐产品写入或数据源端点也不碰真实库。
    await page.route(/\/api\/products(?:\/|\?|$)/, (route) => route.abort("blockedbyclient"));
  });

  test("默认无勾选入口；五维初始保持不变、同值与恢复保持均不可提交", async ({ page }) => {
    const posts = watchPosts(page);
    await mockProducts(page);
    await gotoProducts(page);
    const dlg = await openTags(page, [P1, P2]);
    const submit = dlg.getByTestId("batch-tags-submit");
    await expect(dlg.getByRole("combobox")).toHaveCount(5);
    for (const dimension of DIMENSIONS) {
      await expect(dlg.getByTestId(`batch-tags-${dimension}`)).toHaveText("保持不变");
    }
    await expect(submit).toBeDisabled();
    await expect(dlg).toContainText("任一产品校验失败，整批不修改");
    const preview = await openPreview(dlg);
    await expect(preview.getByTestId("product-cell-meta")).toHaveCount(2);
    await expect(preview).toContainText("场外");
    await expect(preview).toContainText("场内");
    await expect(preview).not.toContainText(P3.name);

    await pickTag(page, dlg, "style", "平衡");
    await expect(submit).toBeDisabled();
    await pickTag(page, dlg, "style", "成长");
    await expect(submit).toBeEnabled();
    await pickTag(page, dlg, "style", "保持不变");
    await expect(submit).toBeDisabled();
    expect(posts).toHaveLength(0);
  });

  test("仅发指定新值及两个市场的显式复合键；成功显示修改/未变化数量、清选并刷新列表", async ({ page }) => {
    let items = [P1, { ...P2, style_code: "STYLE_GROWTH" }, P3];
    await mockProducts(page, () => items);
    await page.route(TAGS_URL, (route) => {
      items = items.map((product) => product.code === P1.code ? { ...product, style_code: "STYLE_GROWTH" } : product);
      return route.fulfill({
        status: 200,
        json: { updated_count: 1, unchanged_count: 1, message: "批量分类已保存" },
      });
    });
    await gotoProducts(page);
    const dlg = await openTags(page, [P1, P2]);
    await pickTag(page, dlg, "style", "成长");
    const post = page.waitForRequest(isTagsRequest);
    const refresh = page.waitForResponse((response) => isListRequest(response.request()));
    await dlg.getByTestId("batch-tags-submit").click();
    expect((await post).postDataJSON()).toEqual({
      products: [productKey(P1), productKey(P2)],
      tags: { style_code: "STYLE_GROWTH" },
    });
    expect((await refresh).status()).toBe(200);
    await expect(dlg).toHaveCount(0);
    const toast = page.getByTestId("toast-card").filter({ hasText: "分类修改完成" });
    await expect(toast).toContainText("已更新 1 只，未变化 1 只");
    await expect(toast).toContainText("批量分类已保存");
    await expect(page.getByTestId("batch-action-bar")).toContainText("已选 0 只");
    await expect(page.getByTestId("batch-tags-button")).toBeDisabled();
    for (const product of [P1, P2]) {
      await expect(rowCheckbox(page, product)).not.toBeChecked();
      await expect(productRow(page, product).getByTestId("product-classification-chips")).toContainText("成长");
    }
    await expect(productRow(page, P3).getByTestId("product-classification-chips")).toContainText("平衡");
  });

  test("明确清空可选细分只发送 segment_code:null，其余四维保持原值", async ({ page }) => {
    let items = PRODUCTS;
    await mockProducts(page, () => items);
    await page.route(TAGS_URL, (route) => {
      items = [{ ...P1, segment_code: null }, P2, P3];
      return route.fulfill({ status: 200, json: { updated_count: 1, unchanged_count: 0, message: "分类已更新" } });
    });
    await gotoProducts(page);
    const dlg = await openTags(page, [P1]);
    await pickTag(page, dlg, "segment", "清空该维度");
    await expect(dlg.getByTestId("batch-tags-submit")).toBeEnabled();
    const post = page.waitForRequest(isTagsRequest);
    const refresh = page.waitForResponse((response) => isListRequest(response.request()));
    await dlg.getByTestId("batch-tags-submit").click();
    expect((await post).postDataJSON()).toEqual({ products: [productKey(P1)], tags: { segment_code: null } });
    await refresh;
    await expect(dlg).toHaveCount(0);
    const chips = productRow(page, P1).getByTestId("product-classification-chips");
    await expect(chips).not.toContainText("综合");
    for (const label of ["股票", "中国", "平衡", "大盘"]) await expect(chips).toContainText(label);
    await expect(productRow(page, P2).getByTestId("product-classification-chips")).toContainText("综合");

    // 已经为空，再明确清空仍是同值，不得发第二个无效修改。
    await openTags(page, [P1]);
    await pickTag(page, dlg, "segment", "清空该维度");
    await expect(dlg.getByTestId("batch-tags-submit")).toBeDisabled();
  });

  test("跨大类修改由用户显式设置或清空五维，请求不携带其他产品字段", async ({ page }) => {
    let items = PRODUCTS;
    await mockProducts(page, () => items);
    const tags = {
      asset_class_code: "ASSET_BOND", region_code: "REGION_US", style_code: null,
      size_code: null, segment_code: "SEG_BOND_COMPOSITE",
    };
    await page.route(TAGS_URL, (route) => {
      items = [{ ...P1, ...tags }, P2, P3];
      return route.fulfill({ status: 200, json: { updated_count: 1, unchanged_count: 0, message: "分类已更新" } });
    });
    await gotoProducts(page);
    const dlg = await openTags(page, [P1]);
    await pickTag(page, dlg, "asset_class", "债券");
    for (const dimension of ["region", "style", "size", "segment"] as const) {
      await expect(dlg.getByTestId(`batch-tags-${dimension}`)).toHaveText("保持不变");
    }
    await pickTag(page, dlg, "region", "美国");
    await pickTag(page, dlg, "style", "清空该维度");
    await pickTag(page, dlg, "size", "清空该维度");
    await pickTag(page, dlg, "segment", "综合债");
    const post = page.waitForRequest(isTagsRequest);
    await dlg.getByTestId("batch-tags-submit").click();
    expect((await post).postDataJSON()).toEqual({ products: [productKey(P1)], tags });
    await expect(dlg).toHaveCount(0);
    const chips = productRow(page, P1).getByTestId("product-classification-chips");
    await expect(chips).toContainText("综合债");
    await expect(chips).toContainText("美国");
    await expect(chips).not.toContainText("平衡");
    await expect(chips).not.toContainText("大盘");
  });

  test("422 保留分类草稿与两只选中产品，展示后端错误及整批不修改提示", async ({ page }) => {
    await mockProducts(page);
    const message = "所选大类不允许风格维度，请核对分类后重试";
    await page.route(TAGS_URL, (route) => route.fulfill({
      status: 422, json: { detail: { error: "INVALID_PARAM", message } },
    }));
    await gotoProducts(page);
    const dlg = await openTags(page, [P1, P2]);
    await pickTag(page, dlg, "asset_class", "债券");
    const post = page.waitForRequest(isTagsRequest);
    await dlg.getByTestId("batch-tags-submit").click();
    // 切换大类不能偷偷附带 null 来清空未选维度；由服务端合并当前值再校验。
    expect((await post).postDataJSON()).toEqual({
      products: [productKey(P1), productKey(P2)], tags: { asset_class_code: "ASSET_BOND" },
    });
    await expect(dlg.getByTestId("batch-tags-error")).toContainText(message);
    await expect(dlg).toBeVisible();
    await expect(dlg).toContainText("任一产品校验失败，整批不修改");
    await expect(dlg.getByTestId("batch-tags-asset_class")).toHaveText("债券");
    for (const dimension of ["region", "style", "size", "segment"] as const) {
      await expect(dlg.getByTestId(`batch-tags-${dimension}`)).toHaveText("保持不变");
    }
    await expect(dlg.getByTestId("batch-tags-submit")).toBeEnabled();
    const preview = await openPreview(dlg);
    await expect(preview.getByTestId("product-cell-meta")).toHaveCount(2);
    await expect(page.getByTestId("batch-action-bar")).toContainText("已选 2 只");
    for (const product of [P1, P2]) {
      await expect(rowCheckbox(page, product)).toBeChecked();
      await expect(productRow(page, product).getByTestId("product-classification-chips")).toContainText("股票");
    }
    await expect(page.getByTestId("toast-card").filter({ hasText: "分类修改完成" })).toHaveCount(0);
  });

  for (const outcome of ["成功", "失败"] as const) {
    test(`旧会话迟到${outcome}不关闭新弹窗或清新选择；在途禁重复提交且可关闭`, async ({ page }) => {
      const oldGate = gate();
      const newGate = gate();
      const posts = watchPosts(page);
      let items = PRODUCTS;
      let attempts = 0;
      await mockProducts(page, () => items);
      await page.route(TAGS_URL, async (route) => {
        const attempt = ++attempts;
        if (attempt === 1) {
          await oldGate.promise;
          if (outcome === "失败") {
            await route.fulfill({ status: 422, json: { detail: { error: "INVALID_PARAM", message: "旧会话分类校验失败" } } });
            return;
          }
          items = [{ ...P1, style_code: "STYLE_GROWTH" }, P2, P3];
        } else {
          await newGate.promise;
          items = items.map((product) => product.market === P2.market ? { ...product, style_code: "STYLE_VALUE" } : product);
        }
        await route.fulfill({ status: 200, json: { updated_count: 1, unchanged_count: 0, message: "分类已更新" } });
      });
      try {
        await gotoProducts(page);
        const dlg = await openTags(page, [P1]);
        await pickTag(page, dlg, "style", "成长");
        const oldPost = page.waitForRequest(isTagsRequest);
        await dlg.getByTestId("batch-tags-submit").click({ clickCount: 2 });
        const oldRequest = await oldPost;
        expect(oldRequest.postDataJSON()).toEqual({ products: [productKey(P1)], tags: { style_code: "STYLE_GROWTH" } });
        await expect(dlg.getByTestId("batch-tags-submit")).toBeDisabled();
        await expect(dlg.getByTestId("batch-tags-style")).toBeDisabled();
        await expect(dlg.getByRole("button", { name: "取消", exact: true })).toBeEnabled();
        expect(posts).toHaveLength(1);
        await dlg.getByRole("button", { name: "取消", exact: true }).click();
        await expect(dlg).toHaveCount(0);
        await page.getByRole("button", { name: "清空选择", exact: true }).click();

        await openTags(page, [P2]);
        await expect(dlg.getByTestId("batch-tags-style")).toHaveText("保持不变");
        await pickTag(page, dlg, "style", "价值");
        const preview = await openPreview(dlg);
        await expect(preview.getByTestId("product-cell-meta")).toHaveCount(1);
        await expect(preview).toContainText("场内");
        await expect(preview).not.toContainText("场外");
        const oldResponse = page.waitForResponse((response) => response.request() === oldRequest);
        const oldRefresh = outcome === "成功"
          ? page.waitForResponse((response) => isListRequest(response.request()))
          : null;
        oldGate.release();
        const response = await oldResponse;
        expect(response.status()).toBe(outcome === "成功" ? 200 : 422);
        await response.finished();
        if (oldRefresh) {
          await (await oldRefresh).finished();
          await expect(productRow(page, P1).getByTestId("product-classification-chips")).toContainText("成长");
        }
        await expect(page.getByTestId("products-results")).toHaveAttribute("aria-busy", "false");
        await expect(dlg).toBeVisible();
        await expect(dlg.getByTestId("batch-tags-error")).toHaveCount(0);
        await expect(dlg.getByTestId("batch-tags-style")).toHaveText("价值");
        await expect(page.getByTestId("batch-action-bar")).toContainText("已选 1 只");
        await expect(rowCheckbox(page, P2)).toBeChecked();
        await expect(rowCheckbox(page, P1)).not.toBeChecked();
        await expect(page.getByTestId("toast-card").filter({ hasText: "分类修改完成" })).toHaveCount(0);

        // 新会话真实发出第二个 POST 是可观测同步点，不能靠固定 sleep 猜旧回调已结束。
        const newPost = page.waitForRequest(isTagsRequest);
        await dlg.getByTestId("batch-tags-submit").click();
        const newRequest = await newPost;
        expect(newRequest.postDataJSON()).toEqual({ products: [productKey(P2)], tags: { style_code: "STYLE_VALUE" } });
        await expect(dlg).toBeVisible();
        await expect(dlg.getByTestId("batch-tags-error")).toHaveCount(0);
        await expect(dlg.getByTestId("batch-tags-submit")).toBeDisabled();
        expect(posts).toHaveLength(2);
        const newResponse = page.waitForResponse((result) => result.request() === newRequest);
        newGate.release();
        await (await newResponse).finished();
        await expect(dlg).toHaveCount(0);
        await expect(page.getByTestId("batch-action-bar")).toContainText("已选 0 只");
        await expect(productRow(page, P2).getByTestId("product-classification-chips")).toContainText("价值");
        expect(posts).toHaveLength(2);
      } finally {
        oldGate.release();
        newGate.release();
      }
    });
  }

  test("有变更草稿时字典刷新在途/失败均禁提交；重试恢复且不丢草稿", async ({ page }) => {
    const readGate = gate();
    const posts = watchPosts(page);
    let fail = true;
    await mockProducts(page);
    await gotoProducts(page);
    const dlg = await openTags(page, [P1]);
    await pickTag(page, dlg, "style", "成长");
    await expect(dlg.getByTestId("batch-tags-submit")).toBeEnabled();
    await page.route(DICTIONARY_URL, async (route) => {
      if (!fail) return route.continue(); // 恢复时仍读取真实 seed，不复制字典。
      await readGate.promise;
      return route.fulfill({ status: 500, json: { detail: { error: "INTERNAL", message: "模拟分类字典读取失败" } } });
    });
    try {
      const dictionaryRequest = page.waitForRequest((request) => request.method() === "GET" && DICTIONARY_URL.test(request.url()));
      const listRefresh = page.waitForResponse((response) => isListRequest(response.request()));
      await reconnectAfterStale(page, 5 * 60_000 + 1_000);
      await dictionaryRequest;
      await (await listRefresh).finished();
      // 排除列表同步 refetch 的干扰：列表已就绪、非空且草稿确实有变化。
      await expect(page.getByTestId("products-results")).toHaveAttribute("aria-busy", "false");
      await expect(rowCheckbox(page, P1)).toBeChecked();
      await expect(dlg.getByTestId("batch-tags-style")).toHaveText("成长");
      await expect(dlg.getByTestId("batch-tags-submit")).toBeDisabled();
      readGate.release();
      await expect(dlg.getByRole("alert")).toContainText("模拟分类字典读取失败");
      await expect(dlg.getByTestId("batch-tags-submit")).toBeDisabled();
      await expect(dlg.getByTestId("batch-tags-style")).toBeDisabled();
      expect(posts).toHaveLength(0);

      fail = false;
      const retry = page.waitForResponse((response) => DICTIONARY_URL.test(response.url()) && response.request().method() === "GET");
      await dlg.getByRole("button", { name: "重试", exact: true }).click();
      expect((await retry).status()).toBe(200);
      await expect(dlg.getByRole("alert")).toHaveCount(0);
      await expect(dlg.getByTestId("batch-tags-style")).toHaveText("成长");
      await expect(dlg.getByTestId("batch-tags-submit")).toBeEnabled();
      await expect(rowCheckbox(page, P1)).toBeChecked();
      expect(posts).toHaveLength(0);
    } finally {
      readGate.release();
    }
  });

  test("有变更草稿时列表刷新在途/失败均禁提交；关闭后可重试列表", async ({ page }) => {
    const readGate = gate();
    const posts = watchPosts(page);
    let fail = true;
    await mockProducts(page);
    await gotoProducts(page);
    const dlg = await openTags(page, [P1]);
    await pickTag(page, dlg, "style", "成长");
    await expect(dlg.getByTestId("batch-tags-submit")).toBeEnabled();
    await page.route(LIST_URL, async (route) => {
      if (!fail) return route.fallback(); // 回到本文件的列表 mock，不能透传真实产品。
      await readGate.promise;
      return route.fulfill({ status: 500, json: { detail: { error: "INTERNAL", message: "模拟产品列表读取失败" } } });
    });
    try {
      const listRequest = page.waitForRequest(isListRequest);
      // 仅列表过期，5 分钟字典仍有效；锁定 listBusy 而非字典禁提交分支。
      await reconnectAfterStale(page, 31_000);
      await listRequest;
      await expect(page.getByTestId("products-results")).toHaveAttribute("aria-busy", "true");
      await expect(rowCheckbox(page, P1)).toBeDisabled();
      await expect(page.getByTestId("batch-select-all")).toBeDisabled();
      await expect(page.getByTestId("batch-tags-button")).toBeDisabled();
      await expect(dlg.getByTestId("batch-tags-style")).toHaveText("成长");
      await expect(dlg.getByTestId("batch-tags-submit")).toBeDisabled();
      readGate.release();
      const results = page.getByTestId("products-results");
      await expect(results).toContainText("模拟产品列表读取失败");
      await expect(results).not.toContainText("暂无产品");
      await expect(dlg).toContainText("列表正在更新或读取失败，暂不可提交");
      await expect(dlg.getByTestId("batch-tags-submit")).toBeDisabled();
      await expect(page.getByTestId("batch-tags-button")).toBeDisabled();
      expect(posts).toHaveLength(0);

      await dlg.getByRole("button", { name: "取消", exact: true }).click();
      await expect(dlg).toHaveCount(0);
      fail = false;
      const retry = page.waitForResponse((response) => isListRequest(response.request()));
      await results.getByRole("button", { name: "重试", exact: true }).click();
      expect((await retry).status()).toBe(200);
      await expect(results).not.toContainText("模拟产品列表读取失败");
      await expect(rowCheckbox(page, P1)).toBeEnabled();
      expect(posts).toHaveLength(0);
    } finally {
      readGate.release();
    }
  });
});
