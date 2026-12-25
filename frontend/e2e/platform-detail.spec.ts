import { test, expect, type Locator, type Page } from "@playwright/test";
import {
  E2E_ACTIVE,
  gotoPortfolioDetail,
  isolatedPortfolioCode,
  openPopover,
  authHeaders,
  dialogByTitle,
  pickCalendarDay,
  platformTrigger,
  productTrigger,
  toISODate,
  openAppAndAuth,
  mockNavHistoryStress,
  expectNavHistoryGeometry,
  expectNavHistoryHScroll,
  measureNavDetailLayout,
  expectNavDetailColumns,
  expectTopNavDetailLayout,
  expectMobilePageInsets, expectDetailReadingLayout,
  expectProductDetailIdentity,
  expectFullNameReadable,
  expectProductHeaderCollapsed,
  scrollWindowTo,
  captureNavCardThemes,
  expectNavCurveGeometry,
  expectNavRangeLayout,
} from "./helpers";

/**
 * #595 步骤④ 平台详情页（M4/D4）+ 平台-产品详情页（M5/D5），双端共享组件。
 *
 * 数据说明（种子契约，backend/tests/seed_base.py / seed_e2e.py）：
 * - E2E_ACTIVE：单平台 HBZQ（华宝证券）持有 510300.SH 15,000 份 + 现金余额 ¥40,000。
 *   连续 2 日快照（D2=4.0000 / D3=4.2000）→ 产品市值 ¥63,000.00，平台总市值 ¥103,000.00。
 *   交易：confirmed 买入 15,000@4.0（¥60,000）+ pending 买入 2,000@4.1（¥8,200）+ 配对 CASH 腿。
 *   平台级交易列表经 groupTradeRows 结对展示（CASH 腿折叠为子行），2 对 + 1 孤儿 = 3 行。
 * - 多平台形态当前种子不可达（seed_e2e_active 只写 HBZQ），allPlatformsCard 与
 *   「当前平台行不可点」分支在 API 层由后端 test_holding_aggregation.py HAGG_D 覆盖。
 *   需要「组合级 ≠ 平台级」的形态只能自建：见下方 Blocker 1 用例的 MYCF 负向断言
 *   （#654 L2 A）。因此**没有任何基于 E2E_ACTIVE 的断言能区分两个在途粒度**。
 * - 断言为可见性与关系式，不硬绑定快照日期；两端共用组件，mobile project 同跑。
 */

const PLATFORM_PATH = `/portfolio/${E2E_ACTIVE}/platforms/HBZQ`;
const PLATFORM_PRODUCT_PATH = `/portfolio/${E2E_ACTIVE}/platforms/HBZQ/products/510300.SH?market=CN_EXCHANGE`;
const CASH_PRODUCT_PATH = `/portfolio/${E2E_ACTIVE}/platforms/HBZQ/products/CASH?market=`;

/**
 * 拉交易日历中 ≤ 今天的全部日历行（升序，#468 口径：交易日经 /api/trading-calendar
 * 取，不写死、不假设周末）。Blocker 1 回归、更新可用现金写入日锚定与非交易日拦截共用。
 * 日期口径用 **本地** `toISODate`（与组件侧 `toDateOnly()` 同一时钟，#640 U-2）。
 */
async function calendarRowsUptoToday(
  page: Page,
): Promise<{ calendar_date: string; is_open: boolean }[]> {
  const today = toISODate(new Date());
  const year = Number(today.slice(0, 4));
  const headers = await authHeaders(page);
  const calendars = await Promise.all(
    [year - 1, year, year + 1].map(async (y) => {
      const resp = await page.request.get(`/api/trading-calendar?year=${y}`, { headers });
      await expect(resp).toBeOK();
      return (await resp.json()) as { calendar_date: string; is_open: boolean }[];
    }),
  );
  return calendars
    .flat()
    .filter((d) => d.calendar_date <= today)
    .sort((a, b) => a.calendar_date.localeCompare(b.calendar_date));
}

/** ≤ 今天的全部交易日（升序） */
async function tradingDaysUptoToday(page: Page): Promise<string[]> {
  return (await calendarRowsUptoToday(page))
    .filter((d) => d.is_open)
    .map((d) => d.calendar_date);
}

/** 最近一个非交易日（≤ 今天）——非交易日拒绝路径的选日目标 */
async function lastNonTradingDayUptoToday(page: Page): Promise<string> {
  const closed = (await calendarRowsUptoToday(page))
    .filter((d) => !d.is_open)
    .map((d) => d.calendar_date);
  expect(closed.length, "交易日历里找不到 ≤ 今天的非交易日").toBeGreaterThan(0);
  return closed.at(-1)!;
}

/**
 * Dialog 内 DatePicker 触发按钮。锚点取控件 id（`CashMarketValueUpdateDialog` 的
 * `id="cash-update-date"` + `<Label htmlFor>`），与 `#trade_date` / `#cash_confirm_date`
 * 同形（#640 N-2）。此前靠文案正则 `/选择日期|\d{4}-\d{2}-\d{2}/` + `.first()`，
 * 无主标签（Label 无 htmlFor）才是只能用正则的原因；补 id 后正则退役——
 * 「已存在覆盖」状态下新增改日用例时，文案正则可能一次命中多个 button 而静默取错。
 * scope 必须是 `dialogByTitle` 的结果——**不能**在已取得的 dialog 上再套一层
 * `getByRole("dialog")`：弹层内没有第二个 dialog，那样恒为 0 命中（#640 T-1 未落地的根因）。
 */
function dialogDateTrigger(dlg: Locator): Locator {
  return dlg.locator("button#cash-update-date");
}

