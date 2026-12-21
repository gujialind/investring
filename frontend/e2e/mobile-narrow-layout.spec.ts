/**
 * #986 移动端窄屏：列表卡边距叠加、现金腿金额单行、长标签单行截断 + 点按内联展开。
 *
 * 仅 mobile project 生效；360 为主档、320 为压力档（per-describe test.use，不新增全局 project）。
 * 数据用 E2E_ACTIVE 种子：调仓页未筛选时两条买入各自成对、没有派生对手腿；按「已确认」
 * 筛选挡掉待确认基金腿后，其现金锚点会补出「↳ 买入 沪深300ETF（待确认）」派生对手子块。
 * 种子现金腿标签（「现金扣款 · 平台」）在 360/320 下应放得下整行——本 spec 正向断言其不截断、
 * 不渲染按钮；长标签场景只把对手腿的 product_name 替换成长产品名来复现「标签超过整行」的截断。
 * 另把对手基金腿的 fee 补成非零：种子 fee=0 时单段 nowrap「2,000.00 @ 4.1000」约 142px，
 * 320×125%（子块内容宽 196px）不会溢出，S1 的「片段各不越出子块」断言就失去判别力；
 * 补上「费 ¥12.34」后旧单段约 214px 必然越界。金额/份额/净值/日期取真实响应。
 */
import { test, expect, type Locator, type Page, type TestInfo } from '@playwright/test';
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

/** 夹具：已确认筛选响应中基金对手腿换成超长 product_name 并补非零 fee，其余字段取真实响应 */
const LONG_COUNTERPART_NAME =
  '华夏中证新能源汽车交易型开放式指数证券投资基金发起式联接A';

/**
 * 非零 fee 是 S1 的判别力前提（L2 二次评审）：种子两笔交易 fee=0，旧单段 nowrap
 * 「2,000.00 @ 4.1000」只有约 142px，320×125%（子块内容宽 196px）也不会溢出；
 * 补上「费 ¥12.34」后旧单段约 214px 必然越界，新实现拆成两个 nowrap 片段才可换行。
 */
const COUNTERPART_FEE = 12.34;

