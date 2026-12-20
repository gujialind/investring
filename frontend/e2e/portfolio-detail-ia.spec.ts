import { test, expect, type Locator, type Page } from '@playwright/test';
import type { Subscription } from '../src/types/subscription';
import type { Trade } from '../src/types/trade';
import type { ShareChangeEvent } from '../src/types/share-change-event';
import {
  activatePortfolioViaApi,
  createPortfolioViaApi,
  dialogByTitle,
  E2E_ACTIVE,
  gotoPortfolioDetail,
  isolatedPortfolioCode,
  nearestTradingDay,
  openAppAndAuth,
  openFilterPanelIfMobile,
  portfolioPath,
} from './helpers';

type PendingKind = 'subscription' | 'trade' | 'event';
const PENDING_PATHS = {
  subscription: '/api/subscriptions',
  trade: '/api/trades',
  event: '/api/share-change-events',
} as const;
const PENDING_SUBPAGES = {
  subscription: 'subscriptions',
  trade: 'trades',
  event: 'share-change-events',
} as const;
const PENDING_KINDS = Object.keys(PENDING_PATHS) as PendingKind[];

interface PendingList<T> {
  items: T[];
  total?: number;
  error?: string;
}
interface PendingLists {
  subscription: PendingList<Subscription>;
  trade: PendingList<Trade>;
  event: PendingList<ShareChangeEvent>;
}

function emptyPendingLists(): PendingLists {
  return { subscription: { items: [] }, trade: { items: [] }, event: { items: [] } };
}

/** 仅用于读侧展示边界；旧日期刻意超出默认一年，绝不提交这些记录或伪造确认响应。 */
function pendingPreviewFixtures(): PendingLists {
  return {
    subscription: { items: [
      {
        id: 992001, portfolio_code: E2E_ACTIVE, investor_code: 'ADMIN', platform_code: 'HBZQ',
        sub_type: 'subscribe', amount: 1234.567, apply_date: '2020-01-02', status: 'pending',
      },
      {
        id: 992002, portfolio_code: E2E_ACTIVE, investor_code: 'ADMIN', platform_code: 'HBZQ',
        sub_type: 'redeem', shares: 12345.6789, apply_date: '2020-01-03', status: 'pending',
      },
    ] },
    trade: { items: [
      {
        id: 992001, portfolio_code: E2E_ACTIVE, product_code: '510300.SH', market: 'CN_EXCHANGE',
        product_name: '沪深300ETF', platform_code: 'HBZQ', trade_type: 'buy',
        amount: 2345.678, fee: 0, trade_date: '2020-01-06', status: 'pending',
      },
      {
        id: 992002, portfolio_code: E2E_ACTIVE, product_code: '510500.SH', market: 'CN_EXCHANGE',
        product_name: '中证500ETF', platform_code: 'HBZQ', trade_type: 'sell',
        shares: 8933.891, fee: 0, trade_date: '2020-01-07', status: 'pending',
      },
      {
        id: 992003, portfolio_code: E2E_ACTIVE, product_code: 'CASH', platform_code: 'MYCF',
        transfer_group: '0123456789ab', trade_type: 'buy', amount: 345.678, shares: 999,
        fee: 0, trade_date: '2020-01-08', confirm_date: '2020-01-10', status: 'pending',
      },
    ] },
    event: { items: [
      {
        id: 992001, portfolio_code: E2E_ACTIVE, product_code: '000300.OF', market: 'CN_OTC',
        product_name: '场外测试基金', platform_code: 'HBZQ', event_type: 'cash_dividend',
        entitlement_date: '2020-01-08', ex_date: '2020-01-09', status: 'pending',
        entitlement_shares: 1000, div_cash: 0.1, dividend_amount: null,
      },
    ] },
  };
}

function pendingRows(page: Page, kind: PendingKind) {
  return page.getByTestId('portfolio-pending-transactions')
    .locator(`[data-testid="portfolio-pending-transaction"][data-kind="${kind}"]`);
}

/** portfolioPath 恒返回桌面路径；mobile project 经 proxy 落 /m，href/URL 断言须带同前缀。 */
function detailPrefix(page: Page): string {
  return new URL(page.url()).pathname.startsWith('/m/') ? '/m' : '';
}