test.describe("平台详情页", () => {
  test("页头与概览卡：平台名、代码·类型、市值、指标行", async ({ page }, testInfo) => {
    await page.goto(PLATFORM_PATH);
    const portfolioCrumb = page.getByRole("link", { name: "返回组合详情" });
    await expect(portfolioCrumb).toHaveText("E2E 活跃组合");
    await expect(portfolioCrumb).toHaveAttribute("href", /\/portfolio\/E2E_ACTIVE$/);
    // #935 A4：平台详情保留实体名页标题（非三类产品详情），字号归 20/600/28 档
    const platformH1 = page.getByRole("heading", { level: 1, name: "华宝证券" });
    await expect(platformH1).toBeVisible();
    await expect(platformH1).toHaveCSS("font-size", "20px");
    await expect(platformH1).toHaveCSS("line-height", "28px");
    await expect(page.getByText("HBZQ")).toBeVisible();

    const overview = page.getByTestId("platform-overview-card");
    await expect(overview).toBeVisible();
    const surfaces = [overview, page.getByTestId('platform-holdings-section'), page.getByTestId('platform-trades-card')];
    await expectDetailReadingLayout(page, surfaces);
    await expect(page.getByTestId('platform-holdings-section')).toHaveCSS('border-top-width', '2px');
    if (testInfo.project.name === "mobile") {
      await expectMobilePageInsets(page, surfaces);
    }
    // 持仓市值大数字（含该平台现金与在途）
    await expect(overview).toContainText(/\d{2,},\d{3}\.\d{2}/);
    // #729 统计卡主数值与标签同侧左对齐（visual-spec §5）：钉住调用点的实际对齐，
    // 防退回自带 text-right 的 number-cell 模板串
    await expect(page.getByTestId("overview-market-value")).toHaveCSS("text-align", "left");
    // 4 项指标标签
    await expect(overview).toContainText("持有收益");
    await expect(overview).toContainText("最新快照现金");
    await expect(overview).toContainText("持仓产品数");
    await expect(overview).toContainText("占组合比");
  });

  test("操作行买入：trades 页平台预填且列表非空", async ({ page }) => {
    await page.goto(PLATFORM_PATH);
    await page.getByTestId("platform-action-row").getByRole("link", { name: "买入" }).click();
    await page.waitForURL(/\/trades\?/);
    expect(page.url()).toContain("platform=HBZQ");
    expect(page.url()).toContain("trade_type=buy");
    // #907 移动卡化后无表格：双形态定位（桌面 tr / 移动卡），只断「列表非空」
    await expect(page.locator('table tbody tr, [data-testid="trade-card"]').first()).toBeVisible({ timeout: 10_000 });
  });

  test("操作行买入：跳转即开录入 Dialog，平台已预填（#646）", async ({ page }) => {
    await page.goto(PLATFORM_PATH);
    await page.getByTestId("platform-action-row").getByRole("link", { name: "买入" }).click();
    await page.waitForURL(/\/trades\?/);
    expect(page.url()).toContain("action=create");
    const dlg = dialogByTitle(page, "提交交易");
    await dlg.waitFor({ timeout: 10_000 });
    // 交易平台回显「华宝证券 (HBZQ)」（平台列表未加载完时退化为 code，两者都含 HBZQ）
    await expect(platformTrigger(dlg, "HBZQ")).toBeVisible();
    // 平台级来源页没有产品上下文 → 产品保持未选（占位文案在），不拿筛选参数硬凑
    await expect(productTrigger(dlg, "请选择产品")).toBeVisible();
  });

  test("操作行事件：落事件录入页并开 Dialog，平台已预填（#646）", async ({ page }) => {
    await page.goto(PLATFORM_PATH);
    // #656 L2 S1：URL 参数与 trades 页同口径——列表也按平台筛选
    const listReq = page.waitForRequest(
      (r) =>
        r.url().includes("/api/share-change-events") &&
        r.url().includes("platform_code=HBZQ"),
      { timeout: 10_000 },
    );
    await page.getByTestId("platform-action-row").getByRole("link", { name: "事件" }).click();
    await listReq;
    await page.waitForURL(/\/share-change-events\?/);
    expect(page.url()).toContain("platform=HBZQ");
    expect(page.url()).toContain("action=create");
    const dlg = dialogByTitle(page, "新建份额变动事件");
    await dlg.waitFor({ timeout: 10_000 });
    // 默认事件类型 cash_dividend 属平台级 → 平台控件渲染且已预填
    await expect(platformTrigger(dlg, "HBZQ")).toBeVisible();
  });

  test("持仓明细：510300.SH 产品卡可点击进入平台-产品详情", async ({ page }) => {
    // 平台详情卡消费本平台切片；用不同哨兵值区分切片 cumulative_profit 与产品合计，
    // 防止共享 HoldingProductCard 换字段后误显示跨平台累计收益。
    await page.route(/\/api\/positions\/portfolio\/[^/]+\/holdings\/by-product(\?|$)/, async (route) => {
      const resp = await route.fetch();
      const json = (await resp.json()) as {
        products: Array<{
          product_code: string;
          cumulative_profit: number | null;
          daily_profit: number | null;
          platforms: Array<{
            platform_code: string | null;
            holding_profit: number | null;
            cumulative_profit: number | null;
            daily_profit: number | null;
          }>;
        }>;
      };
      const target = json.products.find((product) => product.product_code === "510300.SH");
      expect(target, "种子须包含 510300.SH 产品聚合").toBeDefined();
      target!.cumulative_profit = 1111.1;
      const slice = target!.platforms.find((platform) => platform.platform_code === "HBZQ");
      expect(slice, "种子须包含 HBZQ 平台切片").toBeDefined();
      slice!.holding_profit = -1234.5;
      slice!.cumulative_profit = 2222.2;
      const cash = json.products.find((product) => product.product_code === "CASH");
      expect(cash, "种子须包含 CASH 产品聚合").toBeDefined();
      cash!.cumulative_profit = 333.3;
      cash!.daily_profit = 33.3;
      const cashSlice = cash!.platforms.find((platform) => platform.platform_code === "HBZQ");
      expect(cashSlice, "种子须包含 CASH 的 HBZQ 平台切片").toBeDefined();
      cashSlice!.holding_profit = -99.9;
      cashSlice!.cumulative_profit = 123.45;
      cashSlice!.daily_profit = -12.34;
      const headers = { ...resp.headers() };
      delete headers["content-length"];
      delete headers["content-encoding"];
      await route.fulfill({ status: resp.status(), headers, json });
    });
    await page.goto(PLATFORM_PATH);
    const holdings = page.getByTestId("platform-holdings-section");
    await expect(holdings).toBeVisible();
    // 510300.SH 产品卡存在，row3 显示本平台切片累计收益（非产品合计、非持有收益）
    await expect(holdings.getByText("沪深300ETF")).toBeVisible();
    const card = holdings.getByTestId("holding-product-card").filter({ hasText: "沪深300ETF" });
    await expect(card.getByTestId("total-profit-value")).toHaveText("+2,222.20");
    await expect(card.getByTestId("total-profit-value")).not.toHaveText("+1,111.10");
    await expect(card.getByTestId("total-profit-value")).not.toHaveText("-1,234.50");
    // #1181：平台现金行展示本平台切片累计收益与最新收益（非跨平台聚合、非 holding_profit）
    const cashCard = holdings.getByTestId("platform-cash-card");
    await expect(cashCard.getByTestId("total-profit-value")).toHaveText("+123.45");
    await expect(cashCard.getByTestId("total-profit-value")).not.toHaveText("+333.30");
    await expect(cashCard.getByTestId("total-profit-value")).not.toHaveText("-99.90");
    await expect(cashCard.getByTestId("total-profit-value")).toHaveClass(/text-gain/);
    await expect(cashCard.getByTestId("daily-profit-value")).toHaveText("-12.34");
    await expect(cashCard.getByTestId("daily-profit-value")).not.toHaveText("+33.30");
    await expect(cashCard.getByTestId("daily-profit-value")).toHaveClass(/text-loss/);
    const balanceRow = cashCard.getByTestId("platform-cash-balance-row");
    const balanceLabel = balanceRow.getByText("最新快照现金", { exact: true });
    const balanceValue = balanceRow.getByTestId("platform-cash-balance-value");
    await expect(balanceValue).toHaveText("¥40,000.00");
    const viewport = page.viewportSize()!;
    for (const width of [320, viewport.width]) {
      await page.setViewportSize({ width, height: viewport.height });
      const labelBox = await balanceLabel.boundingBox();
      const valueBox = await balanceValue.boundingBox();
      expect(labelBox).not.toBeNull();
      expect(valueBox).not.toBeNull();
      expect(Math.min(labelBox!.y + labelBox!.height, valueBox!.y + valueBox!.height)
        - Math.max(labelBox!.y, valueBox!.y), `${width}px：现金标签与金额同排`).toBeGreaterThan(0);
      expect(valueBox!.x).toBeGreaterThanOrEqual(labelBox!.x + labelBox!.width);
      for (const label of ["累计收益", /^最新收益/]) {
        const cashLabel = cashCard.getByText(label, { exact: true });
        const productLabel = card.getByText(label, { exact: true });
        await expect(cashLabel).toHaveCSS("height", "44px");
        await expect(productLabel.locator("..")).toHaveCSS("height", "44px");
      }
    }
    await expectDetailReadingLayout(page, [card, cashCard]);
    const tip = page.getByTestId('info-tip-content');
    await openPopover(page, card.getByRole('button', { name: '查看累计收益说明' }), tip);
    await expect(tip).toHaveText('累计收益含已卖出实现盈亏');
    await page.keyboard.press('Escape');
    await expect(tip).toHaveCount(0);
    // 点击产品卡 → 平台-产品详情页（#935 起平台上下文与产品名分别断言）
    await holdings.getByRole("link", { name: /沪深300ETF/ }).first().click();
    await page.waitForURL(/\/platforms\/HBZQ\/products\/510300\.SH/);
    await expectProductDetailIdentity(page, {
      name: "沪深300ETF",
      meta: "510300 · A股场内",
      platformContext: "华宝证券",
    });
  });

  test("交易记录读取失败 → 透出后端消息与重试入口，而非空态（#663①）", async ({ page }) => {
    // 本页的失败/空态**判序**是各写一份的（组件只统一了文案入口），而 components 不在
    // vitest 覆盖率分母内——把 QueryErrorState 分支改回 `length === 0` 优先不会让任何
    // 静态门禁变红，这条断言就是那张网（#655/#663 的教训）。
    // URL 判据收口在列表本身：`/api/trades/{id}`、`/preview` 不得被误伤。
    await page.route(/\/api\/trades(\?|$)/, (route) =>
      route.fulfill({
        status: 500,
        json: { detail: { error: "INTERNAL", message: "交易服务暂不可用" } },
      })
    );
    await page.goto(PLATFORM_PATH);
    const card = page.getByTestId("platform-trades-card");
    // 断的是后端 detail.message 上桌（不是本地兜底文案），且每端点用不同 message，
    // 使红/绿能归因到具体卡片
    await expect(card).toContainText("加载失败：交易服务暂不可用", { timeout: 10_000 });
    await expect(card).not.toContainText("暂无交易记录");
    const retry = card.getByRole("button", { name: "重试" });
    await expect(retry).toBeVisible();
    // 同页持仓卡不受影响 → 证明 route 没有串台到 holdings 的两条请求
    await expect(page.getByTestId("platform-holdings-section")).toContainText("沪深300ETF");
    // 点重试确实重发 GET、且只有 GET（注册必须在失败态可见之后，否则会撞上
    // react-query 的自动重试，在「没点重试」的情况下也算绿）
    const refetched = page.waitForRequest(
      (r) => r.method() === "GET" && /\/api\/trades(\?|$)/.test(r.url()),
      { timeout: 10_000 }
    );
    await retry.click();
    await refetched;
  });

  test("整页读取失败：重试必须两条聚合都重发，页面才恢复（#681）", async ({ page }) => {
    // 本条的全部价值在最后三行「恢复」断言，而不是重试点击本身。页级守卫是
    // `isError = productError || platformError`（PlatformDetailContent.tsx:102），
    // 只要有一条聚合没重发，整页就仍留在失败态——所以「页面恢复了」对两个 refetch
    // 是**联合归因**的判据。issue #681 点名的退化（把 onRetry 写成 `refetchProduct`
    // 单条）不会让任何静态门禁变红（lint/tsc/build/单测四层全碰不到），页面上也只是
    // 停在失败块、文案换成没重发那条——不报错，容易被当成「重试本来就这样」。它给的
    // 单 URL 配方在那种形态下依然绿，故这里两个端点各注册一条 waitForRequest，
    // 负责点名缺的是哪一条，恢复断言负责拦住它。
    let fail = true;
    // 判据严格 scoped 到 holdings/by-*：本页整页只发这两条聚合加 `/api/trades`
    // （`useTradeList`）。写宽会连交易卡一起打进失败态，而页级重试不重发 trades，恢复段
    // 末尾那条 `getByText("加载失败")` 归零断言会命中交易卡文案——红点落在与被测缺陷无关
    // 的地方。放行侧用 route.continue()：关掉开关后要把请求原样交回真实后端，本处没有
    // 多级 handler，用不着 fallback()。
    const mockHoldings = (url: RegExp, message: string) =>
      page.route(url, (route) =>
        fail
          ? route.fulfill({
              status: 500,
              json: { detail: { error: "INTERNAL", message } },
            })
          : route.continue()
      );
    mockHoldings(
      /\/api\/positions\/portfolio\/[^/]+\/holdings\/by-product(\?|$)/,
      "平台持仓产品聚合服务暂不可用"
    );
    mockHoldings(
      /\/api\/positions\/portfolio\/[^/]+\/holdings\/by-platform(\?|$)/,
      "平台概览聚合服务暂不可用"
    );
    await page.goto(PLATFORM_PATH);

    // 整页 early return，页面上不可能有别处含该串，所以按文案直达、不补 testid（#678 的
    // 分寸：testid 是长期维护的契约面，只在真有串台时才补）。断 by-product 的消息同时
    // 钉住 `error={productErr ?? platformErr}` 的取序。
    await expect(
      page.getByText("加载失败：平台持仓产品聚合服务暂不可用")
    ).toBeVisible({ timeout: 10_000 });
    // 失败不得伪装成空态（§1.2 口径①）。platform-holdings-section 位于 early return
    // **之后**（:193），失败态渲染时根本不存在——这条负向就是「为什么不能用它当 scope」。
    await expect(page.getByText("未找到该平台持仓")).toHaveCount(0);
    await expect(page.getByTestId("platform-holdings-section")).toHaveCount(0);

    const retry = page.getByRole("button", { name: "重试" });
    await expect(retry).toBeVisible();
    // 注册必须在失败态**已可见之后**：`retry: 1`（providers.tsx）的自动重试发生在可见
    // 之前，注册早了会变成「没点重试也算绿」。两个 Promise 一起 await，最坏一次 10s。
    const refetchedProduct = page.waitForRequest(
      (r) => r.method() === "GET" && /holdings\/by-product(\?|$)/.test(r.url()),
      { timeout: 10_000 }
    );
    const refetchedPlatform = page.waitForRequest(
      (r) => r.method() === "GET" && /holdings\/by-platform(\?|$)/.test(r.url()),
      { timeout: 10_000 }
    );
    // 翻转开关必须在点击**之前**：点击触发的才是真实 refetch，两条都放行页面才可能恢复。
    fail = false;
    await retry.click();
    await Promise.all([refetchedProduct, refetchedPlatform]);

    await expect(page.getByTestId("platform-overview-card")).toBeVisible({
      timeout: 10_000,
    });
    await expect(page.getByTestId("platform-holdings-section")).toContainText(
      "沪深300ETF"
    );
    await expect(page.getByText("加载失败")).toHaveCount(0);
  });

  test("整页读取失败：仅 by-platform 挂掉也整页替换，且透出的是失败那条的消息（#681）", async ({ page }) => {
    // 钉住两件单侧失败时才暴露的事：
    // ① `error={productErr ?? platformErr}` 的回退取序——写成 `error={productErr}` 时
    //    productErr 为 null，页面**仍然渲染一个失败块**（本地兜底串「请刷新重试」），
    //    双向对称的那条用例（上一条）抓不到这个错，只有失败侧不在首位时才显形；
    // ② #681「本次刻意不做」的既有契约：by-product 已成功、by-platform 失败时整页仍被
    //    替换，已取到的持仓随之消失。改成局部降级是需要业务判定的独立决策（另开条目），
    //    届时这条会响亮地红，而不是让降级静默通过。
    await page.route(
      /\/api\/positions\/portfolio\/[^/]+\/holdings\/by-platform(\?|$)/,
      (route) =>
        route.fulfill({
          status: 500,
          json: {
            detail: { error: "INTERNAL", message: "平台概览聚合服务暂不可用" },
          },
        })
    );
    await page.goto(PLATFORM_PATH);
    await expect(
      page.getByText("加载失败：平台概览聚合服务暂不可用")
    ).toBeVisible({ timeout: 10_000 });
    // 页头平台名同样来自 by-platform，随整页一起消失 = 替换成立（而非局部降级）
    await expect(page.getByRole("heading", { name: "华宝证券" })).toHaveCount(0);
  });

  test("交易记录卡：该平台交易结对展示与查看全部链接", async ({ page }) => {
    // #734 手工重推期望序（后端排序键改为组锚点 max(trade_date) DESC, transfer_group,
    // id DESC，不得「跑一遍看输出再填」）。E2E_ACTIVE 落在 HBZQ 上、本卡 page_size=5
    // 恰好取全的 5 条腿分三组：
    //   ① pending 场内买入组（rebal_）：基金腿 D4 + 配对 CASH 腿 D4（买入腿同日落账）
    //      → 锚点 D4；② 已确认场内买入组：基金腿 D2 + CASH 腿 D2 → 锚点 D2；
    //   ③ 首次申购组（sub_，恒单腿）：CASH 腿 trade_date = apply_date = D1 → 锚点 D1。
    // 三组锚点互不相同且 D4 > D2 > D1，组内两腿日期本就相同（无跨日分叉），故改前
    // （按自身 trade_date 分档）与改后（按锚点分档）的**渲染序完全一致**：①②③。
    // 本用例因此只增此推导、断言原样保留——它是「排序改动未回归既有结对展示」的护栏，
    // 真正钉住跨日同组不被拆页的是 e2e/trade-list-paging.spec.ts。
    await page.goto(PLATFORM_PATH);
    const card = page.getByTestId("platform-trades-card");
    const rows = card.getByTestId("platform-trade-row");
    await expect(rows.first()).toBeVisible();
    // 结对展示：2 笔买入各配对 CASH 腿 + 1 笔申赎 CASH 孤儿 = 3 行
    await expect(rows).toHaveCount(3);
    // 首行为基金腿（买入 · 沪深300ETF），非 CASH 腿
    await expect(rows.first()).toContainText("买入");
    await expect(rows.first()).toContainText("沪深300ETF");
    // 子行含现金到账/扣款标注
    await expect(rows.first()).toContainText(/现金/);
    // R4-S1：CASH 孤儿行走 cashOrphanLabel（「现金 · 申赎确认」），与 TradesContent 同口径
    await expect(rows.nth(2)).toContainText(/现金 · 申赎确认/);
    // Blocker 1 回归：pending 场外价格不应渲染成 0.0000
    await expect(card).not.toContainText("0.0000");
    // #719：本卡取数只按平台过滤（不带产品条件）→ 现金腿**今天就在**这张卡里，是三处卡片中
    // 最早会自己踩到 `-- @ 1.0000` 的那一处。文案虽收敛到 tradeCardDetailLine 单点，但谁在
    // 本文件把判据改回 `shares !== undefined` 都不会让另两处卡片的断言变红，故在此单独钉住。
    await expect(card).not.toContainText("-- @");
    await expect(card.getByRole("link", { name: "查看全部" })).toHaveAttribute(
      "href",
      new RegExp(`/trades\\?platform=HBZQ`)
    );
  });

  test("从组合详情按平台视图平台卡点击进入（深链起点）", async ({ page }) => {
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    // 切换到按平台视图
    await page.getByTestId("holdings-tab-platform").click();
    // 视图经 URL ?view= 异步切换：先确认分段按钮已置为「按平台」，否则「按产品」视图
    // 的现金卡（单平台时其可及名同样含平台名）会被 .first() 抢先命中，点进
    // /product/CASH 而非平台详情（#654 聚合 + #646 预填用例改变渲染时序后此竞态显形）
    await expect(page.getByTestId("holdings-tab-platform")).toHaveAttribute(
      "aria-pressed",
      "true"
    );
    await page.getByRole("link", { name: /华宝证券/ }).first().click();
    await page.waitForURL(/\/platforms\/HBZQ/);
    await expect(
      page.getByRole("heading", { name: "华宝证券" })
    ).toBeVisible();
  });

  test("现金切片页直达：无净值请求、概览显示现金余额", async ({ page }) => {
    // S1/S7：现金页不应发 nav-history 请求（enabled guard），概览显示 "--" 份额
    const navRequests: string[] = [];
    page.on("request", (req) => {
      if (req.url().includes("/nav-history") || req.url().includes("/nav-analysis")) {
        navRequests.push(req.url());
      }
    });
    await page.goto(CASH_PRODUCT_PATH);
    await expect(
      page.getByTestId("platform-product-overview-card")
    ).toBeVisible();
    // 现金页持有份额显示 "--"
    await expect(page.getByTestId("platform-product-overview-card")).toContainText("--");
    // S1：不应有 nav-history/nav-analysis 请求
    expect(navRequests).toHaveLength(0);
  });

  test("未知平台 EmptyState", async ({ page }) => {
    await page.goto(`/portfolio/${E2E_ACTIVE}/platforms/NONEXISTENT`);
    await expect(page.getByText("未找到该平台持仓")).toBeVisible();
  });

  test("在途脚注负向：本平台最新快照日无在途时不出现（#641）", async ({ page }) => {
    // E2E_ACTIVE 的 HBZQ 最新快照（D3）无在途行（D4 的 pending 买入尚未进快照）
    // → 平台级 in_transit_market_value == 0.0，脚注不渲染。
    // 本用例只防「恒渲染」，防不了「借组合级数字」：E2E_ACTIVE 只有 HBZQ 单平台，
    // 该日组合级与平台级同为 0，借数后渲染的仍是不渲染。两粒度区分的机器保护
    // 在 Blocker 1 用例的 MYCF 负向断言（#654 L2 A）。
    // 先钉「有卡分支已到达」：platform-holdings-section 无条件渲染、「暂无持仓」
    // 也在其内，而脚注在有卡分支——不钉则分支未到时 toHaveCount(0) 以错误理由变绿
    // （#654 L2 B）
    // 归属本 describe（#654 L2 S1）：用例跑的是平台详情页，此前误放在
    // 「平台-产品详情页」分组下，按分组筛平台页回归会漏掉它
    await page.goto(PLATFORM_PATH);
    const holdings = page.getByTestId("platform-holdings-section");
    await expect(holdings).toBeVisible();
    await expect(holdings.getByText("沪深300ETF")).toBeVisible();
    await expect(page.getByTestId("platform-in-transit-note")).toHaveCount(0);
  });
});

