import { test, expect, type Page } from '@playwright/test';
import {
  createPortfolioViaApi,
  E2E_ACTIVE,
  gotoPortfolioDetail,
  isolatedPortfolioCode,
  openAppAndAuth,
} from './helpers';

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

test('活跃组合详情：窄屏保持原顺序，≥1280px 为固定右栏且绩效在组合信息上方', async ({
  page,
}, testInfo) => {
  if (testInfo.project.name === 'chromium') {
    for (const width of [1024, 1280, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await gotoPortfolioDetail(page, E2E_ACTIVE);
      await expect(page.getByTestId('holding-product-table').first()).toBeVisible({ timeout: 15_000 });

      if (width < 1280) {
        await expectSectionOrder(page, [
          'portfolio-detail-stats',
          'portfolio-detail-holdings',
          'portfolio-detail-performance',
          'portfolio-detail-links',
          'portfolio-info-card',
        ]);
        const holdingsTop = await page.getByTestId('portfolio-detail-holdings')
          .evaluate((element) => element.getBoundingClientRect().top);
        for (const id of ['portfolio-detail-assets', 'portfolio-detail-nav']) {
          const bottom = await page.getByTestId(id)
            .evaluate((element) => element.getBoundingClientRect().bottom);
          expect(bottom).toBeLessThanOrEqual(holdingsTop + 1);
        }
      } else {
        const geometry = await page.evaluate(() => {
          const rect = (id: string) => document.querySelector(`[data-testid="${id}"]`)!.getBoundingClientRect();
          const holdings = rect('portfolio-detail-holdings');
          const links = rect('portfolio-detail-links');
          const performance = rect('portfolio-detail-performance');
          const info = rect('portfolio-detail-info');
          const aside = rect('portfolio-detail-aside');
          return {
            holdingsRight: holdings.right,
            linksTop: links.top,
            performanceLeft: performance.left,
            performanceTop: performance.top,
            performanceBottom: performance.bottom,
            linksGap: links.top - holdings.bottom,
            infoTop: info.top,
            asideWidth: aside.width,
            documentOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
          };
        });
        expect(geometry.performanceLeft).toBeGreaterThan(geometry.holdingsRight);
        expect(geometry.performanceTop).toBeLessThan(geometry.linksTop);
        expect(geometry.linksGap, '主栏入口与持仓之间保留间距').toBeGreaterThanOrEqual(8);
        expect(geometry.infoTop).toBeGreaterThanOrEqual(geometry.performanceBottom - 1);
        expect(geometry.asideWidth).toBeGreaterThanOrEqual(374);
        expect(geometry.asideWidth).toBeLessThanOrEqual(378);
        expect(geometry.documentOverflow, '页面不得被账表撑出整页横滚').toBeLessThanOrEqual(1);

        await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight * 0.45));
        await expect.poll(async () => {
          const box = await page.getByTestId('portfolio-detail-aside').boundingBox();
          return box?.y ?? -1;
        }).toBeGreaterThan(70);
        const before = await page.getByTestId('portfolio-detail-aside').boundingBox();
        await page.evaluate(() => window.scrollBy(0, 500));
        await page.waitForTimeout(150);
        const after = await page.getByTestId('portfolio-detail-aside').boundingBox();
        expect(before).not.toBeNull();
        expect(after).not.toBeNull();
        expect(after!.y).toBeGreaterThan(70);
        expect(Math.abs(after!.y - before!.y), '继续滚动时右栏应 sticky 在相近视口位置').toBeLessThanOrEqual(24);
      }
    }
  } else {
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    await expectSectionOrder(page, [
      'portfolio-detail-stats',
      'portfolio-detail-assets',
      'portfolio-detail-nav',
      'portfolio-detail-holdings',
      'portfolio-detail-performance',
      'portfolio-info-card',
    ]);
    await expect(page.getByTestId('portfolio-detail-links')).toHaveCount(0);
  }
});

test('组合信息卡只读展示成立日期、类型、状态与代码，桌面入口沿用既有路由', async ({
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
    const links = page.getByTestId('portfolio-detail-links');
    const investors = links.getByRole('link', { name: '投资人', exact: true });
    const trades = links.getByRole('link', { name: '交易记录', exact: true });
    await expect(investors).toHaveAttribute('href', `/portfolio/${E2E_ACTIVE}?tab=investors`);
    await expect(trades).toHaveAttribute('href', `/portfolio/${E2E_ACTIVE}/trades`);
    await investors.click();
    await expect(page).toHaveURL(/[?&]tab=investors/);
    await expect(
      page.getByTestId('portfolio-investors-table').or(page.getByTestId('portfolio-investors-cards')),
    ).toBeVisible();
    await expect(page.getByTestId('portfolio-detail-links')).toBeVisible();
    await expect(page.getByTestId('portfolio-info-card')).toBeVisible();
    await expect(page.getByTestId('portfolio-detail-aside')).toHaveCount(0);
  } else {
    await expect(page.getByTestId('portfolio-detail-links')).toHaveCount(0);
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
  if (testInfo.project.name === 'chromium') {
    await expect(page.getByTestId('portfolio-detail-links').getByRole('link', { name: '投资人' })).toBeVisible();
    await expect(page.getByTestId('portfolio-detail-links').getByRole('link', { name: '交易记录' })).toHaveCount(0);
  } else {
    await expect(page.getByTestId('portfolio-detail-stats')).toHaveCount(0);
    await expect(page.getByTestId('portfolio-detail-links')).toHaveCount(0);
  }
});
