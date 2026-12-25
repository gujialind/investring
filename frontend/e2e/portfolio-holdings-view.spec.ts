import { test, expect, type Locator, type Page, type TestInfo } from '@playwright/test';
import {
  E2E_ACTIVE,
  E2E_PORT,
  activatePortfolioViaApi,
  authHeaders,
  closePortfolioViaApi,
  gotoPortfolioDetail,
  isolatedPortfolioCode,
  openPopover,
  openPortfolioMoreMenu,
  toISODate,
} from './helpers';
import type { HoldingsByProductResponse } from '../src/types/holding';

/**
 * #595 组合详情页持仓明细双视图：「按产品 / 按平台」分段切换 + URL ?view= 持久化（D-7）。
 *
 * 数据说明（种子契约，backend/tests/seed_base.py）：
 * - E2E_ACTIVE：active 组合，单平台 HBZQ（华宝证券）+ 510300.SH（沪深300ETF）持仓
 *   + 现金 + 连续 2 日快照 + 1 笔 pending 场内买入（晚于最新快照日，快照不含在途行）
 *   → 按产品视图有 1 张产品聚合卡 + 1 张现金聚合卡；按平台视图有 1 张华宝证券
 *   平台卡（1 只产品 · 现金，市值含在途）。
 * - E2E_PORT：draft 组合，无持仓 → 不渲染持仓明细区。
 *   ⚠️ 草稿态不可作为全量套件断言前提：CI 按 project-major 顺序跑（全部 chromium
 *   先于 mobile），trade-buy-amount-linkage 用例 7 经 API「申购+确认」会把共享
 *   种子 E2E_PORT 置为活跃（#636 CI 截图实证），mobile 半区运行时它已不是 draft。
 *   故 draft 用例自建组合取证（见该用例注释），不复用 E2E_PORT 的草稿态。
 * - 在途聚合卡（#636 L2 评审决策补回）：需最新快照含 IN_TRANSIT 行，E2E_ACTIVE
 *   不满足（禁止对共享种子推进快照），故在途用例自建「现金 + pending 买入 +
 *   T 日快照」组合取证（见该用例注释）。
 * 断言为可见性与关系式，不硬绑定快照数字；两端共用组件，mobile project 同跑。
 */

/**
 * 经 API 自建「现金 + pending 买入 + T 日快照」组合：T 日快照写入 IN_TRANSIT_BUY 行
 * （买入在途，trades 不自动确认），返回组合 code。code 区分 project/retry。
 * 残留由每轮重建的 E2E 库吸收——#820 补的 DELETE 只放行「空壳 draft」，本夹具已激活并
 * 生成快照，删不掉；「不加分 per-run nonce」仍是既有定案（helpers.isolatedPortfolioCode）。
 */
async function setupInTransitPortfolio(page: Page, testInfo: TestInfo): Promise<string> {
  const code = isolatedPortfolioCode('E595IT', testInfo);
  await gotoPortfolioDetail(page, E2E_ACTIVE);
  const headers = await authHeaders(page);

  // 交易日锚定经 /api/trading-calendar（#468）：apply = 最近交易日的前一交易日，
  // 申购确认日 = 最近交易日 T（T+1）；pending 买入 trade_date = T，T 日快照含在途行。
  // 本地口径（helpers.toISODate），与组件侧 toDateOnly() 同一时钟：**不用
  // toISOString().slice(0,10)**——它按 UTC 切日，本机 TZ=UTC+8 的 00:00–07:59
  // 会让上界比页面少一天（#640 S-2，与 U-2 同根因）
  const today = toISODate(new Date());
  const year = Number(today.slice(0, 4));
  const calendars = await Promise.all(
    [year - 1, year, year + 1].map(async (y) => {
      const resp = await page.request.get(`/api/trading-calendar?year=${y}`, { headers });
      await expect(resp).toBeOK();
      return (await resp.json()) as { calendar_date: string; is_open: boolean }[];
    }),
  );
  const days = calendars
    .flat()
    .filter((d) => d.is_open)
    .map((d) => d.calendar_date)
    .sort();
  const uptoToday = days.filter((d) => d <= today);
  expect(uptoToday.length, '种子日历须覆盖今天之前的至少两个交易日').toBeGreaterThanOrEqual(2);
  const [apply, target] = uptoToday.slice(-2);

  const post = async <T = unknown>(path: string, data?: unknown): Promise<T> => {
    const resp = await page.request.post(path, { headers, data });
    await expect(resp, `${path} 返回 ${resp.status()} ${await resp.text()}`).toBeOK();
    return resp.json();
  };

  await post('/api/portfolios', { code, name: `在途视图 ${code}` });
  const sub = await post<{ id: number }>('/api/subscriptions', {
    portfolio_code: code,
    investor_code: 'ADMIN',
    platform_code: 'HBZQ',
    sub_type: 'subscribe',
    amount: 100000,
    apply_date: apply,
  });
  await post(`/api/subscriptions/${sub.id}/confirm`);
  // 场外产品（confirm_days=1）：pending 买入的 confirm_date 为 T 下一交易日，
  // 快照目标 T 的依赖校验（拒绝 confirm_date<=T 的待确认交易）不阻断；
  // 场内 510300.SH confirm_days=0 会被拒（实测 422 VALIDATION_FAILED）
  await post('/api/trades', {
    portfolio_code: code,
    product_code: '000300.OF',
    market: 'CN_OTC',
    platform_code: 'HBZQ',
    trade_type: 'buy',
    trade_date: target,
    amount: 8200,
    fee: 0,
  });
  await post('/api/snapshots/generate', { portfolio_code: code, target_date: target });
  return code;
}

/**
 * 视图 tab 点击放置（#915 B2 稳定性收口）：mobile webkit 从页顶滚动态首击 tab 时，
 * Playwright 协议滚动与合成器 commit 竞态会让 hit-test 落在分区头上（拦截重试烧满
 * actionTimeout；套件内间歇、单跑恒绿、trace-on 恒绿＝时序竞态签名）。先经 evaluate
 * 滚到视口中央（一次瞬时跳变＋round-trip 帧边界），Playwright 再测盒时布局已 commit。
 * 先例：display-config-dialog.spec.ts::openDisplayConfigDialog 的同款放置注释。
 * 只改点击放置，不改任何断言。
 */