test.describe("平台-产品详情页", () => {
  test("页头与概览卡：短页眉+平台上下文+全文身份、切片市值、份额、收益、占产品比", async ({ page }, testInfo) => {
    await page.goto(PLATFORM_PRODUCT_PATH);
    // #935：短 h1「产品详情」；平台名独立上下文行，产品全名 h2（不再拼一行 heading）
    await expectProductDetailIdentity(page, {
      name: "沪深300ETF",
      meta: "510300 · A股场内",
      platformContext: "华宝证券",
    });
    // #705：身份说明代码位显显示码（去交易所后缀）+ 市场名，机器码不再出现在屏上
    await expect(page.getByText("510300.SH")).toHaveCount(0);

    const overview = page.getByTestId("platform-product-overview-card");
    await expect(overview).toBeVisible();
    const surfaces = [overview, ...['platform-product-curve-card', 'platform-product-returns-card', 'platform-product-history-card', 'platform-product-trades-card'].map(id => page.getByTestId(id))];
    await expectDetailReadingLayout(page, surfaces);
    if (testInfo.project.name === "mobile") {
      await expectMobilePageInsets(page, [page.getByTestId("product-identity"), ...surfaces]);
    }
    await expect(overview).toContainText("63,000.00");
    await expect(overview).toContainText("15,000.00");
    await expect(overview).toContainText("100.0%");
    // #729 统计卡主数值左对齐（visual-spec §5），同产品详情/平台详情两处断言
    await expect(page.getByTestId("overview-market-value")).toHaveCSS("text-align", "left");
    // 累计收益说明默认收起，展开后与产品详情、持仓卡使用同一口径文案。
    await expect(overview).toContainText("累计收益");
    const tipTrigger = overview.getByRole("button", { name: "查看累计收益说明" });
    const tipContent = page.getByTestId("info-tip-content");
    await expect(tipTrigger).toHaveAttribute("aria-expanded", "false");
    await expect(page.getByText("累计收益含已卖出实现盈亏", { exact: true })).toHaveCount(0);
    await openPopover(page, tipTrigger, tipContent);
    await expect(tipContent).toHaveText("累计收益含已卖出实现盈亏");
    await expect(tipContent).not.toContainText("与持仓卡");
    await page.keyboard.press("Escape");
    await expect(tipContent).toHaveCount(0);
  });

  test("操作行买入：trades 页平台+产品预填且过滤生效", async ({ page }, testInfo) => {
    await page.goto(PLATFORM_PRODUCT_PATH);
    await page.getByTestId("platform-product-action-row").getByRole("link", { name: "买入" }).click();
    await page.waitForURL(/\/trades\?/);
    expect(page.url()).toContain("product=510300.SH");
    expect(page.url()).toContain("platform=HBZQ");
    expect(page.url()).toContain("trade_type=buy");
    // S7：产品过滤的结果集仍只有 2 条基金腿（现金腿不入行、`total` 与页数不变）。
    // #719「只补信息、不补行」把各自的现金腿以**派生子行**补回 → 桌面 2 主行 + 2 子行 = 4 个 tr；
    // #907 移动卡化后结对折进一卡、派生对手是卡内子块 → 2 张顶层卡（子块另按 testid 数）。
    // 按 testid 数子行而非按 class（定位器契约 #382）
    if (testInfo.project.name === "mobile") {
      await expect(page.getByTestId("trade-card")).toHaveCount(2, { timeout: 10_000 });
    } else {
      await expect(page.locator("table tbody tr")).toHaveCount(4, { timeout: 10_000 });
    }
    // #721 评审 S1：现金对手腿是**派生**的，按 §8 走对手腿形态（`↳ 转出 平台名`、金额不带 ±），
    // 不再是 ± 现金子行——± 只属于结果集里的真实现金腿（未筛选态见 trade-cash-pairing.spec.ts）
    const cashSubRows = page.getByTestId("trade-counterpart-subrow");
    await expect(cashSubRows).toHaveCount(2);
    await expect(cashSubRows.first()).toContainText("↳ 转出");
    await expect(page.getByTestId("trade-cash-subrow")).toHaveCount(0);
    // 子行是附属说明，不是可操作行：不露任何生命周期入口
    await expect(cashSubRows.locator('button[title="确认"]')).toHaveCount(0);
    await expect(cashSubRows.locator('button[title="删除"]')).toHaveCount(0);
  });

  test("操作行买入：跳转即开录入 Dialog，平台+产品均已预填（#646）", async ({ page }) => {
    await page.goto(PLATFORM_PRODUCT_PATH);
    await page.getByTestId("platform-product-action-row").getByRole("link", { name: "买入" }).click();
    await page.waitForURL(/\/trades\?/);
    expect(page.url()).toContain("action=create");
    const dlg = dialogByTitle(page, "提交交易");
    await dlg.waitFor({ timeout: 10_000 });
    await expect(platformTrigger(dlg, "HBZQ")).toBeVisible();
    // #705：预填回显走显示码（URL 入参仍是机器码，见上一条断言）
    await expect(productTrigger(dlg, "510300.SH")).toHaveCount(0);
    await expect(productTrigger(dlg, "510300")).toBeVisible();
    await expect(productTrigger(dlg, "A股场内")).toBeVisible();
    // 扣款平台按 #646 契约不预填（用户自选），仍显示占位/特殊项文案
    await expect(platformTrigger(dlg, "同交易平台")).toBeVisible();
  });

  test("操作行事件：落事件录入页并开 Dialog，平台+产品均已预填（#646）", async ({ page }) => {
    await page.goto(PLATFORM_PRODUCT_PATH);
    await page.getByTestId("platform-product-action-row").getByRole("link", { name: "事件" }).click();
    await page.waitForURL(/\/share-change-events\?/);
    expect(page.url()).toContain("product=510300.SH");
    expect(page.url()).toContain("platform=HBZQ");
    expect(page.url()).toContain("action=create");
    const dlg = dialogByTitle(page, "新建份额变动事件");
    await dlg.waitFor({ timeout: 10_000 });
    await expect(platformTrigger(dlg, "HBZQ")).toBeVisible();
    // #705：预填回显走显示码（URL 入参仍是机器码，见上一条断言）
    await expect(productTrigger(dlg, "510300.SH")).toHaveCount(0);
    await expect(productTrigger(dlg, "510300")).toBeVisible();
  });

  test("夹具无累计净值 → 曲线回退市价口径且区间收益率按同 basis 计算（#703）", async ({ page }, testInfo) => {
    // 与 product-detail.spec.ts 的同名用例同形：三卡判序统一由共享 ProductNavCards 提供，
    // 本页的接线点是 testIdPrefix="platform-product"（testid 不串台）+ market 透传。
    await page.goto(PLATFORM_PRODUCT_PATH);
    const curve = page.getByTestId("platform-product-curve-card");
    await expect(
      curve.getByRole("heading", { name: "收盘价走势（市价）" })
    ).toBeVisible();
    await expect(curve.getByTestId("nav-basis-note")).toContainText("不含分红再投资");
    await expect(curve).not.toContainText("暂无净值数据");
    // #941：平台入口同样消费共享 NavCurve/ProductNavCards；市价标题不能成为漏验理由。
    await expectNavCurveGeometry(curve, "平台产品市价曲线");
    await expectNavRangeLayout(curve.getByRole("group", { name: "净值区间" }), "平台产品市价区间", {
      fontSize: 14,
      singleRow: true,
    });
    await captureNavCardThemes(page, curve, testInfo.outputPath("nav941-platform-market-price"));

    const returns = page.getByTestId("platform-product-returns-card");
    await expect(
      returns.getByRole("heading", { name: "区间收益率（市价）" })
    ).toBeVisible();
    await expect(returns.getByTestId("returns-basis-note")).toContainText("收盘价");
    // 两行夹具 4.0000 → 4.2000 只跨一个交易日：「成立以来」以首条记录为基准 = +5.00%；
    // 30/90/180/365 天窗口的起点早于首条记录即「不足窗口期」→ None → 「--」（#637：不
    // 硬凑数，这正是回退后该有的形态，不是回退失败）。ytd 是变长窗口（clip 到首条），
    // 种子跨年与否会改基准，按「不硬绑定快照日期」的既有约定不断言其数值。
    await expect(returns.getByTestId("return-all")).toContainText("+5.00%");
    for (const field of ["m1", "m3", "m6", "y1", "y3"]) {
      await expect(returns.getByTestId(`return-${field}`)).toContainText("--");
    }
  });

  test("历史净值：两行降序、累计净值/日涨跌占位，且 page=1 只请求一次（#828）", async ({ page }) => {
    // #828 A9：概览 latestPrice 与历史卡首屏共用同一 query key，去重后 page=1 只应发一次；
    // 两条各自请求会让概览与历史首行在慢网下短暂不一致，计数断言守住该缓存契约。
    const pageOneRequests: string[] = [];
    page.on("request", (request) => {
      const url = new URL(request.url());
      if (url.pathname.endsWith("/nav-history") && url.searchParams.get("page") === "1") {
        pageOneRequests.push(request.url());
      }
    });
    await page.goto(PLATFORM_PRODUCT_PATH);
    const history = page.getByTestId("platform-product-history-card");
    const rows = history.getByTestId(/^platform-product-history-row/);
    await expect(rows).toHaveCount(2);
    await expect(rows.nth(0)).toContainText("4.2000");
    await expect(rows.nth(1)).toContainText("4.0000");
    // 累计净值与日涨跌夹具为 NULL → 占位 --
    await expect(rows.nth(0).getByText("--").first()).toBeVisible();
    // 无查看更多（仅 2 行 < page_size 5）
    await expect(history.getByTestId("history-load-more")).toHaveCount(0);
    expect(pageOneRequests).toHaveLength(1);
  });

  test("历史净值请求失败 → 失败态与重试，而非空态（#647）", async ({ page }) => {
    // 与 product-detail.spec.ts 同形：失败/空态判序统一由共享 ProductNavCards 提供，
    // 本页只经 testIdPrefix 接线——若把 historyError 分支改回 `length === 0` 优先，
    // #647 的原始症状会在 CI 全绿下复发（#655 L2 ①）
    await page.route("**/market-data/products/**/nav-history*", (route) =>
      route.fulfill({ status: 500, json: { detail: "internal error" } })
    );
    await page.goto(PLATFORM_PRODUCT_PATH);
    const history = page.getByTestId("platform-product-history-card");
    await expect(history).toContainText("加载失败", { timeout: 10_000 });
    await expect(history).not.toContainText("暂无净值数据");
    await expect(history.getByRole("button", { name: "重试" })).toBeVisible();
  });

  test("交易记录读取失败 → 失败态与重试，同页净值卡不受影响（#663②）", async ({ page }) => {
    // 与上一条同形但落在**交易卡**（判序仍由本页内联维护，不在共享三卡范围内）：
    // 本页与产品详情页各有一份交易卡判序，缺一条就等于那一页的交易失败态没有网。
    // message 与上一条不同串，红的时候能直接看出是哪页的 route 生效了。
    await page.route(/\/api\/trades(\?|$)/, (route) =>
      route.fulfill({
        status: 500,
        json: { detail: { error: "INTERNAL", message: "产品交易服务暂不可用" } },
      })
    );
    await page.goto(PLATFORM_PRODUCT_PATH);
    const card = page.getByTestId("platform-product-trades-card");
    await expect(card).toContainText("加载失败：产品交易服务暂不可用", { timeout: 10_000 });
    await expect(card).not.toContainText("暂无交易记录");
    await expect(card.getByRole("button", { name: "重试" })).toBeVisible();
    // 历史净值卡照常出数：两卡失败文案同以「加载失败」开头，没有这条正向对照，
    // route 判据写宽（误伤 nav-history）也会被当成"本页失败态正常"而看不出来
    await expect(page.getByTestId("platform-product-history-card")).toContainText("4.2000");
  });

  test("整页读取失败 → 页级失败态与重试，而非「未找到该平台产品持仓」空态（#681）", async ({ page }) => {
    // 本页整页 early return 由**单条**聚合决定（useHoldingsByProduct），所以一条
    // waitForRequest 已经密不透风，不必像平台详情页那样加恢复断言。
    // message 与同文件其它用例逐条不同串（同 #663②「交易记录读取失败」那条立的惯例），
    // 红的时候能直接看出哪条 route 生效。
    await page.route(
      /\/api\/positions\/portfolio\/[^/]+\/holdings\/by-product(\?|$)/,
      (route) =>
        route.fulfill({
          status: 500,
          json: {
            detail: { error: "INTERNAL", message: "平台产品切片服务暂不可用" },
          },
        })
    );
    await page.goto(PLATFORM_PRODUCT_PATH);
    await expect(
      page.getByText("加载失败：平台产品切片服务暂不可用")
    ).toBeVisible({ timeout: 10_000 });
    // 负向取紧接其后的两个空态分支之一「未找到该平台产品持仓」（PlatformProductDetailContent
    // 的 `!product || !slice` 分支）——把后端故障说成「没有持仓」正是 §1.2 口径①的本体。
    await expect(page.getByText("未找到该平台产品持仓")).toHaveCount(0);
    const retry = page.getByRole("button", { name: "重试" });
    await expect(retry).toBeVisible();
    const refetched = page.waitForRequest(
      (r) => r.method() === "GET" && /holdings\/by-product(\?|$)/.test(r.url()),
      { timeout: 10_000 }
    );
    await retry.click();
    await refetched;
  });

  test("交易记录卡：该产品在该平台的交易（不含 CASH 腿；#719 派生只补现金锚点行）", async ({ page }) => {
    await page.goto(PLATFORM_PRODUCT_PATH);
    const card = page.getByTestId("platform-product-trades-card");
    const rows = card.getByTestId("platform-product-trade-row");
    await expect(rows.first()).toBeVisible();
    // 产品 + 平台级过滤下，卡内行集 = 该产品在该平台的真实行（2 条基金腿，现金腿不入行）。
    // #719 的派生对手腿只在**现金锚点行**下补「↳ 对手腿」，本页两行都是基金腿 → 行集与副行
    // 文案均不变；现金语义不得渗进基金腿副行（文案收敛到 tradePairs 单点后的回归护栏）
    await expect(rows).toHaveCount(2);
    await expect(rows.first()).toContainText("买入");
    await expect(rows.first()).toContainText("份 @");
    await expect(card).not.toContainText("-- @ 1.0000");
  });

  test("交易记录卡（现金切片）：资金流向标注 + 对手腿，不渲份额@净值", async ({ page }) => {
    await page.goto(CASH_PRODUCT_PATH);
    const card = page.getByTestId("platform-product-trades-card");
    const rows = card.getByTestId("platform-product-trade-row");
    // 行集 = HBZQ 的现金腿：2 条调仓扣款腿 + 1 条申购确认腿（与产品页同 3 行，只差平台后缀）
    await expect(rows).toHaveCount(3);
    // 本页平台已固定 → cashRowLabel 不带平台名（与 ProductDetailContent 的变量列相反）
    await expect(rows.filter({ hasText: "现金扣款" })).toHaveCount(2);
    await expect(rows.filter({ hasText: "现金扣款 · " })).toHaveCount(0);
    // 扣款腿的去处 = 对手基金腿，含**对手自己的状态**（半确认组里只有这里读得分歧）
    await expect(rows.filter({ hasText: "↳ 买入 沪深300ETF" })).toHaveCount(2);
    // sub_ 组只有一条现金腿 → 后端组内行数 ≠ 2 整体跳过，宁可不补也不猜
    await expect(rows.filter({ hasText: "现金 · 申赎确认" })).toHaveCount(1);
    await expect(rows.filter({ hasText: "↳" })).toHaveCount(2);
    // 现金腿 shares=NULL、price=1：渲成「份额 @ 净值」会把 1.0000 说成净值
    await expect(card).not.toContainText("份 @");
    await expect(card).not.toContainText("1.0000");
  });

  test("「查看该产品全部平台持仓」链接 → 产品详情页", async ({ page }) => {
    await page.goto(PLATFORM_PRODUCT_PATH);
    const portfolioCrumb = page.getByRole("link", { name: "返回组合详情" });
    await expect(portfolioCrumb).toHaveText("E2E 活跃组合");
    await expect(portfolioCrumb).toHaveAttribute("href", /\/portfolio\/E2E_ACTIVE$/);
    await expect(page.getByRole("link", { name: "返回平台详情" })).toHaveAttribute(
      "href",
      /\/portfolio\/E2E_ACTIVE\/platforms\/HBZQ$/,
    );
    const link = page.getByTestId("view-all-platforms-link");
    // 单平台时该链接仍存在（指向产品详情页）
    await expect(link).toBeVisible();
    await link.click();
    await page.waitForURL(/\/product\/510300\.SH/);
    await expect(
      page.getByRole("heading", { name: "沪深300ETF" })
    ).toBeVisible();
  });

  test("从平台详情产品卡点击进入（深链起点）", async ({ page }) => {
    await page.goto(PLATFORM_PATH);
    const holdings = page.getByTestId("platform-holdings-section");
    await holdings.getByRole("link", { name: /沪深300ETF/ }).first().click();
    await page.waitForURL(/\/platforms\/HBZQ\/products\/510300\.SH/);
    await expectProductDetailIdentity(page, {
      name: "沪深300ETF",
      meta: "510300 · A股场内",
      platformContext: "华宝证券",
    });
  });

  test("缺 market 参数的非现金产品 EmptyState", async ({ page }) => {
    // S4：非现金产品缺 market 参数应提示缺少参数，而非「未找到」
    await page.goto(`/portfolio/${E2E_ACTIVE}/platforms/HBZQ/products/510300.SH`);
    await expect(page.getByText("缺少 market 参数")).toBeVisible();
  });

  test("未知产品 EmptyState", async ({ page }) => {
    await page.goto(`/portfolio/${E2E_ACTIVE}/platforms/HBZQ/products/NONEXISTENT?market=CN_EXCHANGE`);
    await expect(page.getByText("未找到该平台产品持仓")).toBeVisible();
  });
});