/** 只拦详情页 GET 列表；子页读取交给后续 route.fetch/真实后端，所有处理端点均不拦截。 */
async function mockPendingPreview(page: Page, lists: PendingLists) {
  const requests: Record<PendingKind, URL[]> = { subscription: [], trade: [], event: [] };
  const detailPath = portfolioPath(E2E_ACTIVE);
  for (const kind of PENDING_KINDS) {
    await page.route((url) => url.pathname === PENDING_PATHS[kind], async (route) => {
      const url = new URL(route.request().url());
      const pathname = new URL(page.url()).pathname;
      if (route.request().method() !== 'GET' ||
          (pathname !== detailPath && pathname !== `/m${detailPath}`) ||
          url.searchParams.get('portfolio_code') !== E2E_ACTIVE) {
        await route.fallback();
        return;
      }
      requests[kind].push(url);
      const list = lists[kind];
      if (list.error) {
        await route.fulfill({
          status: 500, json: { detail: { error: 'INTERNAL', message: list.error } },
        });
        return;
      }
      const total = list.total ?? list.items.length;
      await route.fulfill({ json: {
        items: list.items, total, page: 1, page_size: 5,
        total_groups: total, total_pages: Math.ceil(total / 5),
      } });
    });
  }
  return requests;
}

async function expectSectionOrder(page: Page, expected: string[]) {
  const selector = expected.map((id) => `[data-testid="${id}"]`).join(',');
  await expect.poll(async () =>
    page.locator(selector).evaluateAll((elements, ids) => {
      const byId = new Map(elements.map((element) => [
        element.getAttribute('data-testid'),
        element.getBoundingClientRect(),
      ]));
      const rects = ids.map((id) => byId.get(id));
      if (rects.some((rect) => !rect || rect.height === 0)) return false;
      return rects.every((rect, index) =>
        index === 0 || rect!.top >= rects[index - 1]!.bottom - 1,
      );
    }, expected),
  ).toBe(true);
  for (const id of expected) {
    await expect(page.getByTestId(id)).toBeVisible();
  }
}

async function expectLedgerSurface(root: Locator) {
  await expect(root).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  await expect(root).toHaveCSS('border-radius', '0px');
  await expect(root).toHaveCSS('box-shadow', 'none');
}