async function stubCounterpartFixture(page: Page): Promise<void> {
  await page.route('**/api/trades**', async (route) => {
    if (!/[?&]status=confirmed(&|$)/.test(route.request().url())) {
      await route.continue();
      return;
    }
    const response = await route.fetch();
    const body = (await response.json()) as {
      items?: Array<{
        paired_leg?: {
          product_code?: string;
          product_name?: string;
          fee?: number | null;
        } | null;
      }>;
    };
    let patched = 0;
    for (const item of body.items ?? []) {
      const leg = item.paired_leg;
      if (leg?.product_code && leg.product_code !== 'CASH') {
        leg.product_name = LONG_COUNTERPART_NAME;
        leg.fee = COUNTERPART_FEE;
        patched += 1;
      }
    }
    if (patched === 0) {
      throw new Error('对手腿夹具未命中基金对手腿：种子形态已退化');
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
 * 正向断言（spec §2.5 #6，L2 B1）：已知短标签（现金腿「现金扣款 · 平台」）内容宽度可独占整行，
 * 不得被压缩截断、不得渲染展开按钮；失败说明标签参与了错误优先序（先压标签再换行）。
 */
async function expectShortCashLabelCompact(page: Page): Promise<void> {
  const row = page.getByTestId('trade-cash-subrow').first();
  await expect(row).toBeVisible();
  const state = await row.evaluate((el) => {
    const control = el.querySelector<HTMLElement>(':scope > div, :scope > button');
    const label = control?.querySelector<HTMLElement>(':scope > span > span');
    return {
      hasButton: el.querySelector(':scope > button') !== null,
      truncated: label ? label.scrollWidth > label.clientWidth + 1 : false,
      text: (label?.textContent ?? '').trim(),
    };
  });
  expect(state.text, '现金腿标签文本应可见').not.toBe('');
  expect(state.truncated, '已知短标签不应被截断').toBe(false);
  expect(state.hasButton, '已知短标签不应渲染展开按钮').toBe(false);
}

/**
 * 反向断言：只有确实被截断的标签才渲染展开按钮（长标签行出现、短标签行不出现）。
 */
async function expectButtonOnlyOnTruncatedRows(page: Page): Promise<void> {
  const rows = await page.evaluate(() => {
    const nodes = Array.from(
      document.querySelectorAll<HTMLElement>(
        '[data-testid="trade-cash-subrow"], [data-testid="trade-counterpart-subrow"]',
      ),
    );
    return nodes.map((row) => {
      const control = row.querySelector<HTMLElement>(':scope > div, :scope > button');
      const label = control?.querySelector<HTMLElement>(':scope > span > span');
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

/**
 * 单个可换行片段的可视矩形必须落在子块内容区内。父级 scrollWidth 看不出向左溢出，
 * 故用 bounding box 双向核对（L2 N4）。
 */
async function expectFragmentContained(
  page: Page,
  testId: string,
  label: string,
): Promise<void> {
  const fragment = page.getByTestId(testId).first();
  await expect(fragment).toBeVisible();
  const metrics = await fragment.evaluate((el) => {
    const subrow = el.closest<HTMLElement>('[data-testid="trade-counterpart-subrow"]');
    const rect = el.getBoundingClientRect();
    const sub = subrow?.getBoundingClientRect();
    const style = subrow ? getComputedStyle(subrow) : null;
    return {
      left: rect.left,
      right: rect.right,
      subLeft: sub?.left ?? 0,
      subRight: sub?.right ?? 0,
      paddingLeft: style ? parseFloat(style.paddingLeft) : 0,
      paddingRight: style ? parseFloat(style.paddingRight) : 0,
    };
  });
  expect(metrics.left, `${label} 左缘不应越出子块内容区`).toBeGreaterThanOrEqual(
    metrics.subLeft + metrics.paddingLeft - 1,
  );
  expect(metrics.right, `${label} 右缘不应越出子块内容区`).toBeLessThanOrEqual(
    metrics.subRight - metrics.paddingRight + 1,
  );
}

/**
 * 「份额 @ 净值」与「费」是两个可换行 nowrap 片段（L2 S1），非零 fee 由夹具保证。
 * 两段各自不得越出子块内容区、子块整体不得横向溢出；旧实现的单段 nowrap 在
 * 320×125% 下约 214px > 196px，这里会同时因 fee 片段缺失与越界而红。
 */
async function expectCounterpartFragmentsContained(page: Page, label: string): Promise<void> {
  await expectFragmentContained(page, 'trade-counterpart-shares', `${label} 份额@净值`);
  const fee = page.getByTestId('trade-counterpart-fee').first();
  await expect(fee, '非零 fee 夹具应渲染费用片段').toBeVisible();
  await expect(fee, '费用片段不得以分隔符起行').toHaveText(/^费\s/);
  await expectFragmentContained(page, 'trade-counterpart-fee', `${label} 费用`);
  const subrowOverflow = await page
    .getByTestId('trade-counterpart-subrow')
    .first()
    .evaluate((el) => el.scrollWidth - el.clientWidth);
  expect(subrowOverflow, `${label} 子块不应横向溢出`).toBeLessThanOrEqual(1);
}

const PAGE_GEOMETRY = [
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
  // #1156 起快照页根容器不再叠加横向 padding，五页统一吃 MobileLayout 的 16px
  { sub: 'snapshots', content: 'snapshot-list-card-content', list: 'snapshot-card-list', cardX: 16 },
  { sub: 'cash-flows', content: 'cash-flow-list-card-content', list: 'cash-flow-cards', cardX: 16 },
] as const;

/** 五页列表外壳与页头同轴，记录卡保留自身内边距。 */
async function expectFivePageGeometry(page: Page): Promise<void> {
  for (const item of PAGE_GEOMETRY) {
    await gotoPortfolioSubpage(page, E2E_ACTIVE, item.sub);
    // 列表容器在空集时仍挂载（E2E_ACTIVE 无份额事件种子），只要求挂载，不断言有行
    await expect(page.getByTestId(item.list)).toBeAttached();

    const content = page.getByTestId(item.content);
    const geometry = await content.evaluate((el) => {
      const style = getComputedStyle(el);
      const section = el.parentElement!;
      const sectionStyle = getComputedStyle(section);
      return {
        paddingLeft: parseFloat(style.paddingLeft),
        paddingRight: parseFloat(style.paddingRight),
        contentX: el.getBoundingClientRect().x,
        sectionX: section.getBoundingClientRect().x,
        headingX: section.querySelector('h2')?.getBoundingClientRect().x ?? -1,
        sectionTag: section.tagName,
        radius: sectionStyle.borderRadius,
        background: sectionStyle.backgroundColor,
      };
    });
    expect(geometry.paddingLeft, `${item.sub} 列表内容不重复内缩`).toBe(0);
    expect(geometry.paddingRight, `${item.sub} 列表内容不重复内缩`).toBe(0);
    expect(Math.round(geometry.contentX), `${item.sub} 列表内容轴`).toBe(item.cardX);
    expect(Math.round(geometry.sectionX), `${item.sub} 列表分段轴`).toBe(item.cardX);
    expect(Math.round(geometry.headingX), `${item.sub} 区块标题轴`).toBe(item.cardX);
    expect(geometry.sectionTag, `${item.sub} 使用阅读分段`).toBe('SECTION');
    expect(geometry.radius, `${item.sub} 外壳无圆角`).toBe('0px');
    expect(geometry.background, `${item.sub} 外壳不覆盖页面底色`).toBe('rgba(0, 0, 0, 0)');
    await expectNoPageOverflow(page, `${item.sub} 页`);
  }

  // 记录卡落在页面内容轴，子块只增加记录卡自身的边框与内边距。
  await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
  const card = page.getByTestId('trade-card').first();
  const subRow = page.getByTestId('trade-cash-subrow').first();
  const cardX = (await card.boundingBox())?.x ?? -1;
  const subRowX = (await subRow.boundingBox())?.x ?? -1;
  expect(Math.round(cardX), 'FlowCard 左缘').toBe(16);
  expect(Math.round(subRowX), '子块左缘').toBe(29);
  await expect(card).toHaveCSS('padding-left', '12px');
  await expect(card).toHaveCSS('padding-right', '12px');
}

/**
 * 真实点击展开按钮（#986 L2 N3）：顶部 PageHeader 是 sticky，Playwright 的自动
 * 滚动对齐会把按钮送到视口顶部、被 header 盖住（320×125% 下必现）。这里自行把
 * 按钮滚到视口中部，确认顶边落在 header 之下，再用 mouse.click 在按钮中心真实点击。
 * 不用 dispatchEvent——那会绕过 hit-test，覆盖不到「用户能否点到」。
 */
async function clickToggleReal(page: Page, toggle: Locator): Promise<void> {
  await toggle.evaluate((el) => el.scrollIntoView({ block: 'center', inline: 'nearest' }));
  const header = page.getByTestId('page-header');
  const headerBox = (await header.count()) > 0 ? await header.boundingBox() : null;
  const minY = (headerBox?.y ?? 0) + (headerBox?.height ?? 0) + 4;
  let box = await toggle.boundingBox();
  if (!box) throw new Error('展开按钮不可见，无法真实点击');
  if (box.y < minY) {
    // 向上滚 = 内容下移，把按钮顶边让到 sticky header 之下（scrollBy 会自行钳制）。
    await page.evaluate((delta) => window.scrollBy(0, delta), box.y - minY);
    box = await toggle.boundingBox();
    if (!box) throw new Error('展开按钮不可见，无法真实点击');
  }
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
}

async function expectTruncatedLabelExpandable(page: Page): Promise<void> {
  const row = truncatedCounterpartRow(page);
  const toggle = row.getByRole('button');
  await expect(toggle).toBeVisible();
  const label = row.locator('button > span > span').first();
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
  await clickToggleReal(page, toggle);
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  const full = row.getByTestId('trade-counterpart-subrow-full');
  await expect(full).toBeVisible();
  await expect(full).toHaveText(labelText);

  await toggle.focus();
  await page.keyboard.press('Escape');
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(full).toBeHidden();
  await expect(toggle).toBeFocused();

  // 键盘回到按钮时保留 focus-visible ring（自绘元素等价焦点反馈，visual-spec §7）。
  await page.keyboard.press('Tab');
  await page.keyboard.press('Shift+Tab');
  await expect(toggle).toBeFocused();
  expect(
    await toggle.evaluate((el) => getComputedStyle(el).boxShadow),
    '展开按钮应有 focus-visible ring',
  ).not.toBe('none');
}

test.describe('移动端窄屏布局（#986，360px）', () => {
  test.use({ viewport: { width: 360, height: 800 } });

  test('调仓：现金腿金额单行 + 长标签截断展开 + 无横溢', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '仅移动端窄屏');
    await stubCounterpartFixture(page);
    await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
    await expect(page.getByTestId('trade-card-list')).toBeVisible();

    await expectNoPageOverflow(page, '调仓页');
    await expectCashAmountSingleLine(page);
    await expectShortCashLabelCompact(page);
    await expectButtonOnlyOnTruncatedRows(page);

    await filterTradesConfirmed(page, testInfo);
    await expectNoPageOverflow(page, '调仓页（已确认筛选）');
    await expectShortCashLabelCompact(page);
    await expectTruncatedLabelExpandable(page);
    await expectButtonOnlyOnTruncatedRows(page);
    await expectCounterpartFragmentsContained(page, '调仓页');

    // 行容器自身不得因长标签溢出（截断只在视觉层）
    const row = truncatedCounterpartRow(page);
    const rowOverflow = await row.evaluate((el) => el.scrollWidth - el.clientWidth);
    expect(rowOverflow, '对手腿子块不应横向溢出').toBeLessThanOrEqual(1);
  });

  test('五页列表通栏阅读轴与记录边界几何核对', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '仅移动端窄屏');
    await expectFivePageGeometry(page);
  });

  test('125% 字号：无横溢 + 金额单行 + 长标签可展开', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '仅移动端窄屏');
    await stubCounterpartFixture(page);
    await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
    await setNavTextScale(page, 125);
    await page.evaluate(() => document.fonts.ready.then(() => undefined));
    await filterTradesConfirmed(page, testInfo);

    await expectNoPageOverflow(page, '调仓页（125% 字号）');
    await expectCashAmountSingleLine(page);
    await expectShortCashLabelCompact(page);
    await expectTruncatedLabelExpandable(page);
    await expectButtonOnlyOnTruncatedRows(page);
    await expectCounterpartFragmentsContained(page, '调仓页（125% 字号）');
  });
});

test.describe('移动端窄屏压力档（#986，320px）', () => {
  test.use({ viewport: { width: 320, height: 800 } });

  test('调仓：无横溢 + 现金腿金额单行 + 截断标签可展开', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '仅移动端窄屏');
    await stubCounterpartFixture(page);
    await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
    await filterTradesConfirmed(page, testInfo);
    await expectNoPageOverflow(page, '调仓页（320px）');
    await expectCashAmountSingleLine(page);
    await expectShortCashLabelCompact(page);
    await expectTruncatedLabelExpandable(page);
    await expectButtonOnlyOnTruncatedRows(page);
    await expectCounterpartFragmentsContained(page, '调仓页（320px）');
  });

  test('125% 字号：无横溢 + 金额单行 + 长标签可展开', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '仅移动端窄屏');
    await stubCounterpartFixture(page);
    await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
    await setNavTextScale(page, 125);
    await page.evaluate(() => document.fonts.ready.then(() => undefined));
    await filterTradesConfirmed(page, testInfo);

    await expectNoPageOverflow(page, '调仓页（320px，125% 字号）');
    await expectCashAmountSingleLine(page);
    await expectShortCashLabelCompact(page);
    await expectTruncatedLabelExpandable(page);
    await expectButtonOnlyOnTruncatedRows(page);
    await expectCounterpartFragmentsContained(page, '调仓页（320px，125% 字号）');
  });

  test('五页列表通栏阅读轴与记录边界几何核对', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '仅移动端窄屏');
    await expectFivePageGeometry(page);
  });
});