/**
 * S1'：自建隔离组合造一笔场外（CN_OTC）pending 调仓（price=NULL），
 * 正向断言平台交易卡该行显示 "--"（而非 "0.0000"）。
 * 模式复用 portfolio-holdings-view.spec.ts 的 setupInTransitPortfolio。
 *
 * 该用例同时是 #641 在途**两粒度**的唯一 E2E 保护处：隔离组合里 HBZQ 有 8,200 买入
 * 在途、MYCF 只有已确认现金无在途，故「组合级 8,200 / 平台级 0」在同一快照上可区分
 * （#654 L2 A）。E2E_ACTIVE 是单平台种子、最新快照日两粒度同为 0，区分不了。
 */
test.describe("Blocker 1 回归：pending 场外价格渲染", () => {
  test("场外 pending 调仓价格显示 -- 而非 0.0000", async ({ page }, testInfo) => {
    const code = isolatedPortfolioCode('E595P', testInfo);
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const headers = await authHeaders(page);

    const uptoToday = await tradingDaysUptoToday(page);
    expect(uptoToday.length).toBeGreaterThanOrEqual(2);
    const [apply, target] = uptoToday.slice(-2);

    const post = async <T = unknown>(path: string, data?: unknown): Promise<T> => {
      const resp = await page.request.post(path, { headers, data });
      await expect(resp, `${path} ${resp.status()}`).toBeOK();
      return resp.json();
    };

    await post("/api/portfolios", { code, name: `B1回归 ${code}` });
    const sub = await post<{ id: number }>("/api/subscriptions", {
      portfolio_code: code, investor_code: "ADMIN", platform_code: "HBZQ",
      sub_type: "subscribe", amount: 100000, apply_date: apply,
    });
    await post(`/api/subscriptions/${sub.id}/confirm`);
    // 第二平台 MYCF：只放**已确认申购**（现金行不需净值夹具），无在途。
    // 于是同一快照上「组合级在途 8,200 / MYCF 平台级在途 0」两个粒度可区分，
    // 供末尾负向断言抓「借组合级数字」（#654 L2 A）
    const mycfSub = await post<{ id: number }>("/api/subscriptions", {
      portfolio_code: code, investor_code: "ADMIN", platform_code: "MYCF",
      sub_type: "subscribe", amount: 50000, apply_date: apply,
    });
    await post(`/api/subscriptions/${mycfSub.id}/confirm`);
    // 场外 pending 买入：不传 price → 落库 NULL
    await post("/api/trades", {
      portfolio_code: code, product_code: "000300.OF", market: "CN_OTC",
      platform_code: "HBZQ", trade_type: "buy", trade_date: target,
      amount: 8200, fee: 0,
    });
    // 生成 T 日快照（含在途行，使平台聚合有数据；OTC confirm_days=1 不会被自动确认）
    await post("/api/snapshots/generate", { portfolio_code: code, target_date: target });

    // 直达平台详情页
    await page.goto(`/portfolio/${code}/platforms/HBZQ`);
    const card = page.getByTestId("platform-trades-card");
    await expect(card).toBeVisible({ timeout: 10_000 });
    // R4-N1：锚到基金腿行断言价格位 "--"（formatNav(null) → "--"），
    // 而非依赖孤儿 CASH 腿的份额占位（结对后子行不含份额/价格位）
    const fundRow = card.getByTestId("platform-trade-row").filter({ hasText: "沪深300联接" }).first();
    await expect(fundRow).toContainText("@ --");
    // 不应出现 0.0000
    await expect(card).not.toContainText("0.0000");

    // #641 正向：本平台有买入在途 8200（pending 场外买入的 CASH 腿已扣、基金腿未生效）
    // → 持仓明细区出现口径脚注，数字为本平台卡的 in_transit_market_value。
    // 按脚注元素断言（#654 L2 S2）：整段 toContainText 在明细区出现同值金额时会变松
    const note = page.getByTestId("platform-in-transit-note");
    await expect(note).toContainText("持仓市值含在途资金");
    await expect(note).toContainText("8,200.00");

    // #654 L2 A：真负向——本平台（MYCF）在途为 0，而**组合级**在途为 8,200。
    // 这是当前唯一能区分两粒度的 E2E 形态：组件若借组合级字段（或加「平台级缺失
    // 则回落组合级」兜底），该页会渲染出 ¥8,200.00 而当场红。
    // 先等现金卡可见：既钉住「MYCF 平台卡已发布」（未发布时页面走
    // 「未找到该平台持仓」，toHaveCount(0) 会以错误理由空过），也钉住「进入了
    // 脚注所在的有卡分支」（同 L2 B 口径）
    await page.goto(`/portfolio/${code}/platforms/MYCF`);
    await expect(
      page.getByTestId("platform-holdings-section").getByTestId("platform-cash-card")
    ).toBeVisible({ timeout: 10_000 });
    await expect(page.getByTestId("platform-in-transit-note")).toHaveCount(0);
  });
});