test('活跃组合详情：双端账本连续纵滚，移动单列同序且无桌面入口', async ({
  page,
}, testInfo) => {
  await gotoPortfolioDetail(page, E2E_ACTIVE);
  const stats = page.getByTestId('portfolio-detail-stats');
  await expect(stats.getByRole('heading', { name: '组合摘要', exact: true })).toBeVisible();
  await expect(stats.getByRole('heading', { name: '财务摘要', exact: true })).toHaveCount(0);
  for (const root of [
    stats.locator(':scope > :first-child'),
    page.getByTestId('asset-composition-card'),
    page.getByTestId('portfolio-nav-trend-card'),
    page.getByTestId('portfolio-detail-performance').locator(':scope > :first-child'),
    page.getByTestId('portfolio-pending-transactions'),
    page.getByTestId('portfolio-info-card'),
  ]) {
    await expect(root).toHaveCSS('border-top-width', '1px');
  }
  await expect(page.getByTestId('portfolio-holdings')).toHaveCSS('border-top-width', '2px');
  await expect(page.getByTestId('portfolio-stat-grid')).toHaveCSS('border-top-width', '0px');
  await expect(page.getByTestId('portfolio-stat-grid')).toHaveCSS('border-bottom-width', '1px');
  if (testInfo.project.name === 'chromium') {
    const ledger = page.getByTestId('portfolio-detail-ledger');
    const holdings = page.getByTestId('portfolio-detail-holdings');
    const table = holdings.getByTestId('holding-product-table');
    const performanceRoot = page.getByTestId('portfolio-detail-performance')
      .locator(':scope > :first-child');
    const columnIds = [
      'portfolio-detail-stats',
      'portfolio-detail-holdings',
      'portfolio-detail-performance',
      'portfolio-detail-pending',
      'portfolio-detail-info',
    ];
    await expect(table).toBeVisible({ timeout: 15_000 });

    for (const width of [1024, 1280, 1440, 1920]) {
      await page.setViewportSize({ width, height: 900 });
      await expect(ledger).toHaveCount(1);
      await expect(page.getByTestId('portfolio-detail-aside')).toHaveCount(0);
      await expect(page.getByTestId('portfolio-detail-main-column')).toHaveCount(0);
      for (const id of [...columnIds, 'portfolio-detail-assets', 'portfolio-detail-nav']) {
        await expect(ledger.getByTestId(id)).toHaveCount(1);
      }
      for (const id of ['portfolio-detail-assets', 'portfolio-detail-nav']) {
        await expectSectionOrder(page, [columnIds[0], id, ...columnIds.slice(1)]);
      }

      await expect(holdings.locator('table')).toHaveCount(1);
      await expect(table).toHaveCount(1);
      await expect(table.locator('thead')).toHaveCount(1);
      await expect(table.getByRole('columnheader')).toHaveCount(6);
      for (const root of [
        page.getByTestId('asset-composition-card'),
        page.getByTestId('portfolio-nav-trend-card'),
        page.getByTestId('portfolio-holdings'),
        performanceRoot,
        page.getByTestId('portfolio-info-card'),
      ]) {
        await expectLedgerSurface(root);
      }

      await expect.poll(() => page.evaluate((ids) => {
        const rect = (id: string) => document.querySelector(`[data-testid="${id}"]`)!.getBoundingClientRect();
        const ledger = rect('portfolio-detail-ledger');
        const assets = rect('portfolio-detail-assets');
        const nav = rect('portfolio-detail-nav');
        return {
          fullWidth: ids.every((id) => {
            const section = rect(id);
            return Math.abs(section.left - ledger.left) <= 1 &&
              Math.abs(section.right - ledger.right) <= 1;
          }),
          chartsSideBySide: Math.abs(assets.top - nav.top) <= 1 && assets.right <= nav.left + 1,
          documentFits: document.documentElement.scrollWidth - document.documentElement.clientWidth <= 1,
        };
      }, columnIds)).toEqual({
        fullWidth: true,
        chartsSideBySide: true,
        documentFits: true,
      });
    }

    await page.setViewportSize({ width: 1280, height: 600 });
    await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0);
    for (const root of [performanceRoot, page.getByTestId('portfolio-info-card')]) {
      await expect.poll(() => root.evaluate((element) => {
        const constrained = [];
        // 检查组件根及直到账本外层的祖先，避免透明 wrapper 掩盖内滚或 sticky。
        for (let node: Element | null = element; node; node = node.parentElement) {
          const style = getComputedStyle(node);
          if (style.overflowY !== 'visible' || ['sticky', 'fixed'].includes(style.position)) {
            constrained.push({
              id: node.getAttribute('data-testid') ?? node.tagName,
              position: style.position,
              overflowY: style.overflowY,
            });
          }
          if (node.getAttribute('data-testid') === 'portfolio-detail-ledger') break;
        }
        return constrained;
      })).toEqual([]);
    }
    const scrollIds = ['portfolio-detail-performance', 'portfolio-detail-info'];
    const before = await page.evaluate((ids) => ({
      scrollY: window.scrollY,
      tops: ids.map((id) => document.querySelector(`[data-testid="${id}"]`)!.getBoundingClientRect().top),
      scrollHeight: document.documentElement.scrollHeight,
      clientHeight: document.documentElement.clientHeight,
    }), scrollIds);
    expect(before.scrollHeight, '低高视口应由整页承接纵向滚动').toBeGreaterThan(before.clientHeight);
    await page.evaluate(() => window.scrollBy({ top: 300, behavior: 'instant' }));
    await expect.poll(() => page.evaluate(({ ids, tops, scrollY }) => {
      const delta = window.scrollY - scrollY;
      return delta > 0 && ids.every((id, index) =>
        Math.abs(document.querySelector(`[data-testid="${id}"]`)!.getBoundingClientRect().top - tops[index] + delta) <= 1,
      );
    }, { ids: scrollIds, tops: before.tops, scrollY: before.scrollY })).toBe(true);
    for (const id of scrollIds) {
      const section = page.getByTestId(id);
      await section.scrollIntoViewIfNeeded();
      await expect(section).toBeInViewport();
    }
    expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
  } else {
    await expectSectionOrder(page, [
      'portfolio-detail-stats',
      'portfolio-detail-assets',
      'portfolio-detail-nav',
      'portfolio-detail-holdings',
      'portfolio-detail-performance',
      'portfolio-detail-pending',
      'portfolio-info-card',
    ]);
    await expect(page.getByTestId('portfolio-detail-links')).toHaveCount(0);

    // 移动与桌面同构账本：透明底、无圆角无投影，分段线按主次分层。
    await expect(page.getByTestId('portfolio-detail-ledger')).toHaveCount(1);
    const sectionRoots = [
      page.getByTestId('portfolio-detail-stats').locator(':scope > :first-child'),
      page.getByTestId('asset-composition-card'),
      page.getByTestId('portfolio-nav-trend-card'),
      page.getByTestId('portfolio-holdings'),
      page.getByTestId('portfolio-detail-performance').locator(':scope > :first-child'),
      page.getByTestId('portfolio-pending-transactions'),
      page.getByTestId('portfolio-info-card'),
    ];
    for (const root of sectionRoots) {
      await expectLedgerSurface(root);
    }
    const mobileViewport = page.viewportSize()!;
    for (const width of [360, 390, 430]) {
      await page.setViewportSize({ width, height: 844 });
      await expect.poll(() => page.getByTestId('portfolio-detail-ledger').evaluate((element) => {
        const ledger = element.getBoundingClientRect();
        const title = element.querySelector('h1')!.getBoundingClientRect();
        return {
          left: ledger.left,
          rightInset: window.innerWidth - ledger.right,
          titleAligned: Math.abs(title.left - ledger.left) <= 1,
          documentFits: document.documentElement.scrollWidth - document.documentElement.clientWidth <= 1,
        };
      })).toEqual({
        left: 16,
        rightInset: 16,
        titleAligned: true,
        documentFits: true,
      });
      for (const root of sectionRoots) {
        await expect.poll(() => root.evaluate((element) => {
          const ledger = element.closest('[data-testid="portfolio-detail-ledger"]')!.getBoundingClientRect();
          const section = element.getBoundingClientRect();
          return {
            leftAligned: Math.abs(section.left - ledger.left) <= 1,
            rightAligned: Math.abs(section.right - ledger.right) <= 1,
          };
        })).toEqual({ leftAligned: true, rightAligned: true });
      }
    }
    await page.setViewportSize(mobileViewport);
    // 移动金额登记档不随账本化抬高（visual-spec §5：18px）
    await expect(page.getByTestId('portfolio-stat-total_value')).toHaveCSS('font-size', '18px');

    // ⓘ 只保留「持仓明细」标题一处（按产品视图），行级零 ⓘ；平台视图无累计收益列 → 无 ⓘ
    const holdingsTips = page.getByTestId('portfolio-holdings')
      .getByRole('button', { name: '查看累计收益说明' });
    await expect(holdingsTips).toHaveCount(1);
    await expect(
      page.getByTestId('holding-product-card').getByRole('button', { name: '查看累计收益说明' }),
    ).toHaveCount(0);
    const platformTab = page.getByTestId('holdings-tab-platform');
    // webkit 首击 tab 的滚动竞态放置，同 portfolio-holdings-view.spec.ts::clickViewTab
    await platformTab.evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await platformTab.click();
    await expect(page).toHaveURL(/[?&]view=platform/);
    await expect(holdingsTips).toHaveCount(0);
  }
});

