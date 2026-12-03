/**
 * #986 移动端窄屏：列表卡边距叠加、现金腿金额单行、长标签单行截断 + 点按内联展开。
 *
 * 仅 mobile project 生效；360 为主档、320 为压力档（per-describe test.use，不新增全局 project）。
 * 数据用 E2E_ACTIVE 种子：调仓页未筛选时两条买入各自成对、没有派生对手腿；按「已确认」
 * 筛选挡掉待确认基金腿后，其现金锚点会补出「↳ 买入 沪深300ETF（待确认）」派生对手子块。
 * 种子里的产品名在 360 下仍放得进整行（标签不再被右侧槽挤压），故本 spec 只把该对手腿的
 * product_name 替换成长产品名来复现「标签超过整行」的截断场景；结对手续、状态与金额取真实响应。
 * 短标签不渲染按钮的分支由实现保证（仅整行宽度也放不下时才渲染按钮）。
 */
import { test, expect, type Page, type TestInfo } from '@playwright/test';
import {
  E2E_ACTIVE,
  closeFilterPanelIfMobile,
  expectSingleLine,
  gotoPortfolioSubpage,
  openFilterPanelIfMobile,
  openPopover,
  setNavTextScale,
  settlePopovers,
} from './helpers';

/** 长标签夹具：只替换已确认筛选响应中基金对手腿的 product_name，其余字段取真实响应 */
const LONG_COUNTERPART_NAME =
  '华夏中证新能源汽车交易型开放式指数证券投资基金发起式联接A';

async function stubLongCounterpartName(page: Page): Promise<void> {
  await page.route('**/api/trades**', async (route) => {
    if (!/[?&]status=confirmed(&|$)/.test(route.request().url())) {
      await route.continue();
      return;
    }
    const response = await route.fetch();
    const body = (await response.json()) as {
      items?: Array<{
        paired_leg?: { product_code?: string; product_name?: string } | null;
      }>;
    };
    let patched = 0;
    for (const item of body.items ?? []) {
      const leg = item.paired_leg;
      if (leg?.product_code && leg.product_code !== 'CASH') {
        leg.product_name = LONG_COUNTERPART_NAME;
        patched += 1;
      }
    }
    if (patched === 0) {
      throw new Error('长标签夹具未命中基金对手腿：种子形态已退化');
    }
    await route.fulfill({ response, json: body });
  });
}

/**
 * 未筛选态两个调仓（已确认买入 + 待确认买入）都成对出现真实现金腿，`sub_` 组申赎腿不补对手，
 * 故屏上派生对手子块为 0。截断展开只在派生对手子块（产品全名 + 状态）上出现，这里按
 * status=confirmed 把待确认基金腿挡在结果集外，留下它的现金锚点补出「↳ 买入 …（待确认）」，
 * 形态与 `trade-cash-pairing.spec.ts`「筛已确认：现金锚点行补出基金对手腿」同源。
 */
async function filterTradesConfirmed(page: Page, testInfo: TestInfo): Promise<void> {
  await openFilterPanelIfMobile(page, testInfo);
  const query = page.waitForResponse(
    (r) =>
      r.url().includes('/api/trades') &&
      /[?&]status=confirmed(&|$)/.test(r.url()) &&
      r.status() === 200,
    { timeout: 10_000 },
  );
  const statusTrigger = page.getByRole('combobox').filter({ hasText: '全部状态' });
  const option = page.getByRole('option', { name: '已确认' });
  await openPopover(page, statusTrigger, option);
  await option.click({ timeout: 10_000 });
  await settlePopovers(page);
  await closeFilterPanelIfMobile(page, testInfo);
  await query;
}

async function pageOverflowX(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
}

async function expectNoPageOverflow(page: Page, label: string): Promise<void> {
  expect(await pageOverflowX(page), `${label}不应横向溢出`).toBeLessThanOrEqual(1);
}