// #595 §4.5 / #976：更新可用现金 Dialog 验收
test.describe("更新可用现金 Dialog", () => {
  test("平台-产品详情页（现金）：操作行含更新可用现金按钮，点击打开 Dialog", async ({ page }) => {
    await page.goto(CASH_PRODUCT_PATH);
    const actionRow = page.getByTestId("platform-product-action-row");
    await expect(actionRow).toBeVisible();
    await expect(actionRow.getByRole("button", { name: "转入" })).toBeVisible();
    await expect(actionRow.getByRole("button", { name: "转出" })).toBeVisible();
    await expect(actionRow.getByRole("button", { name: "更新可用现金" })).toBeVisible();

    // 点击打开 Dialog
    await actionRow.getByRole("button", { name: "更新可用现金" }).click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await expect(page.getByRole("heading", { name: "更新可用现金" })).toBeVisible();
    // 平台应预填 HBZQ（Dialog 的 Label htmlFor="cash-platform"，走 a11y 锚点而非元素类型 + id）
    // exact: true —— #904 P0b 面包屑 aria「返回平台详情」含「平台」子串，松匹配会双命中
    await expect(page.getByLabel("平台", { exact: true })).toContainText("华宝证券 (HBZQ)");
  });

  test("表单校验、写入日请求体锚定、成功反馈与同日修改（保存修改）", async ({ page }, testInfo) => {
    // #976：默认日期取客户端今天，可能是非交易日（周末 / CI 为 UTC 时区）；这里改用
    // 自建隔离组合并显式选「最近交易日」，让可写日期与运行日无关。隔离组合同时避免
    // chromium/mobile 两 project 共享 DB 时同日更新记录互相干扰（第二个 project 会
    // 进入「保存修改」态，断言口径就变了）。
    test.setTimeout(60_000);
    const code = isolatedPortfolioCode('C976D', testInfo);
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const headers = await authHeaders(page);
    const post = async <T = unknown>(path: string, data?: unknown): Promise<T> => {
      const resp = await page.request.post(path, { headers, data });
      await expect(resp, `${path} ${resp.status()} ${await resp.text()}`).toBeOK();
      return resp.json() as Promise<T>;
    };

    const upto = await tradingDaysUptoToday(page);
    expect(upto.length, "交易日历里取不到 4 个 ≤ 今天的交易日").toBeGreaterThanOrEqual(4);
    const d1 = upto[upto.length - 4];
    const d2 = upto[upto.length - 3];
    const d4 = upto[upto.length - 1];

    await post("/api/portfolios", { code, name: `#976 更新可用现金 ${code}` });
    const sub = await post<{ id: number }>("/api/subscriptions", {
      portfolio_code: code, investor_code: "ADMIN", platform_code: "HBZQ",
      sub_type: "subscribe", amount: 100000, apply_date: d1,
    });
    await post(`/api/subscriptions/${sub.id}/confirm`);
    // 平台-产品页的持仓切片取自最新快照：无快照会落到「未找到该平台产品持仓」。
    // 只生成 d2 一份，d4 > d2 ⇒ 写入日不被 SNAPSHOT_DEPENDENCY 拦截。
    await post("/api/snapshots/generate", { portfolio_code: code, target_date: d2 });

    await page.goto(`/portfolio/${code}/platforms/HBZQ/products/CASH?market=`);
    await page
      .getByTestId("platform-product-action-row")
      .getByRole("button", { name: "更新可用现金" })
      .click();
    // 作用域单点取 dialogByTitle：日历弹层也带 role=dialog，page.getByRole("dialog")
    // 在弹层打开期间命中 2 个（#640 U-4 的坑），后续所有 Dialog 内定位一律走 dlg
    const dlg = dialogByTitle(page, "更新可用现金");
    await expect(dlg).toBeVisible();

    // T-1：每次跑都显式选日。该组合无快照覆盖 → d4 可写（非交易日/已写入快照都会拦截）
    await pickCalendarDay(page, dialogDateTrigger(dlg), d4);

    // S-2：空金额——#976 起金额非法主按钮即 disable，点不动、无成功反馈。
    // 预填平台无法经 UI 清空（SearchablePlatformSelect 无 clear 按钮），故只覆盖金额校验。
    const amountInput = dlg.getByLabel("实际余额（元）");
    await expect(amountInput).toBeEnabled();
    await amountInput.fill("");
    await expect(dlg.getByRole("button", { name: "提交" })).toBeDisabled();
    await expect(page.getByTestId("toast-card")).not.toBeVisible();

    // T-2：R-1 回归锚在请求体——POST 的 update_date 必须等于预期写入日。
    const postReq = page.waitForRequest(
      (r) => r.method() === "POST" && r.url().includes("cash-position"),
    );
    await amountInput.fill("40000");
    // OCR 二轮 S1 回归：重选同一平台也会触发 onChange，但不得清空已输入金额
    await page.getByTestId("platform-trigger").click();
    await page.getByTestId("platform-option").filter({ hasText: "HBZQ" }).click();
    await expect(amountInput).toHaveValue("40000");
    await dlg.getByRole("button", { name: "提交" }).click();
    const postBody = JSON.parse((await postReq).postData() ?? "{}") as { update_date?: string };
    expect(postBody.update_date).toBe(d4);

    // B-5 回归：写入成功必须出现可见反馈（无条件出的成功 toast，
    // 不绑在 warnings/regen 条件分支上——该分支的界面出口由 #660 用例单独钉）。
    await expect(
      page.getByTestId("toast-card").getByText("可用现金已更新")
    ).toBeVisible({ timeout: 10_000 });
    // #976：同日已有记录 → 主按钮切「保存修改」（同键原地更新，不新增记录）
    await expect(dlg.getByRole("button", { name: "保存修改" })).toBeVisible({ timeout: 10_000 });
    await expect(dlg).not.toContainText("需重新生成快照");

    // 修改路径：同一 (平台, 日期) 再次提交仍走 POST（后端 upsert），刷新成功反馈
    const modifyReq = page.waitForRequest(
      (r) => r.method() === "POST" && r.url().includes("cash-position"),
    );
    await amountInput.fill("41000");
    await dlg.getByRole("button", { name: "保存修改" }).click();
    await (await modifyReq).response();
    // 上一条成功 toast 可能仍在（两条 toast-card 并存），按文案收窄到本次反馈
    await expect(
      page.getByTestId("toast-card").filter({ hasText: "修改已保存" })
    ).toBeVisible({ timeout: 10_000 });
    await expect(dlg).not.toContainText("需重新生成快照");
  });

  // #976：非交易日从「提交后由后端拒绝」前移为「选定即拦截」——弹窗内 destructive 提示、
  // 金额与提交均不可用，且不发任何写请求（参照值端点透出 blocked_reason=non_trading_day）。
  test("非交易日选定即拦截：提示可见、金额与提交禁用、零写请求", async ({ page }) => {
    await page.goto(CASH_PRODUCT_PATH);
    await page
      .getByTestId("platform-product-action-row")
      .getByRole("button", { name: "更新可用现金" })
      .click();
    const dlg = dialogByTitle(page, "更新可用现金");
    await expect(dlg).toBeVisible();

    let postCount = 0;
    page.on("request", (r) => {
      if (r.method() === "POST" && r.url().includes("cash-position")) postCount += 1;
    });

    await pickCalendarDay(page, dialogDateTrigger(dlg), await lastNonTradingDayUptoToday(page));
    await expect(dlg.getByTestId("cash-nontrading-blocked")).toBeVisible({ timeout: 10_000 });
    await expect(dlg.getByTestId("cash-nontrading-blocked")).toContainText("非交易日");

    const amountInput = dlg.getByLabel("实际余额（元）");
    await expect(amountInput).toBeDisabled();
    // 阻断态底部只剩「前往快照管理」出口，没有提交按钮可点
    await expect(dlg.getByRole("button", { name: "提交" })).toHaveCount(0);
    await expect(dlg.getByRole("button", { name: "保存修改" })).toHaveCount(0);
    expect(postCount).toBe(0);
    await expect(page.getByTestId("toast-card").getByText("可用现金已更新")).not.toBeVisible();
  });

  test("转入/转出打开现金转移 Dialog 且按方向预填本平台", async ({ page }) => {
    await page.goto(CASH_PRODUCT_PATH);
    const actionRow = page.getByTestId("platform-product-action-row");
    const triggers = page.getByRole("dialog").getByTestId("platform-trigger");

    // 转出：from 预填 HBZQ，to 留空
    await actionRow.getByRole("button", { name: "转出" }).click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await expect(page.getByRole("heading", { name: "平台间现金转移" })).toBeVisible();
    await expect(triggers.nth(0)).toContainText("华宝证券 (HBZQ)");
    await expect(triggers.nth(1)).toContainText("选择转入平台");
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).not.toBeVisible();

    // 转入：to 预填 HBZQ，from 留空
    await actionRow.getByRole("button", { name: "转入" }).click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await expect(triggers.nth(0)).toContainText("选择转出平台");
    await expect(triggers.nth(1)).toContainText("华宝证券 (HBZQ)");
  });

  test("已写入快照的日期拦截；之后日期提交成功并显示 ✓ 可用现金已更新（#660/#976）", async ({ page }, testInfo) => {
    // #976 把原「regen 长文案 / ✓ 短文案」两支收敛为「快照已覆盖的日期不可写、之后日期可写」：
    // D ≤ 最新快照日时后端 422 SNAPSHOT_DEPENDENCY，前端按参照值 blocked_reason 直接拦截，
    // 不发写请求，也不出现任何「需重新生成快照」字样。
    // 选日依据：申购确认产生 confirmed CASH 腿（日期 = apply_date 的 T+1），
    //   d1 申购 → d2 确认（CASH 腿落 d2）→ 快照 d2、d3 ⇒ 最新快照日 = d3
    //   d3（≤ 最新快照日）→ 拦截态；d4（> 最新快照日 且当日无 CASH 腿）→ warnings 空、✓ 支
    // mobile/webkit 比 chromium 慢 3~4 倍（trade-in-transit.spec.ts 的 CI 实测与同款放宽）
    test.setTimeout(60_000);
    const code = isolatedPortfolioCode('C660', testInfo);
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const headers = await authHeaders(page);
    const post = async <T = unknown>(path: string, data?: unknown): Promise<T> => {
      const resp = await page.request.post(path, { headers, data });
      await expect(resp, `${path} ${resp.status()} ${await resp.text()}`).toBeOK();
      return resp.json();
    };

    const upto = await tradingDaysUptoToday(page);
    expect(upto.length, "交易日历里取不到 4 个 ≤ 今天的交易日").toBeGreaterThanOrEqual(4);
    const [d1, d2, d3, d4] = upto.slice(-4);
    expect(d1 < d2 && d2 < d3 && d3 < d4).toBe(true);

    await post("/api/portfolios", { code, name: `#660 更新可用现金 ${code}` });
    const sub = await post<{ id: number }>("/api/subscriptions", {
      portfolio_code: code, investor_code: "ADMIN", platform_code: "HBZQ",
      sub_type: "subscribe", amount: 100000, apply_date: d1,
    });
    await post(`/api/subscriptions/${sub.id}/confirm`);
    await post("/api/snapshots/generate", { portfolio_code: code, target_date: d2 });
    await post("/api/snapshots/generate", { portfolio_code: code, target_date: d3 });

    await page.goto(`/portfolio/${code}/platforms/HBZQ/products/CASH?market=`);
    await page.getByTestId("platform-product-action-row")
      .getByRole("button", { name: "更新可用现金" }).click();
    const dlg = dialogByTitle(page, "更新可用现金");
    await expect(dlg).toBeVisible();
    const amount = dlg.getByLabel("实际余额（元）");

    let postCount = 0;
    page.on("request", (r) => {
      if (r.method() === "POST" && r.url().includes("cash-position")) postCount += 1;
    });

    // ---- 快照覆盖日期：拦截态，零写请求 ----
    await pickCalendarDay(page, dialogDateTrigger(dlg), d3);
    await expect(dlg.getByTestId("cash-snapshot-blocked")).toBeVisible({ timeout: 10_000 });
    await expect(dlg.getByTestId("cash-snapshot-blocked")).toContainText("该日更新已写入快照");
    await expect(dlg.getByTestId("cash-snapshot-blocked")).toContainText(d3);
    await expect(
      dlg.getByTestId("cash-snapshot-blocked").getByRole("link", { name: "前往快照管理" })
    ).toBeVisible();
    await expect(amount).toBeDisabled();
    expect(postCount).toBe(0);
    await expect(dlg).not.toContainText("需重新生成快照");

    // ---- 之后日期：拦截解除，提交成功 → ✓ 可用现金已更新（warnings 空分支） ----
    await pickCalendarDay(page, dialogDateTrigger(dlg), d4);
    await expect(dlg.getByTestId("cash-snapshot-blocked")).toHaveCount(0);
    await amount.fill("30000");
    const submitReq = page.waitForRequest(
      (r) => r.method() === "POST" && r.url().includes("cash-position"),
    );
    await dlg.getByRole("button", { name: "提交" }).click();
    const submitBody = JSON.parse((await submitReq).postData() ?? "{}") as { update_date?: string };
    expect(submitBody.update_date).toBe(d4);
    await expect(dlg.getByTestId("cash-submit-ok")).toContainText("可用现金已更新", {
      timeout: 10_000,
    });
    await expect(
      page.getByTestId("toast-card").getByText("可用现金已更新")
    ).toBeVisible({ timeout: 10_000 });
    await expect(dlg).not.toContainText("需重新生成快照");
  });

  test("跨月连续选日翻页方向按控件当前值而非 today（#818 回归）", async ({ page }) => {
    // #818：最后一次翻页方向必须按控件当前值判断，旧 today 基准应判红。
    test.setTimeout(60_000);
    await page.goto(CASH_PRODUCT_PATH);
    await page
      .getByTestId("platform-product-action-row")
      .getByRole("button", { name: "更新可用现金" })
      .click();
    const dlg = dialogByTitle(page, "更新可用现金");
    await expect(dlg).toBeVisible();
    const trigger = dialogDateTrigger(dlg);

    const now = new Date();
    const y = now.getFullYear();
    const m = now.getMonth();
    const today = toISODate(now);
    const headers = await authHeaders(page);
    const rows = (
      await Promise.all(
        [y - 1, y, y + 1].map(async (yy) => {
          const resp = await page.request.get(`/api/trading-calendar?year=${yy}`, { headers });
          await expect(resp).toBeOK();
          return (await resp.json()) as { calendar_date: string; is_open: boolean }[];
        }),
      )
    ).flat();
    const openIn = (yy: number, mm: number) => {
      const key = `${yy}-${String(mm + 1).padStart(2, "0")}`;
      return rows
        .filter((r) => r.is_open && r.calendar_date.startsWith(key))
        .map((r) => r.calendar_date)
        .sort();
    };
    const closestTo15 = (days: string[]) => {
      expect(days.length, "目标月取不到交易日").toBeGreaterThan(0);
      return days.reduce((a, b) =>
        Math.abs(Number(b.slice(8)) - 15) < Math.abs(Number(a.slice(8)) - 15) ? b : a,
      );
    };
    const monthShift = (delta: number) => {
      const d = new Date(y, m + delta, 1);
      return [d.getFullYear(), d.getMonth()] as const;
    };
    const dayNumber = (iso: string) => Number(iso.slice(8));
    // 7–22 日不会落入相邻月网格的 outside day。
    const midMonthDay = (yy: number, mm: number) => {
      const days = openIn(yy, mm).filter((d) => {
        const day = dayNumber(d);
        return day >= 7 && day <= 22;
      });
      return closestTo15(days);
    };
    // 跨年或当月无合格目标时，两日组合无法保持判别性，故回退为上月→上上月→上月。
    const walkBackThenForward = () => {
      const [pY, pM] = monthShift(-1);
      const [ppY, ppM] = monthShift(-2);
      const near = midMonthDay(pY, pM);
      const prior = midMonthDay(ppY, ppM);
      return [near, prior, near];
    };

    let targets: string[];
    const currDays = openIn(y, m);
    if (now.getDate() >= 7) {
      const [pY, pM] = monthShift(-1);
      const first = midMonthDay(pY, pM);
      const second = currDays
        .filter((d) => d <= today && dayNumber(d) >= 7)
        .at(-1);
      targets = second ? [first, second] : walkBackThenForward();
    } else {
      const [nY, nM] = monthShift(1);
      const second = currDays.find((d) => d > today && dayNumber(d) <= 22);
      targets = nY === y && second
        ? [midMonthDay(nY, nM), second]
        : walkBackThenForward();
    }

    // 相邻目标必须跨月，且最后一次翻页在两种基准下方向相反。
    expect(targets.length === 2 || targets.length === 3).toBe(true);
    for (const target of targets) {
      expect(target <= `${y}-12-31`, "不得构造次年目标").toBe(true);
    }
    for (let i = 1; i < targets.length; i += 1) {
      expect(
        targets[i - 1].slice(0, 7) !== targets[i].slice(0, 7),
        "每次翻页的两目标必须跨月",
      ).toBe(true);
    }
    const lastFrom = targets.at(-2)!;
    const lastTo = targets.at(-1)!;
    const fixedDirection = lastTo > lastFrom ? "next" : "previous";
    const oldDirection = lastTo > today ? "next" : "previous";
    expect(fixedDirection, "最后一次翻页方向").not.toBe(oldDirection);

    for (const target of targets) {
      await pickCalendarDay(page, trigger, target);
    }
    await expect(trigger).toHaveText(targets.at(-1)!);
  });
});