test('组合信息卡只读展示成立日期、类型、状态与代码，双端待办替换入口但保留投资人视图', async ({
  page,
}, testInfo) => {
  await gotoPortfolioDetail(page, E2E_ACTIVE);
  const card = page.getByTestId('portfolio-info-card');
  await expect(card).toBeVisible();
  await expect(card.getByText('成立日期', { exact: true }).locator('..')).toContainText(
    /\d{4}-\d{2}-\d{2}|--/,
  );
  await expect(card.getByText('组合类型', { exact: true }).locator('..')).toContainText('净值型');
  await expect(card.getByText('组合状态', { exact: true }).locator('..')).toContainText('活跃');
  await expect(card.getByText('组合代码', { exact: true }).locator('..')).toContainText(E2E_ACTIVE);
  await expect(card.getByRole('link')).toHaveCount(0);

  if (testInfo.project.name === 'chromium') {
    const pending = page.getByTestId('portfolio-detail-pending');
    await expect(pending.getByTestId('portfolio-pending-transactions')).toBeVisible();
    await expect(pending.getByText('待确认事务', { exact: true })).toBeVisible();
    await expect(page.getByTestId('portfolio-detail-links')).toHaveCount(0);
    await expect(page.getByRole('link', { name: '投资人', exact: true })).toHaveCount(0);
    await expect(page.getByRole('link', { name: '交易记录', exact: true })).toHaveCount(0);

    // 普通账本页不再提供这两个按钮，投资人视图仍可按既有 URL 直达。
    await page.goto(`${portfolioPath(E2E_ACTIVE)}?tab=investors`);
    await expect(page).toHaveURL(/[?&]tab=investors/);
    await expect(
      page.getByTestId('portfolio-investors-table').or(page.getByTestId('portfolio-investors-cards')),
    ).toBeVisible();
    const links = page.getByTestId('portfolio-detail-links');
    await expect(links).toBeVisible();
    await expect(links.getByRole('link', { name: '投资人', exact: true })).toHaveAttribute(
      'href', `${portfolioPath(E2E_ACTIVE)}?tab=investors`,
    );
    await expect(links.getByRole('link', { name: '交易记录', exact: true })).toHaveAttribute(
      'href', portfolioPath(E2E_ACTIVE, 'trades'),
    );
    await expect(page.getByTestId('portfolio-info-card')).toBeVisible();
    await expect(page.getByTestId('portfolio-detail-aside')).toHaveCount(0);
    await expect(page.getByTestId('portfolio-detail-pending')).toHaveCount(0);
    await expect(page.getByTestId('portfolio-pending-transactions')).toHaveCount(0);
  } else {
    await expect(page.getByTestId('portfolio-detail-links')).toHaveCount(0);
    // #1141：移动同样渲染待确认事务段；?tab=investors 视图与桌面镜像不渲染
    const pending = page.getByTestId('portfolio-detail-pending');
    await expect(pending.getByTestId('portfolio-pending-transactions')).toBeVisible();
    await expect(pending.getByText('待确认事务', { exact: true })).toBeVisible();

    await page.goto(`${portfolioPath(E2E_ACTIVE)}?tab=investors`);
    await expect(page).toHaveURL(/[?&]tab=investors/);
    await expect(page.getByTestId('portfolio-investors-cards')).toBeVisible();
    await expect(page.getByTestId('portfolio-detail-pending')).toHaveCount(0);
    await expect(page.getByTestId('portfolio-pending-transactions')).toHaveCount(0);
  }
});