/** 派生对手腿中「确已截断」的那一行（种子标签足够长，应至少命中一条） */
function truncatedCounterpartRow(page: Page) {
  return page
    .getByTestId('trade-counterpart-subrow')
    .filter({ has: page.getByRole('button') })
    .first();
}

async function expectCashAmountSingleLine(page: Page): Promise<void> {
  const amount = page.getByTestId('trade-cash-amount').first();
  await expect(amount).toBeVisible();
  const metrics = await expectSingleLine(amount, '现金腿金额', { nowrap: true });
  expect(metrics.scrollWidth, '现金腿金额不应被拆行或横向溢出').toBeLessThanOrEqual(
    metrics.clientWidth,
  );
}

/**
 * 反向断言（spec §2.5 #6）：只有确实被截断的标签才渲染展开按钮。
 * 种子里的现金腿金额较宽，现金子块自身也可能被截断，无法稳定提供「短标签即紧凑行」样本，
 * 故按 spec 允诺的替代形式逐行核对「截断 ⇔ 有按钮」。
 */
async function expectButtonOnlyOnTruncatedRows(page: Page): Promise<void> {
  const rows = await page.evaluate(() => {
    const nodes = Array.from(
      document.querySelectorAll<HTMLElement>(
        '[data-testid="trade-cash-subrow"], [data-testid="trade-counterpart-subrow"]',
      ),
    );
    return nodes.map((row) => {
      const control = row.querySelector<HTMLElement>(':scope > button, :scope > div');
      const label = control?.querySelector<HTMLElement>(':scope > span');
      return {
        truncated: label ? label.scrollWidth > label.clientWidth + 1 : false,
        hasButton: row.querySelector(':scope > button') !== null,
      };
    });
  });
  expect(rows.length, '调仓页应至少有一个子块').toBeGreaterThan(0);
  for (const item of rows) {
    expect(item.hasButton, '仅当标签确实被截断时才渲染展开按钮').toBe(item.truncated);
  }
}

async function expectTruncatedLabelExpandable(page: Page): Promise<void> {
  const row = truncatedCounterpartRow(page);
  const toggle = row.getByRole('button');
  await expect(toggle).toBeVisible();
  const label = row.locator('button > span').first();
  await expect(label).toHaveCSS('white-space', 'nowrap');
  await expect(label).toHaveCSS('text-overflow', 'ellipsis');
  const width = await label.evaluate((el) => ({
    scroll: el.scrollWidth,
    client: el.clientWidth,
  }));
  expect(width.scroll, '标签应确实被截断（全称宽于可视宽）').toBeGreaterThan(width.client);
  const labelText = ((await label.textContent()) ?? '').trim();
  expect(labelText.length).toBeGreaterThan(0);

  const box = await toggle.boundingBox();
  expect(box?.height ?? 0, '截断行触控高度 ≥44px').toBeGreaterThanOrEqual(44);
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  const full = row.getByTestId('trade-counterpart-subrow-full');
  await expect(full).toBeVisible();
  await expect(full).toHaveText(labelText);

  await toggle.focus();
  await page.keyboard.press('Escape');
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(full).toBeHidden();
  await expect(toggle).toBeFocused();
}