// #683 D-2 的另一页：nav-analysis 判序已收口到共享 ProductNavCards，本页经
// testIdPrefix="platform-product" 接线（缺这条就等于该页没接上）。message 与本文件其它用例逐条不同串。
test.describe("净值分析失败态落在平台-产品详情页（#683 D-2）", () => {
  test("净值分析读取失败 → 曲线卡与区间收益率卡都不落空态/全 --（#683 D-2b）", async ({ page }) => {
    // 判据取 nav-analysis 末段：本文件既有的 nav-history glob（`**/market-data/products/**/
    // nav-history*`）末段不同，两条互不误伤——下面那条历史净值正向对照就是这个非串台证明。
    await page.route(/\/nav-analysis(\?|$)/, (route) =>
      route.fulfill({
        status: 500,
        json: { detail: { error: "INTERNAL", message: "平台产品净值分析服务暂不可用" } },
      })
    );
    await page.goto(PLATFORM_PRODUCT_PATH);
    const curve = page.getByTestId("platform-product-curve-card");
    const returns = page.getByTestId("platform-product-returns-card");
    await expect(curve).toContainText("加载失败：平台产品净值分析服务暂不可用", { timeout: 10_000 });
    await expect(curve).not.toContainText("暂无净值数据");
    // 反证②的落点：失败块若只接了曲线卡，这两句红在未被覆盖的收益率卡
    await expect(returns).toContainText("加载失败：平台产品净值分析服务暂不可用");
    await expect(returns.getByTestId("return-m1")).toHaveCount(0);
    const retry = curve.getByRole("button", { name: "重试" });
    await expect(retry).toBeVisible();
    const refetched = page.waitForRequest(
      (r) => r.method() === "GET" && /\/nav-analysis(\?|$)/.test(r.url()),
      { timeout: 10_000 }
    );
    await retry.click();
    await refetched;
    await expect(page.getByTestId("platform-product-history-card")).toContainText("4.2000");
  });
});