test('草稿组合不伪造成立日期或空持仓段，只保留口径卡', async ({ page }, testInfo) => {
  const headers = await openAppAndAuth(page);
  const code = isolatedPortfolioCode('E944IA', testInfo);
  await createPortfolioViaApi(page, headers, code);
  await page.goto(`/portfolio/${code}`);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(`E2E 夹具组合 ${code}`);

  const card = page.getByTestId('portfolio-info-card');
  await expect(card).toBeVisible();
  await expect(card.getByText('成立日期', { exact: true }).locator('..')).toContainText('--');
  await expect(card.getByText('组合状态', { exact: true }).locator('..')).toContainText('草稿');
  await expect(card.getByText('组合代码', { exact: true }).locator('..')).toContainText(code);
  await expect(page.getByTestId('portfolio-detail-holdings')).toHaveCount(0);
  await expect(page.getByTestId('portfolio-detail-assets')).toHaveCount(0);
  await expect(page.getByTestId('portfolio-detail-nav')).toHaveCount(0);
  await expect(page.getByTestId('portfolio-detail-performance')).toHaveCount(0);
  await expect(page.getByTestId('portfolio-detail-pending')).toHaveCount(0);
  await expect(page.getByTestId('portfolio-pending-transactions')).toHaveCount(0);
  // 草稿不进入账本形态（#1141：draft 保持卡片式口径卡）
  await expect(page.getByTestId('portfolio-detail-ledger')).toHaveCount(0);
  if (testInfo.project.name === 'chromium') {
    await expect(page.getByTestId('portfolio-detail-links').getByRole('link', { name: '投资人' })).toBeVisible();
    await expect(page.getByTestId('portfolio-detail-links').getByRole('link', { name: '交易记录' })).toHaveCount(0);
  } else {
    await expect(page.getByTestId('portfolio-detail-stats')).toHaveCount(0);
    await expect(page.getByTestId('portfolio-detail-links')).toHaveCount(0);
    await expect(card).not.toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  }
});