test.describe('移动端窄屏布局（#986，360px）', () => {
  test.use({ viewport: { width: 360, height: 800 } });

  test('调仓：现金腿金额单行 + 长标签截断展开 + 无横溢', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '仅移动端窄屏');
    await stubLongCounterpartName(page);
    await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
    await expect(page.getByTestId('trade-card-list')).toBeVisible();

    await expectNoPageOverflow(page, '调仓页');
    await expectCashAmountSingleLine(page);
    await expectButtonOnlyOnTruncatedRows(page);

    await filterTradesConfirmed(page, testInfo);
    await expectNoPageOverflow(page, '调仓页（已确认筛选）');
    await expectTruncatedLabelExpandable(page);
    await expectButtonOnlyOnTruncatedRows(page);

    // 行容器自身不得因长标签溢出（截断只在视觉层）
    const row = truncatedCounterpartRow(page);
    const rowOverflow = await row.evaluate((el) => el.scrollWidth - el.clientWidth);
    expect(rowOverflow, '对手腿子块不应横向溢出').toBeLessThanOrEqual(1);
  });

  test('五页列表 CardContent 移动端 p-3 几何核对', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '仅移动端窄屏');
    const pages = [
      { sub: 'trades', content: 'trade-list-card-content', list: 'trade-card-list', cardX: 16 },
      {
        sub: 'subscriptions',
        content: 'subscription-list-card-content',
        list: 'subscription-card-list',
        cardX: 16,
      },
      {
        sub: 'share-change-events',
        content: 'event-list-card-content',
        list: 'event-card-list',
        cardX: 16,
      },
      // 快照页根容器自带 p-4（其余四页只吃 MobileLayout 的 p-4），Card 左缘因此恒为 32；
      // 这是 #986 之前就存在的差异，本单只改 CardContent，不顺手改根容器
      { sub: 'snapshots', content: 'snapshot-list-card-content', list: 'snapshot-card-list', cardX: 32 },
      { sub: 'cash-flows', content: 'cash-flow-list-card-content', list: 'cash-flow-cards', cardX: 16 },
    ] as const;

    for (const item of pages) {
      await gotoPortfolioSubpage(page, E2E_ACTIVE, item.sub);
      // 列表容器在空集时仍挂载（E2E_ACTIVE 无份额事件种子），只要求挂载，不断言有行
      await expect(page.getByTestId(item.list)).toBeAttached();

      const content = page.getByTestId(item.content);
      const geometry = await content.evaluate((el) => {
        const style = getComputedStyle(el);
        return {
          paddingLeft: parseFloat(style.paddingLeft),
          paddingRight: parseFloat(style.paddingRight),
          cardX: el.parentElement?.getBoundingClientRect().x ?? -1,
        };
      });
      expect(geometry.paddingLeft, `${item.sub} 列表卡内容左内边距`).toBe(12);
      expect(geometry.paddingRight, `${item.sub} 列表卡内容右内边距`).toBe(12);
      expect(Math.round(geometry.cardX), `${item.sub} 列表 Card 左缘`).toBe(item.cardX);
      await expectNoPageOverflow(page, `${item.sub} 页`);
    }

    // FlowCard 与子块的实际左缘：main p-4(16) + 卡边框 1 + CardContent p-3(12) = 29；
    // 子块再进 FlowCard 的边框 1 + p-3(12) = 42。
    await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
    const card = page.getByTestId('trade-card').first();
    const subRow = page.getByTestId('trade-cash-subrow').first();
    const cardX = (await card.boundingBox())?.x ?? -1;
    const subRowX = (await subRow.boundingBox())?.x ?? -1;
    expect(Math.round(cardX), 'FlowCard 左缘').toBe(29);
    expect(Math.round(subRowX), '子块左缘').toBe(42);
  });

  test('125% 字号：无横溢 + 金额单行 + 长标签可展开', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '仅移动端窄屏');
    await stubLongCounterpartName(page);
    await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
    await setNavTextScale(page, 125);
    await page.evaluate(() => document.fonts.ready.then(() => undefined));
    await filterTradesConfirmed(page, testInfo);

    await expectNoPageOverflow(page, '调仓页（125% 字号）');
    await expectCashAmountSingleLine(page);
    await expectTruncatedLabelExpandable(page);
    await expectButtonOnlyOnTruncatedRows(page);
  });
});

test.describe('移动端窄屏压力档（#986，320px）', () => {
  test.use({ viewport: { width: 320, height: 800 } });

  test('调仓：无横溢 + 现金腿金额单行 + 截断标签可展开', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '仅移动端窄屏');
    await stubLongCounterpartName(page);
    await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
    await filterTradesConfirmed(page, testInfo);
    await expectNoPageOverflow(page, '调仓页（320px）');
    await expectCashAmountSingleLine(page);
    await expectTruncatedLabelExpandable(page);
    await expectButtonOnlyOnTruncatedRows(page);
  });
});