test.describe("平台-产品详情历史净值窄宽布局（#934）", () => {
  test("A1/A3 列对齐与文字间距：桌面连续尺寸 / 移动多档", async ({ page }, testInfo) => {
    test.setTimeout(60_000);
    await openAppAndAuth(page);
    const { dates } = await mockNavHistoryStress(page);
    await page.goto(PLATFORM_PRODUCT_PATH);
    const history = page.getByTestId("platform-product-history-card");
    await expect(history.getByTestId("platform-product-history-row")).toHaveCount(5, { timeout: 10_000 });

    const isMobile = testInfo.project.name === "mobile";
    const height = page.viewportSize()?.height ?? 720;
    const widths = isMobile ? [390, 375, 320] : [600, 640, 700, 768, 900, 1024, 1152, 1280];
    for (const width of widths) {
      await page.setViewportSize({ width, height });
      // TopNav 在 lg 边界切换显示，等布局稳定再断言（#934/#944 A2 口径）
      await expect(async () => {
        await expectNavHistoryGeometry(history, "platform-product", `视口${width}`);
      }).toPass({ timeout: 5_000 });
    }
    const dateTexts = await history
      .getByTestId("platform-product-history-row")
      .evaluateAll((rows) => rows.map((r) => (r.children[0].textContent ?? "").trim()));
    expect(dateTexts, "日期降序与 API 原值一致").toEqual(dates.slice(0, 5));
  });

  test("A6 查看更多长值同列：卡片增高、无卡内纵滚、末页按钮消失", async ({ page }) => {
    await openAppAndAuth(page);
    const { dates } = await mockNavHistoryStress(page);
    await page.goto(PLATFORM_PRODUCT_PATH);
    const history = page.getByTestId("platform-product-history-card");
    const rows = history.getByTestId("platform-product-history-row");
    await expect(rows).toHaveCount(5, { timeout: 10_000 });
    const before = await history.boundingBox();
    await expectNavHistoryGeometry(history, "platform-product", "首屏");

    await history.getByTestId("history-load-more").click();
    // #763：低核数机器双 worker 下 webkit 帧率饥饿会拖慢点击→取数→渲染链路，只放宽预算不改条件
    await expect(rows).toHaveCount(7, { timeout: 15_000 });
    const g = await expectNavHistoryGeometry(history, "platform-product", "加载更多后");
    expect(g.dateTexts, "加载后日期降序与 API 原值一致").toEqual(dates);
    await expect(rows.nth(5)).toContainText("12,345.6789");
    await expect(rows.nth(5)).toContainText("-100.00%");
    const after = await history.boundingBox();
    if (!before || !after) throw new Error("历史卡没有可见盒，无法比较高度");
    expect(after.height, "新增行应撑高卡片（页面纵滚承接）").toBeGreaterThan(before.height);
    await expect(history.getByTestId("history-load-more")).toHaveCount(0);
  });

  test("A2 桌面父布局：容器 799/800 降栏与顶部导航几何", async ({ page }, testInfo) => {
    test.skip(
      testInfo.project.name === "mobile",
      "移动 variant 无桌面双栏布局（功能确实缺，#934 S4 仅改 desktop 分支）"
    );
    test.setTimeout(60_000);
    await page.goto(PLATFORM_PRODUCT_PATH);
    const history = page.getByTestId("platform-product-history-card");
    await expect(history).toBeVisible({ timeout: 10_000 });

    for (const width of [700, 1024, 1280]) {
      await page.setViewportSize({ width, height: 720 });
      await expect(async () => {
        const m = await measureNavDetailLayout(history, `视口${width}`);
        expectNavDetailColumns(m, `视口${width}`);
      }).toPass({ timeout: 5_000 });
    }

    // 在同一 <lg（main p-4）档内反推边界，避免跨 lg 后 padding 从 32px 变 64px。
    await page.setViewportSize({ width: 900, height: 720 });
    const base = await measureNavDetailLayout(history, "900 基线");
    const viewportAt800 = 900 + (800 - base.containerWidth);
    await page.setViewportSize({ width: viewportAt800, height: 720 });
    await expect(async () => {
      const m = await measureNavDetailLayout(history, "容器800");
      expect(m.containerWidth).toBe(800);
      expectNavDetailColumns(m, "容器800");
      expect(m.tracks.length).toBe(2);
    }).toPass({ timeout: 5_000 });
    await page.setViewportSize({ width: viewportAt800 - 1, height: 720 });
    await expect(async () => {
      const m = await measureNavDetailLayout(history, "容器799");
      expect(m.containerWidth).toBe(799);
      expectNavDetailColumns(m, "容器799");
      expect(m.tracks.length).toBe(1);
    }).toPass({ timeout: 5_000 });

    await page.setViewportSize({ width: 1024, height: 720 });
    await expectTopNavDetailLayout(page, history, "1024 顶部导航");
  });

  test("A5 局部横滚：首末列可达、表头同步、键盘可滚、标题不动", async ({ page }, testInfo) => {
    test.setTimeout(60_000);
    const isMobile = testInfo.project.name === "mobile";
    await openAppAndAuth(page);
    await mockNavHistoryStress(page);
    await page.goto(PLATFORM_PRODUCT_PATH);
    const history = page.getByTestId("platform-product-history-card");
    await expect(history.getByTestId("platform-product-history-row")).toHaveCount(5, { timeout: 10_000 });

    const outside = await history.evaluate((card) => {
      const scroll = card.querySelector('[data-testid="platform-product-history-scroll"]');
      const more = card.querySelector('[data-testid="history-load-more"]');
      const h3 = card.querySelector("h3");
      return !!scroll && !!more && !!h3 && !scroll.contains(more) && !scroll.contains(h3);
    });
    expect(outside, "标题与查看更多应位于横滚区域之外").toBe(true);

    await history.getByTestId("history-load-more").click();
    await expect(history.getByTestId("platform-product-history-row")).toHaveCount(7, { timeout: 15_000 }); // #763 预算放宽
    const width = isMobile ? 320 : 400;
    await page.setViewportSize({ width, height: page.viewportSize()?.height ?? 720 });
    await expect(async () => {
      await expectNavHistoryHScroll(history, "platform-product", `宽${width}`, { keyboard: !isMobile });
    }).toPass({ timeout: 5_000 });

    // 目检证据：窄宽 + 长值，浅/暗双主题（A8；next-themes 默认 system 档）。
    // 按卡元素截图（fullPage 会把固定 BottomNav 叠进卡内）；显式归零再拍，
    // 另拍滚到最右一张证明末列可达。
    const scroll = history.getByTestId("platform-product-history-scroll");
    // 卡片滚到视口顶部附近，避免固定 BottomNav 遮住卡底行（元素截图按视口合成）
    await history.evaluate((el) => {
      window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 80);
    });
    await scroll.evaluate((el) => {
      el.scrollLeft = 0;
    });
    await expect.poll(() => scroll.evaluate((el) => el.scrollLeft)).toBe(0);
    await history.screenshot({ path: testInfo.outputPath(`nav-history-${width}-light.png`) });
    await page.emulateMedia({ colorScheme: "dark" });
    await history.screenshot({ path: testInfo.outputPath(`nav-history-${width}-dark.png`) });
    await scroll.evaluate((el) => {
      el.scrollLeft = el.scrollWidth;
    });
    await history.screenshot({ path: testInfo.outputPath(`nav-history-${width}-dark-end.png`) });
  });
});