test('台账型组合仍走既有台账视图，不新增净值型待确认事务段', async ({ page }, testInfo) => {
  const headers = await openAppAndAuth(page);
  const code = isolatedPortfolioCode('E992IA', testInfo, 'L');
  const created = await page.request.post('/api/portfolios', {
    headers, data: { code, name: `台账 IA ${code}`, kind: 'ledger', owner_investor_code: 'ADMIN' },
  });
  await expect(created).toBeOK();
  const activated = await page.request.post(`/api/portfolios/${code}/activate`, { headers });
  await expect(activated).toBeOK();
  await page.goto(`/portfolio/${code}`);
  await expect(page.getByTestId('ledger-update-add')).toBeVisible();
  await expect(page.getByTestId('portfolio-detail-pending')).toHaveCount(0);
  await expect(page.getByTestId('portfolio-pending-transactions')).toHaveCount(0);
});

test.describe('普通净值型组合详情：待确认事务（#992 桌面 / #1141 移动，双端真跑）', () => {
  test('三类 pending 合并展示，查询无日期过滤，金额与份额单位及去处理链接正确', async ({ page }) => {
    const lists = pendingPreviewFixtures();
    const requests = await mockPendingPreview(page, lists);
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const prefix = detailPrefix(page);
    const root = page.getByTestId('portfolio-detail-pending').getByTestId('portfolio-pending-transactions');
    await expect(root.getByText('待确认事务', { exact: true })).toBeVisible();
    await expect(root.getByTestId('portfolio-pending-transaction')).toHaveCount(6);
    await expect(pendingRows(page, 'subscription')).toHaveCount(2);
    await expect(pendingRows(page, 'trade')).toHaveCount(3);
    await expect(pendingRows(page, 'event')).toHaveCount(1);
    for (const kind of PENDING_KINDS) {
      expect(requests[kind].length, `${kind} 必须实际取数`).toBeGreaterThan(0);
      for (const request of requests[kind]) {
        expect(Object.fromEntries(request.searchParams)).toEqual({
          portfolio_code: E2E_ACTIVE, status: 'pending', page: '1', page_size: '5',
        });
      }
      const rows = pendingRows(page, kind);
      for (let index = 0; index < lists[kind].items.length; index += 1) {
        await expect(rows.nth(index).getByRole('link', { name: /去处理$/ })).toHaveAttribute(
          'href', `${prefix}${portfolioPath(E2E_ACTIVE, PENDING_SUBPAGES[kind])}?status=pending`,
        );
      }
    }

    const subscribe = pendingRows(page, 'subscription').filter({ hasText: '申购' });
    await expect(subscribe).toContainText('2020-01-02');
    await expect(subscribe).toContainText(/ADMIN|管理员/);
    await expect(subscribe).toContainText('¥1,234.57');
    await expect(subscribe).not.toContainText('份');
    const redeem = pendingRows(page, 'subscription').filter({ hasText: '赎回' });
    await expect(redeem).toContainText('2020-01-03');
    await expect(redeem).toContainText('12,345.68 份');
    await expect(redeem).not.toContainText('¥');
    const buy = pendingRows(page, 'trade').filter({ hasText: '沪深300ETF' });
    await expect(buy).toContainText('2020-01-06');
    await expect(buy).toContainText('买入');
    await expect(buy).toContainText('¥2,345.68');
    const sell = pendingRows(page, 'trade').filter({ hasText: '中证500ETF' });
    await expect(sell).toContainText('2020-01-07');
    await expect(sell).toContainText('卖出');
    await expect(sell).toContainText('8,933.89 份');
    await expect(sell).not.toContainText('¥');
    const cash = pendingRows(page, 'trade').filter({ hasText: '现金待到账' });
    await expect(cash).toContainText('2020-01-10');
    await expect(cash).toContainText('预计确认');
    await expect(cash).toContainText('¥345.68');
    await expect(cash).not.toContainText('份');
    const event = pendingRows(page, 'event');
    await expect(event).toContainText('2020-01-09');
    await expect(event).toContainText('现金分红');
    await expect(event).toContainText('场外测试基金');
    // pending 事件的登记份额/每份红利不应被前端相乘成预估金额或收益。
    await expect(event).not.toContainText(/¥|收益|1,000\.00\s*份/);
    await expect(root.getByText('暂无待确认事务', { exact: true })).toHaveCount(0);
    await expect(root.getByRole('button', { name: /确认/ })).toHaveCount(0);
  });

  test('三类去处理进入真实列表，初值仅待确认且没有默认一年日期范围', async ({ page }, testInfo) => {
    const targetReads: Record<PendingKind, URL[]> = { subscription: [], trade: [], event: [] };
    // 下层 route 原样转发种子列表；上层 mock 仅提供详情页展示，不接管子页/preview/confirm。
    for (const kind of PENDING_KINDS) {
      await page.route((url) => url.pathname === PENDING_PATHS[kind], async (route) => {
        if (route.request().method() !== 'GET') {
          await route.fallback();
          return;
        }
        targetReads[kind].push(new URL(route.request().url()));
        const response = await route.fetch();
        await expect(response).toBeOK();
        await route.fulfill({ response });
      });
    }
    await mockPendingPreview(page, pendingPreviewFixtures());
    for (const kind of PENDING_KINDS) {
      await gotoPortfolioDetail(page, E2E_ACTIVE);
      const prefix = detailPrefix(page);
      const link = pendingRows(page, kind).first().getByRole('link', { name: /去处理$/ });
      await expect(link).toBeVisible();
      const fetched = page.waitForResponse((response) => {
        const url = new URL(response.url());
        return response.request().method() === 'GET' && url.pathname === PENDING_PATHS[kind] &&
          url.searchParams.get('portfolio_code') === E2E_ACTIVE && url.searchParams.get('page_size') !== '5';
      });
      await link.click();
      await expect(page).toHaveURL(`${prefix}${portfolioPath(E2E_ACTIVE, PENDING_SUBPAGES[kind])}?status=pending`);
      const response = await fetched;
      expect(response.ok(), `${kind} 子页必须读取真实后端`).toBe(true);
      const body = await response.json() as { items: { status: string }[] };
      expect(body.items.every((item) => item.status === 'pending')).toBe(true);
      // 移动筛选栏折叠成 sheet，状态控件须展开后可见
      await openFilterPanelIfMobile(page, testInfo);
      await expect(page.getByRole('combobox').filter({ hasText: /^待确认$/ })).toBeVisible();
      expect(targetReads[kind].length).toBeGreaterThan(0);
      for (const request of targetReads[kind]) {
        expect(request.searchParams.get('portfolio_code')).toBe(E2E_ACTIVE);
        expect(request.searchParams.get('status')).toBe('pending');
        expect([...request.searchParams.keys()].filter((key) => /date|start|end/.test(key))).toEqual([]);
      }
      await expect(page.getByRole('button').filter({ hasText: /\d{4}-\d{2}-\d{2}\s*~/ })).toHaveCount(0);
    }
  });

  test('隔离组合经既有预览弹窗真实确认申购，返回详情重取后记录移出并显示空态', async ({ page }, testInfo) => {
    test.setTimeout(60_000);
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('E992IA', testInfo, 'C');
    await createPortfolioViaApi(page, headers, code);
    await activatePortfolioViaApi(page, headers, code);
    const created = await page.request.post('/api/subscriptions', {
      headers, data: {
        portfolio_code: code, investor_code: 'ADMIN', platform_code: 'HBZQ',
        sub_type: 'subscribe', amount: 1234.56, apply_date: await nearestTradingDay(page, headers),
      },
    });
    await expect(created).toBeOK();
    const subscription = await created.json() as Subscription;
    expect(subscription.status).toBe('pending');
    await page.goto(`/portfolio/${code}`);
    await expect(pendingRows(page, 'subscription')).toHaveCount(1);
    await expect(pendingRows(page, 'subscription')).toContainText('¥1,234.56');
    const prefix = detailPrefix(page);
    await pendingRows(page, 'subscription').getByRole('link', { name: /去处理$/ }).click();
    await expect(page).toHaveURL(`${prefix}/portfolio/${code}/subscriptions?status=pending`);
    const previewed = page.waitForResponse((response) =>
      response.request().method() === 'GET' &&
      new URL(response.url()).pathname === `/api/subscriptions/${subscription.id}/preview`,
    );
    await page.getByTestId('subscription-list-card-content')
      .getByRole('button', { name: '确认', exact: true }).click();
    expect((await previewed).ok()).toBe(true);
    const dialog = dialogByTitle(page, '确认申购');
    await expect(dialog).toBeVisible();
    await expect(dialog).toContainText('¥1,234.56');
    const confirm = dialog.getByRole('button', { name: '确认', exact: true });
    await expect(confirm).toBeEnabled();
    const confirmed = page.waitForResponse((response) =>
      response.request().method() === 'POST' &&
      new URL(response.url()).pathname === `/api/subscriptions/${subscription.id}/confirm`,
    );
    await confirm.click();
    const confirmation = await confirmed;
    expect(confirmation.ok()).toBe(true);
    expect((await confirmation.json() as Subscription).status).toBe('confirmed');
    await expect(dialog).toHaveCount(0);
    // 移动成功 toast（top-right、近全宽）会盖住返回 crumb，等其自动消退再点（cash-flows 同口径）
    await expect(page.getByTestId('toast-card')).toHaveCount(0, { timeout: 15_000 });
    const refetched = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return response.request().method() === 'GET' && url.pathname === PENDING_PATHS.subscription &&
        url.searchParams.get('portfolio_code') === code && url.searchParams.get('status') === 'pending' &&
        url.searchParams.get('page_size') === '5';
    });
    await page.getByRole('link', { name: '返回组合详情', exact: true }).click();
    const refreshed = await refetched;
    expect(refreshed.ok()).toBe(true);
    expect((await refreshed.json() as { items: Subscription[] }).items).toEqual([]);
    const root = page.getByTestId('portfolio-pending-transactions');
    await expect(root.getByTestId('portfolio-pending-transaction')).toHaveCount(0);
    await expect(root.getByText('暂无待确认事务', { exact: true })).toBeVisible();
  });

  test('三类全部为空时显示真实空态而非失败或处理中入口', async ({ page }) => {
    await mockPendingPreview(page, emptyPendingLists());
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const root = page.getByTestId('portfolio-pending-transactions');
    await expect(root.getByText('暂无待确认事务', { exact: true })).toBeVisible();
    await expect(root.getByTestId('portfolio-pending-transaction')).toHaveCount(0);
    await expect(root).not.toContainText('加载失败');
    await expect(root.getByRole('button', { name: '重试', exact: true })).toHaveCount(0);
  });

  test('单类读取失败可见且不伪装为空，点击重试重新取数并恢复行集', async ({ page }) => {
    const lists = emptyPendingLists();
    lists.event.error = '份额事件列表暂不可用';
    await mockPendingPreview(page, lists);
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const root = page.getByTestId('portfolio-pending-transactions');
    await expect(root).toContainText('加载失败：份额事件列表暂不可用', { timeout: 15_000 });
    await expect(root.getByText('暂无待确认事务', { exact: true })).toHaveCount(0);
    const retry = root.getByRole('button', { name: '重试', exact: true });
    await expect(retry).toBeVisible();
    lists.event = pendingPreviewFixtures().event;
    // 改的是 GET 读侧夹具，代表查询恢复；没有确认、没有伪造写入成功。
    const refetched = page.waitForResponse((response) =>
      response.request().method() === 'GET' && new URL(response.url()).pathname === PENDING_PATHS.event,
    );
    await retry.click();
    expect((await refetched).ok()).toBe(true);
    await expect(pendingRows(page, 'event')).toHaveCount(1);
    await expect(pendingRows(page, 'event')).toContainText('现金分红');
    await expect(root).not.toContainText('加载失败');
    await expect(root.getByText('暂无待确认事务', { exact: true })).toHaveCount(0);
  });

  test('各类仅展示第一页，total 大于 items 时明确提示剩余条数并提供处理页链接', async ({ page }) => {
    const lists = pendingPreviewFixtures();
    lists.subscription.items = lists.subscription.items.slice(0, 1);
    lists.subscription.total = 8;
    lists.trade.total = 12;
    lists.event.total = 6;
    await mockPendingPreview(page, lists);
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const prefix = detailPrefix(page);
    const root = page.getByTestId('portfolio-pending-transactions');
    await expect(root.getByTestId('portfolio-pending-transaction')).toHaveCount(5);
    for (const [kind, remaining] of [
      ['subscription', 7], ['trade', 9], ['event', 5],
    ] as const) {
      const remainder = root.getByRole('link', { name: new RegExp(`查看其余\\s*${remaining}\\s*条`) });
      await expect(remainder).toBeVisible();
      await expect(remainder).toHaveAttribute(
        'href', `${prefix}${portfolioPath(E2E_ACTIVE, PENDING_SUBPAGES[kind])}?status=pending`,
      );
    }
    await expect(root.getByText('暂无待确认事务', { exact: true })).toHaveCount(0);
  });
});