async function clickViewTab(page: Page, key: 'product' | 'platform'): Promise<void> {
  const tab = page.getByTestId(`holdings-tab-${key}`);
  await tab.evaluate((el) => el.scrollIntoView({ block: 'center' }));
  await tab.click();
}

function platformHoldings(page: Page): Locator {
  return page
    .getByTestId('holding-platform-card')
    .or(page.getByTestId('holding-platform-row'));
}

/** 列盒（列起点 x + 列宽），用于跨分组 / 在途行与产品账表的列轨同形断言 */
function columnBoxes(cells: Locator): Promise<{ x: number; width: number }[]> {
  return cells.evaluateAll((elements) =>
    elements.map((element) => {
      const rect = element.getBoundingClientRect();
      return { x: rect.x, width: rect.width };
    }),
  );
}

test.describe('#595 持仓明细双视图（按产品 / 按平台）', () => {
  test('持仓明细读取失败 → 后端消息与重试入口，而非「暂无持仓记录」（#663③）', async ({ page }) => {
    // 只钉默认的按产品视图：按平台走同一个 activeQuery.isError 分支（同一段代码），
    // 未单独钉是刻意取舍而非静默省略——改坏那一支时本用例同样会红。
    await page.route(
      /\/api\/positions\/portfolio\/[^/]+\/holdings\/by-product(\?|$)/,
      (route) =>
        route.fulfill({
          status: 500,
          json: { detail: { error: 'INTERNAL', message: '持仓聚合服务暂不可用' } },
        })
    );
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const area = page.getByTestId('portfolio-holdings');
    await expect(area).toContainText('加载失败：持仓聚合服务暂不可用', { timeout: 10_000 });
    // 旧文案「加载失败，请刷新重试」把重试动作交回用户手动刷新；现在必须有可点入口
    await expect(area).not.toContainText('暂无持仓记录');
    const retry = area.getByRole('button', { name: '重试' });
    await expect(retry).toBeVisible();
    // #1141：失败态不挂累计收益说明触点（移动标题 ⓘ 与桌面表头 ⓘ 均随数据渲染，空/失败态收敛）
    await expect(area.getByRole('button', { name: '查看累计收益说明' })).toHaveCount(0);
    const refetched = page.waitForRequest(
      (r) => r.method() === 'GET' && /holdings\/by-product/.test(r.url()),
      { timeout: 10_000 },
    );
    await retry.click();
    await refetched;
  });

  test('默认按产品视图：URL 无 view 参数，桌面账表与移动聚合行渲染', async ({ page }, testInfo) => {
    // 种子没有已卖出仓位，持有/累计收益恰好同值；读侧注入异号哨兵值，钉住累计收益
    // 确实取 cumulative_profit，并同时覆盖数值与涨跌色两个绑定。
    await page.route(/\/api\/positions\/portfolio\/[^/]+\/holdings\/by-product(\?|$)/, async (route) => {
      const resp = await route.fetch();
      const json = (await resp.json()) as {
        products: Array<{
          product_code: string;
          holding_profit: number | null;
          cumulative_profit: number | null;
        }>;
      };
      const target = json.products.find((product) => product.product_code === '510300.SH');
      expect(target, '种子须包含 510300.SH 产品聚合').toBeDefined();
      target!.holding_profit = -1234.5;
      target!.cumulative_profit = 9876.5;
      const headers = { ...resp.headers() };
      delete headers['content-length'];
      delete headers['content-encoding'];
      await route.fulfill({ status: resp.status(), headers, json });
    });
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    await expect(page.getByTestId('holdings-view-tabs')).toBeVisible({ timeout: 10_000 });

    expect(page.url()).not.toContain('view=');
    await expect(page.getByTestId('holdings-tab-product')).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    const isMobile = testInfo.project.name === 'mobile';
    const rowTestId = isMobile ? 'holding-product-card' : 'holding-product-row';
    const productRow = page.getByTestId(rowTestId).filter({ hasText: '沪深300ETF' });
    await expect(productRow).toBeVisible();
    await expect(productRow).toContainText('510300 · ');
    await expect(productRow).not.toContainText('510300.SH');
    await expect(productRow).not.toContainText('持有份额');

    const totalValue = productRow.getByTestId('total-profit-value');
    await expect(totalValue).toHaveText('+9,876.50');
    await expect(totalValue).not.toHaveText('-1,234.50');
    await expect(totalValue).toHaveClass(/text-gain/);
    await expect(totalValue).not.toHaveClass(/text-loss/);

    if (isMobile) {
      await expect(productRow).toContainText(/最新收益\(\d{2}\/\d{2}\)/);
      const totalTitle = productRow.getByText('累计收益', { exact: true });
      const dailyTitle = productRow.getByText(/^最新收益\(\d{2}\/\d{2}\)$/);
      const totalBox = await totalTitle.boundingBox();
      const dailyBox = await dailyTitle.boundingBox();
      expect(totalBox, '「累计收益」标题未渲染出 boundingBox').not.toBeNull();
      expect(dailyBox, '「最新收益(MM/DD)」标题未渲染出 boundingBox').not.toBeNull();
      expect(Math.abs(totalBox!.y - dailyBox!.y), '两列标题须同一行').toBeLessThanOrEqual(1);
      expect(Math.abs(totalBox!.height - dailyBox!.height), '两列标题须同高').toBeLessThanOrEqual(1);
      await expect(totalValue).toHaveCSS('text-overflow', 'clip');
      await expect(productRow.getByTestId('daily-profit-value')).toHaveCSS('text-overflow', 'clip');
    } else {
      const table = page.getByTestId('holding-product-table').filter({ hasText: '沪深300ETF' });
      await expect(table.getByRole('columnheader')).toHaveText([
        '产品',
        '市值',
        '占比',
        /累计收益/,
        /最新收益\(\d{2}\/\d{2}\)/,
        /近1年/,
      ]);
      await expect(table.getByRole('columnheader', { name: /累计收益/ })).toHaveCSS('text-align', 'right');
      const tableGeometry = await table.evaluate((element) => {
        const container = element.parentElement!;
        return { clientHeight: container.clientHeight, scrollHeight: container.scrollHeight };
      });
      expect(
        tableGeometry.scrollHeight,
        '内嵌持仓账表不得形成独立纵向滚动区',
      ).toBeLessThanOrEqual(tableGeometry.clientHeight + 1);
      await expect(productRow.getByTestId('holding-ratio-value')).toHaveText(/\d+\.\d%/);
    }

    // #1141：移动 ⓘ 上移到「持仓明细」标题右侧（行级零 ⓘ），桌面仍在账表表头
    const tipScope = isMobile
      ? page.getByTestId('portfolio-holdings')
      : page.getByTestId('holding-product-table').filter({ hasText: '沪深300ETF' });
    const tipTrigger = tipScope.getByRole('button', { name: '查看累计收益说明' });
    const tipContent = page.getByTestId('info-tip-content');
    await expect(tipTrigger).toHaveAttribute('aria-expanded', 'false');
    const tipBox = await tipTrigger.boundingBox();
    expect(tipBox).not.toBeNull();
    expect(tipBox!.width, '累计收益说明触点至少 44px 宽').toBeGreaterThanOrEqual(44);
    expect(tipBox!.height, '累计收益说明触点至少 44px 高').toBeGreaterThanOrEqual(44);
    if (isMobile) {
      await expect(
        page.getByTestId('holding-product-card').getByRole('button', { name: '查看累计收益说明' }),
        '移动产品行不得再渲染行级 ⓘ',
      ).toHaveCount(0);
      const rowBox = await productRow.boundingBox();
      expect(rowBox).not.toBeNull();
      expect(tipBox!.y + tipBox!.height, '标题说明触点不得覆盖首个产品行').toBeLessThanOrEqual(rowBox!.y + 1);
    }
    await expect(page.getByText('累计收益含已卖出实现盈亏', { exact: true })).toHaveCount(0);
    const pageUrl = page.url();
    await openPopover(page, tipTrigger, tipContent);
    await expect(tipContent).toHaveText('累计收益含已卖出实现盈亏');
    expect(page.url(), '打开持仓说明不得跳转产品详情').toBe(pageUrl);
    await page.keyboard.press('Escape');
    await expect(tipContent).toHaveCount(0);

    const cashRow = page.getByTestId(rowTestId).filter({ hasText: '可用现金' });
    await expect(cashRow).toBeVisible();
    await expect(cashRow.getByText('可用现金', { exact: true })).toBeVisible();
    await expect(cashRow).not.toContainText('华宝证券');
    // #1181：现金行双端展示累计收益与最新收益，零值以中性灰 0.00 呈现，不展示日涨跌与区间收益
    const cashTotal = cashRow.getByTestId('total-profit-value');
    const cashDaily = cashRow.getByTestId('daily-profit-value');
    await expect(cashTotal).toHaveText('0.00');
    await expect(cashTotal).toHaveClass(/text-muted-foreground/);
    await expect(cashDaily).toHaveText('0.00');
    await expect(cashDaily).toHaveClass(/text-muted-foreground/);
    if (isMobile) {
      await expect(cashRow).toContainText('累计收益');
      await expect(cashRow).toContainText(/最新收益\(\d{2}\/\d{2}\)/);
    } else {
      await expect(cashRow.getByTestId('holding-daily-change')).toHaveCount(0);
      await expect(cashRow.getByTestId('holding-interval-return')).toHaveCount(0);
    }
  });

  test('桌面账表与移动聚合行均铺满维度组，不再保留桌面引导线缩进（#944 Phase 7.1）', async ({
    page,
  }, testInfo) => {
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const group = page
      .getByTestId('asset-group')
      .filter({ has: page.getByTestId('asset-group-header') })
      .first();
    if (testInfo.project.name === 'mobile') {
      const grid = group.getByTestId('asset-group-cards');
      await expect(grid).toBeVisible({ timeout: 10_000 });
      const groupBox = await group.boundingBox();
      const gridBox = await grid.boundingBox();
      expect(groupBox, '维度组容器未渲染出 boundingBox').not.toBeNull();
      expect(gridBox, '产品容器未渲染出 boundingBox').not.toBeNull();
      expect(gridBox!.x - groupBox!.x, '产品容器铺满维度组').toBeLessThanOrEqual(1);
      await expect(grid).toHaveCSS('border-left-width', '0px');
      await expect(group.getByTestId('holding-product-card').first()).toBeVisible();
    } else {
      const table = page.getByTestId('holding-product-table');
      await expect(table).toHaveCount(1);
      const row = group.getByTestId('holding-product-row').first();
      await expect(row).toBeVisible();
      const groupCells = group.getByTestId('asset-group-header').locator('td');
      await expect(groupCells).toHaveCount(6);
      await expect(groupCells.nth(1)).toContainText('元');
      await expect(groupCells.nth(2)).toContainText('%');
      const [tableBox, cellBox] = await Promise.all([table.boundingBox(), row.locator('td').first().boundingBox()]);
      expect(tableBox).not.toBeNull();
      expect(cellBox).not.toBeNull();
      expect(Math.abs(cellBox!.x - tableBox!.x), '产品列不使用分组缩进').toBeLessThanOrEqual(1);
    }
  });

  test('桌面按产品账表：不同分组共用固定列轨，移动端保持聚合卡列表', async ({
    page,
  }, testInfo) => {
    const isMobile = testInfo.project.name === 'mobile';
    if (!isMobile) {
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.route('**/positions/portfolio/*/holdings/by-product?**', async (route) => {
        const response = await route.fetch();
        const body = await response.json() as HoldingsByProductResponse;
        const product = body.products.find((item) => item.product_code !== 'CASH');
        expect(product).toBeDefined();
        // #992 评审修复回归：注入同大类第二地区组，组间轻分隔不得被 TableBody last-child 规则抹掉
        body.products.push({
          ...product!,
          product_code: 'E2E_GROUP_DUP',
          product_name: '分组分隔核对',
          region_code: 'US',
          region_name: '美国',
          segment_code: 'E2E_DUP_SEG',
          segment_name: '核对细分',
          market_value: 1000,
          cumulative_profit: 0,
          daily_profit: 0,
          daily_change_percent: 0,
          interval_return: null,
          return_reason: null,
        });
        Object.assign(product!, {
          product_name: '大成标普500等权重指数(QDII)-A-CNY 长名称核对',
          market_value: 12345678.9,
          cumulative_profit: -12345678.9,
          daily_profit: -12345.67,
          daily_change_percent: -12.34,
          interval_return: null,
          return_reason: 'history_insufficient',
        });
        await route.fulfill({ response, json: body });
      });
    }
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const tables = page.getByTestId('holding-product-table');
    if (isMobile) {
      await expect(page.getByTestId('holding-product-card').first()).toBeVisible();
      await expect(tables).toHaveCount(0);
      return;
    }

    await expect(tables).toHaveCount(1);
    await expect(tables).toBeVisible({ timeout: 10_000 });
    await expect(tables.locator('thead')).toHaveCount(1);
    const headers = tables.getByRole('columnheader');
    await expect(headers.first()).toHaveCSS('text-align', 'left');
    for (let index = 1; index < 6; index += 1) {
      await expect(headers.nth(index)).toHaveCSS('text-align', 'right');
    }
    expect(await tables.getByTestId('asset-group').count(), '种子应包含股票与现金两个分组').toBeGreaterThanOrEqual(2);
    const wideRow = tables.getByTestId('holding-product-row').filter({ hasText: '长名称核对' });
    await expect(wideRow).toContainText('¥12,345,678.90');
    await expect(wideRow.getByTestId('total-profit-value')).toHaveText('-12,345,678.90');
    const stockTotal = tables.locator('tbody > tr:has(th[scope="rowgroup"])').filter({ hasText: '股票' });
    await expect(stockTotal.locator('td').first()).toContainText('12,346,678.90');
    const summaries = tables.locator('tbody > tr:has(th[scope="rowgroup"]), [data-testid="asset-group-header"]');
    for (const summary of await summaries.all()) {
      const cells = summary.locator('th, td');
      await expect(cells).toHaveCount(6);
      await expect(cells.nth(1).locator('span')).toHaveText('元');
      await expect.poll(() => cells.nth(1).evaluate((cell) => {
        const amount = document.createRange();
        amount.selectNodeContents(cell.firstChild!);
        const amountBox = amount.getBoundingClientRect();
        const unitBox = cell.querySelector('span')!.getBoundingClientRect();
        return unitBox.top < amountBox.bottom && unitBox.bottom > amountBox.top;
      }), { message: '大类与子组合计金额及单位须在同一行' }).toBe(true);
      for (const index of [1, 2]) {
        await expect(cells.nth(index)).toHaveCSS('text-align', 'right');
      }
      for (const index of [3, 4, 5]) {
        await expect(cells.nth(index)).toBeEmpty();
      }
    }
    await expect(tables).toHaveCSS('table-layout', 'fixed');
    await page.evaluate(async () => { await document.fonts.ready; });
    const expectedNumericWidths = [140, 68, 140, 168, 140];
    await expect.poll(async () => {
      const reference = await columnBoxes(tables.getByRole('columnheader'));
      const rows = tables.locator('tbody > tr:has(th[scope="rowgroup"]), [data-testid="asset-group-header"], [data-testid="holding-product-row"]');
      const geometries = await Promise.all(
        Array.from({ length: await rows.count() }, (_, index) => columnBoxes(rows.nth(index).locator('th, td'))),
      );
      return reference.length === 6
        && expectedNumericWidths.every((width, index) => Math.abs(reference[index + 1].width - width) <= 1)
        && geometries.every((columns) => columns.length === 6 && columns.every((column, index) =>
          Math.abs(column.x - reference[index].x) <= 1 && Math.abs(column.width - reference[index].width) <= 1));
    }, { message: '所有分组产品行须与唯一表头共用列轨' }).toBe(true);

    // 组间轻分隔：上一组末行 border-b 被 TableBody tr:last-child 规则清零，
    // 子组头 border-t 须补回 1px（修复前为 0px）。
    const groupHeaders = tables.getByTestId('asset-group-header');
    expect(await groupHeaders.count(), '注入的第二地区组应产生多个子组头').toBeGreaterThanOrEqual(2);
    await expect.poll(async () => {
      const widths = await groupHeaders.evaluateAll((rows) =>
        rows.map((row) => getComputedStyle(row).borderTopWidth));
      return widths.length >= 2 && widths.every((width) => width === '1px');
    }, { message: '同大类多子组组头须有 1px 轻分隔' }).toBe(true);

    for (const width of [850, 900, 1024, 1280, 1440, 1920]) {
      await page.setViewportSize({ width, height: 900 });
      await expect.poll(async () => tables.evaluate((table, viewportWidth) => {
        const scroller = table.parentElement!;
        const productWidth = table.querySelector('thead th')!.getBoundingClientRect().width;
        const expectedOverflow = viewportWidth < 1024
          ? scroller.scrollWidth > scroller.clientWidth + 1
          : scroller.scrollWidth <= scroller.clientWidth + 1;
        const valuesFit = Array.from(table.querySelectorAll<HTMLTableCellElement>('[data-testid="holding-product-row"] td, tbody > tr:has(th[scope="rowgroup"]) td, [data-testid="asset-group-header"] td:not(:first-child)')).every((cell) => {
          if (cell.cellIndex === 0 || !cell.textContent?.trim()) return true;
          const range = document.createRange();
          range.selectNodeContents(cell);
          const ink = range.getBoundingClientRect();
          const box = cell.getBoundingClientRect();
          return ink.left >= box.left - 1 && ink.right <= box.right + 1 && cell.scrollWidth <= cell.clientWidth + 1;
        });
        return productWidth >= 279 && productWidth <= 385 && expectedOverflow && valuesFit
          && document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1;
      }, width), { message: `${width}px 仅统一账表可横滚，产品列受阅读宽度上限约束` }).toBe(true);
    }
  });

  test('桌面产品业绩：五档区间跨组同步，日涨幅、原因与口径浮层齐全（#992）', async ({ page }, testInfo) => {
    if (testInfo.project.name !== 'chromium') {
      // 移动卡明确不新增区间收益字段（#992 非目标）；同一查询的区间状态由桌面用例覆盖。
      test.skip(true, '功能确实缺：移动持仓卡不展示区间收益率，区间交互由桌面用例覆盖');
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    const requestedPeriods: string[] = [];
    await page.route('**/positions/portfolio/*/holdings/by-product?**', async (route) => {
      const period = new URL(route.request().url()).searchParams.get('return_period') ?? 'y1';
      requestedPeriods.push(period);
      const response = await route.fetch();
      const body = await response.json() as HoldingsByProductResponse;
      const values: Record<string, number> = { m1: 1.1, m3: 3.3, y1: 12.34, y3: 33.3, ytd: 5.67 };
      body.return_period = period as HoldingsByProductResponse['return_period'];
      body.products = body.products.map((product) => ({
        ...product,
        interval_return: product.product_code === 'CASH' ? null : values[period] ?? null,
        return_reason: product.product_code === 'CASH' ? 'not_applicable' : null,
        return_basis: 'accumulated',
        return_as_of: '2026-12-11',
        latest_value_date: '2026-12-11',
        daily_change_percent: product.product_code === 'CASH' ? null : 1.23,
        nav_lag_days: 0,
      }));
      await route.fulfill({ response, json: body });
    });

    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const tables = page.getByTestId('holding-product-table');
    await expect(tables.first()).toBeVisible({ timeout: 15_000 });
    const firstSelector = page.getByTestId('holding-return-period').first();
    await expect(firstSelector).toContainText('近1年');
    const firstReturn = page.getByTestId('holding-interval-return').first();
    await expect(firstReturn).toContainText('+12.34%');
    await expect(firstReturn.locator('span')).toHaveClass(/text-gain/);
    const dailyChange = page.getByTestId('holding-daily-change').first();
    await expect(dailyChange).toHaveText('+1.23%');
    await expect.poll(() => dailyChange.evaluate((element) => {
      const cell = element.closest('[data-testid="daily-profit-value"]');
      return cell ? getComputedStyle(element).color === getComputedStyle(cell).color : false;
    })).toBe(true);

    await firstSelector.click();
    const options = page.locator('[role="listbox"] [role="option"]');
    await expect(options).toHaveCount(5);
    await expect(options.allTextContents()).resolves.toEqual(['近1月', '近3月', '近1年', '近3年', '今年以来']);
    await page.getByRole('option', { name: '近3月', exact: true }).click();
    await expect.poll(() => requestedPeriods.at(-1)).toBe('m3');
    await expect(firstSelector).toContainText('近3月');
    await expect(page.getByTestId('holding-interval-return').first()).toContainText('+3.30%');
    await expect(tables).toHaveCount(1);
    await expect(page.getByTestId('holding-return-period')).toHaveCount(1);
    for (const [period, label, value] of [
      ['m1', '近1月', '+1.10%'],
      ['y1', '近1年', '+12.34%'],
      ['y3', '近3年', '+33.30%'],
      ['ytd', '今年以来', '+5.67%'],
    ]) {
      await firstSelector.click();
      await page.getByRole('option', { name: label, exact: true }).click();
      await expect.poll(() => requestedPeriods.includes(period)).toBe(true);
      await expect(firstSelector).toContainText(label);
      await expect(firstReturn).toContainText(value);
      const [triggerBox, headerBox] = await Promise.all([
        firstSelector.boundingBox(), tables.getByRole('columnheader').last().boundingBox(),
      ]);
      expect(triggerBox).not.toBeNull();
      expect(headerBox).not.toBeNull();
      expect(triggerBox!.x + triggerBox!.width, `${label}选择器不得越出末列表头`).toBeLessThanOrEqual(headerBox!.x + headerBox!.width);
    }

    const firstProductRow = page.getByTestId('holding-product-row').filter({ has: firstReturn }).first();
    const cashRow = page.getByTestId('holding-product-row').filter({ hasText: '可用现金' });
    await expect(cashRow.getByTestId('holding-interval-return')).toHaveCount(0);
    await expect(cashRow.getByTestId('holding-daily-change')).toHaveCount(0);
    await expect(firstProductRow.locator('td')).toHaveCount(6);

    const basisTrigger = page.getByRole('button', { name: '查看持仓产品业绩口径' }).first();
    const basisContent = page.getByTestId('info-tip-content');
    await openPopover(page, basisTrigger, basisContent);
    await expect(basisContent).toContainText('产品净值区间涨幅，不含投资人买卖时点');
    await page.keyboard.press('Escape');
    await expect(basisContent).toHaveCount(0);

    await firstReturn.click();
    const detail = page.getByTestId('holding-return-info');
    await expect(detail).toContainText('收益截止日：2026-12-11');
    await expect(detail).toContainText('最新行情日：2026-12-11');
    await expect(detail).toContainText('累计净值');
    await expect(detail).toContainText('持仓快照日：');
    await page.keyboard.press('Escape');
  });

  test('桌面历史不足显示占位与原因，不渲染 0%（#992）', async ({ page }, testInfo) => {
    if (testInfo.project.name !== 'chromium') {
      test.skip(true, '仅桌面新增区间列，移动卡不展示该字段');
    }
    await page.route('**/positions/portfolio/*/holdings/by-product?**', async (route) => {
      const response = await route.fetch();
      const body = await response.json() as HoldingsByProductResponse;
      body.products = body.products.map((product) => ({
        ...product,
        interval_return: null,
        return_reason: product.product_code === 'CASH' ? 'not_applicable' : 'history_insufficient',
        return_basis: 'accumulated',
        return_as_of: '2026-12-11',
        latest_value_date: '2026-12-11',
        daily_change_percent: null,
        nav_lag_days: 2,
      }));
      await route.fulfill({ response, json: body });
    });
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const trigger = page.getByTestId('holding-interval-return').first();
    await expect(trigger).toContainText('--');
    await expect(trigger).toContainText('历史不足');
    await expect(trigger).not.toContainText('0.00%');
    await trigger.click();
    await expect(page.getByTestId('holding-return-info')).toContainText('不以成立以来收益替代完整区间');
    await expect(page.getByTestId('holding-return-info')).toContainText('T-2 个交易日');
  });

  test('按产品视图：在途资金渲染，全部卡行级占比加总 = 100.0（§4 最大余数法）', async ({
    page,
  }, testInfo) => {
    const code = await setupInTransitPortfolio(page, testInfo);
    // gotoPortfolioDetail 的 code 刻意收窄为种子组合字面量，自建组合直导航 +
    // 同款就绪信号（页头 h1 可见）
    await page.goto(`/portfolio/${code}`);
    await page
      .getByRole('heading', { level: 1 })
      .first()
      .waitFor({ state: 'visible', timeout: 15_000 });

    const isMobile = testInfo.project.name === 'mobile';
    const productRows = page.getByTestId(isMobile ? 'holding-product-card' : 'holding-product-row');
    const inTransit = page.getByTestId(isMobile ? 'holding-intransit-card' : 'holding-intransit-row');
    await expect(productRows.first()).toBeVisible({ timeout: 10_000 });
    // T 日快照含 IN_TRANSIT_BUY 行 → 在途计市值；桌面落账表行，移动保留聚合卡。
    await expect(inTransit).toBeVisible();
    await expect(inTransit).toContainText(/\d+\.\d%/);

    if (isMobile) {
      await expect(inTransit).toContainText('占比');
      await expect(page.getByTestId('holding-intransit-row')).toHaveCount(0);
      // #1141：在途聚合去卡为分隔线行（页面底色、无圆角）
      await expect(inTransit).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
      await expect(inTransit).toHaveCSS('border-radius', '0px');
    } else {
      await expect(page.getByTestId('holding-intransit-card')).toHaveCount(0);
      const table = page.getByTestId('holding-product-table');
      await expect(table).toHaveCount(1);
      await expect(table.getByTestId('holding-intransit-row')).toHaveCount(1);
      // 在途行是单行 tbody：TableBody tr:last-child:border-0 不得抹掉其顶部轻分隔
      await expect(inTransit).toHaveCSS('border-top-width', '1px');
      await expect(page.getByTestId('holding-intransit-table')).toHaveCount(0);
      await expect(table.getByRole('columnheader')).toHaveCount(6);
      const productCells = table.getByTestId('holding-product-row').first().locator('td');
      const inTransitCells = inTransit.locator('td');
      await expect(productCells).toHaveCount(6);
      await expect(inTransitCells).toHaveCount(6);
      for (const emptyCol of [3, 4, 5]) {
        await expect(inTransitCells.nth(emptyCol)).toBeEmpty();
      }
      await expect.poll(async () => {
        const [productBoxes, inTransitBoxes] = await Promise.all([
          columnBoxes(productCells),
          columnBoxes(inTransitCells),
        ]);
        return (
          productBoxes.length === 6 &&
          inTransitBoxes.length === 6 &&
          inTransitBoxes.every(
            (box, index) =>
              Math.abs(box.x - productBoxes[index].x) <= 1 &&
              Math.abs(box.width - productBoxes[index].width) <= 1,
          )
        );
      }, { message: '在途资金须与产品账表同列轨' }).toBe(true);
    }

    const extractPercents = async (locator: Locator, labeled: boolean): Promise<number[]> => {
      const texts = labeled ? await locator.allInnerTexts() : await locator.allTextContents();
      return texts.map((t) => {
        const m = labeled ? /占比\s*([\d.]+)%/.exec(t) : /([\d.]+)%/.exec(t);
        expect(m, `行文本应含占比：${t}`).toBeTruthy();
        return Number(m![1]);
      });
    };
    const productPercents = isMobile
      ? await extractPercents(productRows, true)
      : await extractPercents(productRows.getByTestId('holding-ratio-value'), false);
    const inTransitPercents = isMobile
      ? await extractPercents(inTransit, true)
      : await extractPercents(inTransit.getByTestId('holding-ratio-value'), false);
    const all = [...productPercents, ...inTransitPercents];
    const sum = all.reduce((s, v) => s + v, 0);
    expect(Math.abs(sum - 100.0)).toBeLessThanOrEqual(0.05);
  });

  test('手动更新现金利息：组合与平台明细双端一致展示非零现金收益（#1181）', async ({
    page,
  }, testInfo) => {
    const code = isolatedPortfolioCode('E1181C', testInfo);
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const headers = await authHeaders(page);

    const today = toISODate(new Date());
    const year = Number(today.slice(0, 4));
    const calendars = await Promise.all(
      [year - 1, year, year + 1].map(async (y) => {
        const resp = await page.request.get(`/api/trading-calendar?year=${y}`, { headers });
        await expect(resp).toBeOK();
        return (await resp.json()) as { calendar_date: string; is_open: boolean }[];
      }),
    );
    const uptoToday = calendars
      .flat()
      .filter((d) => d.is_open)
      .map((d) => d.calendar_date)
      .sort()
      .filter((d) => d <= today);
    expect(uptoToday.length, '种子日历须覆盖今天之前的至少三个交易日').toBeGreaterThanOrEqual(3);
    const [apply, day1, day2] = uptoToday.slice(-3);

    const post = async <T = unknown>(path: string, data?: unknown): Promise<T> => {
      const resp = await page.request.post(path, { headers, data });
      await expect(resp, `${path} 返回 ${resp.status()} ${await resp.text()}`).toBeOK();
      return resp.json();
    };

    await post('/api/portfolios', { code, name: `现金利息 ${code}` });
    for (const [platform, amount] of [
      ['HBZQ', 10000],
      ['MYCF', 5000],
    ] as const) {
      const sub = await post<{ id: number }>('/api/subscriptions', {
        portfolio_code: code,
        investor_code: 'ADMIN',
        platform_code: platform,
        sub_type: 'subscribe',
        amount,
        apply_date: apply,
      });
      await post(`/api/subscriptions/${sub.id}/confirm`);
    }
    await post('/api/snapshots/generate', { portfolio_code: code, target_date: day1 });
    await post(`/api/positions/portfolio/${code}/cash-position`, {
      platform_code: 'HBZQ',
      cash_amount: 10025.5,
      update_date: day2,
    });
    await post(`/api/positions/portfolio/${code}/cash-position`, {
      platform_code: 'MYCF',
      cash_amount: 5010.0,
      update_date: day2,
    });
    await post('/api/snapshots/generate', { portfolio_code: code, target_date: day2 });

    const apiResp = await page.request.get(`/api/positions/portfolio/${code}/holdings/by-product`, {
      headers,
    });
    await expect(apiResp).toBeOK();
    const apiBody = (await apiResp.json()) as HoldingsByProductResponse;
    const apiCash = apiBody.products.find((p) => p.product_code === 'CASH');
    expect(apiCash?.cumulative_profit).toBe(35.5);
    expect(apiCash?.daily_profit).toBe(35.5);

    const isMobile = testInfo.project.name === 'mobile';
    const rowTestId = isMobile ? 'holding-product-card' : 'holding-product-row';

    await page.goto(`/portfolio/${code}`);
    await page.getByRole('heading', { level: 1 }).first().waitFor({ state: 'visible', timeout: 15_000 });
    const cashRow = page.getByTestId(rowTestId).filter({ hasText: '可用现金' });
    await expect(cashRow).toBeVisible({ timeout: 10_000 });
    await expect(cashRow.getByTestId('total-profit-value')).toHaveText('+35.50');
    await expect(cashRow.getByTestId('total-profit-value')).toHaveClass(/text-gain/);
    await expect(cashRow.getByTestId('daily-profit-value')).toHaveText('+35.50');
    await expect(cashRow.getByTestId('daily-profit-value')).toHaveClass(/text-gain/);
    if (isMobile) {
      await expect(cashRow.getByRole('button', { name: '查看累计收益说明' })).toHaveCount(0);
    } else {
      await expect(cashRow.getByTestId('holding-daily-change')).toHaveCount(0);
      await expect(cashRow.getByTestId('holding-interval-return')).toHaveCount(0);
    }

    for (const [platform, expected] of [
      ['HBZQ', '+25.50'],
      ['MYCF', '+10.00'],
    ] as const) {
      await page.goto(`/portfolio/${code}/platforms/${platform}`);
      const cashCard = page
        .getByTestId('platform-holdings-section')
        .getByTestId('platform-cash-card');
      await expect(cashCard).toBeVisible({ timeout: 10_000 });
      await expect(cashCard.getByTestId('total-profit-value')).toHaveText(expected);
      await expect(cashCard.getByTestId('total-profit-value')).toHaveClass(/text-gain/);
      await expect(cashCard.getByTestId('daily-profit-value')).toHaveText(expected);
      await expect(cashCard.getByTestId('daily-profit-value')).toHaveClass(/text-gain/);
    }
  });

  test('切换按平台视图：URL 写入 ?view=platform，桌面账表与移动平台卡字段齐全', async ({ page }, testInfo) => {
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    await expect(page.getByTestId('holdings-view-tabs')).toBeVisible({ timeout: 10_000 });

    await clickViewTab(page, 'platform');
    await expect(page).toHaveURL(/[?&]view=platform/);
    await expect(page.getByTestId('holdings-tab-platform')).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    const platformRow = platformHoldings(page).filter({ hasText: '华宝证券' });
    await expect(platformRow).toBeVisible();
    await expect(platformRow).toContainText('1 只产品');
    await expect(platformRow).toContainText('现金 ¥');
    if (testInfo.project.name === 'mobile') {
      await expect(platformRow).toContainText('持仓市值');
      await expect(platformRow).toContainText('持有收益');
      // #1141：平台卡去卡为分隔线行（页面底色、无圆角）
      await expect(platformRow).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
      await expect(platformRow).toHaveCSS('border-radius', '0px');
    } else {
      const table = page.getByTestId('holding-platform-table');
      await expect(table.getByRole('columnheader')).toHaveText([
        '平台',
        '市值',
        '占比',
        '持有收益',
        '产品与现金',
      ]);
      const headers = table.getByRole('columnheader');
      await expect(headers.first()).toHaveCSS('text-align', 'left');
      await expect(headers.nth(4)).toHaveCSS('text-align', 'left');
      for (const index of [1, 2, 3]) {
        await expect(headers.nth(index)).toHaveCSS('text-align', 'right');
      }
      await expect(page.getByTestId('platform-group-header')).toContainText('平台合计');
    }
  });

  test('深链 ?view=platform 直接进入按平台视图（URL 驱动，/m 重定向保参回归）', async ({
    page,
  }) => {
    // gotoPortfolioDetail 不带 query，深链场景刻意直导航 + 同款就绪信号（页头 h1 可见）
    await page.goto(`/portfolio/${E2E_ACTIVE}?view=platform`);
    await page
      .getByRole('heading', { level: 1 })
      .first()
      .waitFor({ state: 'visible', timeout: 15_000 });

    await expect(page).toHaveURL(/[?&]view=platform/);
    await expect(page.getByTestId('holdings-tab-platform')).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await expect(platformHoldings(page).first()).toBeVisible({
      timeout: 10_000,
    });
  });

  test('刷新后视图保持（URL 驱动），切回按产品后 view 参数移除', async ({ page }) => {
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    await expect(page.getByTestId('holdings-view-tabs')).toBeVisible({ timeout: 10_000 });

    await clickViewTab(page, 'platform');
    await expect(page).toHaveURL(/[?&]view=platform/);

    await page.reload();
    await expect(page.getByTestId('holdings-tab-platform')).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    await expect(platformHoldings(page).first()).toBeVisible();

    await clickViewTab(page, 'product');
    // router.replace 为异步：用轮询断言等 URL 收敛，不做即时 page.url() 快照
    await expect(page).toHaveURL((url) => !url.search.includes('view='));
    await expect(page
      .getByTestId('holding-product-card')
      .or(page.getByTestId('holding-product-row'))
      .first()).toBeVisible();
  });

  test('active 管理操作统一收进更多菜单，主页不再重复管理入口（#943 S4，双端）', async ({ page }, testInfo) => {
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    await expect(page.getByRole('link', { name: '申购赎回', exact: true })).toBeVisible();
    await expect(page.getByRole('link', { name: '调仓', exact: true })).toBeVisible();
    await expect(page.getByTestId('manage-links-card')).toHaveCount(0);

    await openPortfolioMoreMenu(page, testInfo);
    const menu = page.getByTestId('portfolio-more-menu');
    await expect(menu.locator('a')).toHaveText(['份额变动事件', '快照管理', '现金流水']);
    await expect(menu.getByRole('menuitem', { name: '申购赎回记录' })).toHaveCount(0);
    await expect(menu.getByRole('menuitem', { name: '调仓交易记录' })).toHaveCount(0);
    await expect(
      page.getByRole('menuitem', { name: '份额变动事件' }).or(page.getByRole('link', { name: '份额变动事件' })),
    ).toHaveCount(1);
    await expect(
      page.getByRole('menuitem', { name: '快照管理' }).or(page.getByRole('link', { name: '快照管理' })),
    ).toHaveCount(1);
    await expect(page.getByRole('link', { name: '持仓管理' })).toHaveCount(0);
    await page.keyboard.press('Escape');
    await expect(menu).toBeHidden();
  });

  test('draft/closed 更多菜单保留历史入口、快照与危险操作（#943 S4，双端）', async ({ page }, testInfo) => {
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const headers = await authHeaders(page);
    // `E943D` 与 portfolio-header-labels.spec.ts 同 prefix，须用 suffix 区分（'H' 为本 spec 专用）。
    const draftCode = isolatedPortfolioCode('E943D', testInfo, 'H');
    const draftResp = await page.request.post('/api/portfolios', {
      data: { code: draftCode, name: `更多菜单 draft ${draftCode}` },
      headers,
    });
    await expect(draftResp, `创建 draft 组合失败 ${draftResp.status()}`).toBeOK();

    const closedCode = isolatedPortfolioCode('E943C', testInfo, 'H');
    const closedResp = await page.request.post('/api/portfolios', {
      data: { code: closedCode, name: `更多菜单 closed ${closedCode}` },
      headers,
    });
    await expect(closedResp, `创建 closed 组合失败 ${closedResp.status()}`).toBeOK();
    await activatePortfolioViaApi(page, headers, closedCode);
    await closePortfolioViaApi(page, headers, closedCode);

    for (const code of [draftCode, closedCode]) {
      await page.goto(`/portfolio/${code}`);
      await page.getByTestId('page-header').waitFor({ state: 'visible', timeout: 15_000 });
      await expect(page.getByTestId('manage-links-card')).toHaveCount(0);
      await expect(page.getByRole('link', { name: '持仓管理' })).toHaveCount(0);
      await expect(
        page.getByRole('button', { name: code === draftCode ? '首次申购激活' : '重新激活' }),
      ).toBeVisible();
      await openPortfolioMoreMenu(page, testInfo);
      const menu = page.getByTestId('portfolio-more-menu');
      await expect(menu.locator('a')).toHaveText([
        '申购赎回记录',
        '调仓交易记录',
        '份额变动事件',
        '快照管理',
        '现金流水',
      ]);
      await expect(menu.getByText('危险操作')).toBeVisible();
      await expect(page.getByTestId(`portfolio-delete-${code}`)).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(menu).toBeHidden();
    }
  });

  test('draft 组合不渲染持仓明细区', async ({ page }, testInfo) => {
    // 自建 draft 组合而非复用种子 E2E_PORT 的草稿态：全量套件按 project-major 顺序
    // 执行，chromium 半区的 trade-buy-amount-linkage 用例 7 会经 API「申购+确认」
    // 激活共享种子 E2E_PORT，mobile 半区运行时它已是「活跃」（#636 CI 截图实证），
    // 依赖全局种子的 draft 断言会在 mobile 半区必红。按 share-change-cash-pay-date
    // 的自建组合模式造 fixture，code 区分 project/retry。本用例的空壳 draft 虽已可经
    // #820 的 DELETE 清理，但清理策略不变：残留由每轮重建的 E2E 库吸收，删除端点只在
    // portfolio-delete.spec.ts 的显式用例里被测到（不在每个夹具用例里顺手加清理动作）。
    const code = isolatedPortfolioCode('E595', testInfo);
    await gotoPortfolioDetail(page, E2E_PORT);
    const headers = await authHeaders(page);
    const createResp = await page.request.post('/api/portfolios', {
      data: { code, name: `draft 视图 ${code}` },
      headers,
    });
    await expect(createResp, `创建 draft 组合失败 ${createResp.status()}`).toBeOK();

    // gotoPortfolioDetail 的 code 刻意收窄为种子组合字面量，自建组合直导航 +
    // 同款就绪信号（页头 h1 可见）
    await page.goto(`/portfolio/${code}`);
    await page
      .getByRole('heading', { level: 1 })
      .first()
      .waitFor({ state: 'visible', timeout: 15_000 });

    await expect(page.getByText('组合尚未激活')).toBeVisible({ timeout: 10_000 });
    await expect(page.getByTestId('holdings-view-tabs')).toHaveCount(0);
  });
});