/**
 * #935 全文身份与吸顶（平台-产品详情）。长名夹具只改 holdings/by-product 响应的
 * product_name（route.fetch 回读真实种子再改名），不向 E2E 库注入、不改种子契约。
 */
const LONG_NAME_935 = "富国中证500指数增强型证券投资基金(LOF)C类份额长名称样例";

async function mockLongProductName935(page: Page) {
  await page.route(/\/holdings\/by-product(\?|$)/, async (route) => {
    const res = await route.fetch();
    const json = await res.json();
    for (const p of json.products ?? []) {
      if (p.product_code !== "CASH") p.product_name = LONG_NAME_935;
    }
    await route.fulfill({ response: res, json });
  });
}

test.describe("平台-产品详情全文身份与吸顶（#935）", () => {
  test("A1/A2/A7 长名多档宽度全文可读，平台上下文独立", async ({ page }, testInfo) => {
    test.setTimeout(60_000);
    await mockLongProductName935(page);
    await page.goto(PLATFORM_PRODUCT_PATH);
    await expect(page.getByTestId("product-full-name")).toHaveText(LONG_NAME_935, { timeout: 10_000 });
    await expect(page.getByTestId("product-platform-context")).toHaveText("华宝证券");

    const isMobile = testInfo.project.name === "mobile";
    const height = page.viewportSize()?.height ?? 720;
    const widths = isMobile ? [320, 375, 390, 430] : [1024, 1280];
    for (const width of widths) {
      await page.setViewportSize({ width, height });
      const m = await expectFullNameReadable(page, `视口${width}`);
      if (isMobile && width === 320) {
        expect(m.lines, "320px 下长名应自然换行（≥2 行）").toBeGreaterThanOrEqual(2);
      }
    }
  });

  test("A1 现金产品身份区沿用既有格式（market 空不补市场段）", async ({ page }) => {
    await page.goto(CASH_PRODUCT_PATH);
    await expectProductDetailIdentity(page, {
      name: "现金类资产",
      meta: "CASH",
      platformContext: "华宝证券",
    });
  });

  test("A5 吸顶折叠只剩返回+短标题：阈值两侧、下滑、回顶、刷新后状态一致", async ({ page }) => {
    await page.goto(PLATFORM_PRODUCT_PATH);
    await expectProductDetailIdentity(page, {
      name: "沪深300ETF",
      meta: "510300 · A股场内",
      platformContext: "华宝证券",
    });
    await expect(page.getByTestId("product-identity")).toHaveCSS("position", "static");

    await scrollWindowTo(page, 32);
    await expect(page.getByTestId("page-header").getByRole("navigation", { name: "面包屑" })).toBeVisible();
    await scrollWindowTo(page, 33);
    // 首 crumb 指向组合列表（实际导航契约，不是「返回上一层」的猜测）
    await expectProductHeaderCollapsed(page, {
      backAria: "返回组合列表",
      absentTexts: ["沪深300ETF", "510300", "华宝证券"],
    });

    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(32);
    const identityTop = await page.getByTestId("product-identity").evaluate((el) => el.getBoundingClientRect().top);
    expect(identityTop, "身份区应随正文滚走（顶缘 < 0）").toBeLessThan(0);
    await expectProductHeaderCollapsed(page, {
      backAria: "返回组合列表",
      absentTexts: ["沪深300ETF", "510300", "华宝证券"],
    });

    // 刷新后滚动位置恢复（浏览器 history scroll restoration）：页眉状态与 scrollY 一致
    await page.reload();
    await expect(page.getByRole("heading", { level: 1, name: "产品详情" })).toBeVisible({ timeout: 10_000 });
    const restoredY = await page.evaluate(() => window.scrollY);
    if (restoredY > 32) {
      await expectProductHeaderCollapsed(page, {
        backAria: "返回组合列表",
        absentTexts: ["沪深300ETF", "510300", "华宝证券"],
      });
    } else {
      await expect(page.getByTestId("page-header").getByRole("navigation", { name: "面包屑" })).toBeVisible();
    }

    await scrollWindowTo(page, 0);
    await expectProductDetailIdentity(page, {
      name: "沪深300ETF",
      meta: "510300 · A股场内",
      platformContext: "华宝证券",
    });
    await expectFullNameReadable(page, "回顶后");
  });
});
