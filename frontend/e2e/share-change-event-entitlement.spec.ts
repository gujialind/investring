/**
 * #999：新建份额变动事件弹窗的登记日权益份额只读查询与展示（双端）。
 *
 * 覆盖：
 * - 有登记日快照：自动带出 + 来源/日期/重算提示；未手改 POST 不含 entitlement_shares
 * - 无登记日快照：字段为空 + 缺失提示；仍可手填并创建 pending（手改值随 POST）
 * - 切换登记日竞态：旧日期慢响应不覆盖新日期结果
 * - 查询失败：内联非阻断错误，手填仍可创建
 * - 手改与恢复快照值；负数/非法值前端拦截且不发 POST
 */
import { test, expect, type Locator, type Page, type TestInfo } from '@playwright/test';
import { format } from 'date-fns';
import type { ShareChangeEvent } from '../src/types/share-change-event';
import {
  E2E_PORT,
  authHeaders,
  collectPageErrors,
  dialogByTitle,
  gotoPortfolioSubpage,
  isolatedPortfolioCode,
  openPopover,
  pickCalendarDay,
  pickPlatformOption,
  platformPopover,
  productOption,
  productPopover,
  settlePopovers,
  type PortfolioCode,
} from './helpers';

const PRODUCT = { code: '000300.OF', market: 'CN_OTC' };
const PLATFORM = 'HBZQ';
const ENTITLEMENT_URL = '/api/share-change-events/entitlement-shares';
type Headers = { Authorization: string };

async function post<T = unknown>(page: Page, headers: Headers, path: string, data?: unknown): Promise<T> {
  const response = await page.request.post(path, { headers, data });
  await expect(response).toBeOK();
  return response.json();
}

async function setupPortfolio(page: Page, testInfo: TestInfo, scenario: string) {
  await gotoPortfolioSubpage(page, E2E_PORT, 'share-change-events');
  const headers = await authHeaders(page);
  const today = format(new Date(), 'yyyy-MM-dd');
  const year = Number(today.slice(0, 4));
  const calendars = await Promise.all([year - 1, year, year + 1].map(async (y) => {
    const response = await page.request.get(`/api/trading-calendar?year=${y}`, { headers });
    await expect(response).toBeOK();
    return await response.json() as { calendar_date: string; is_open: boolean }[];
  }));
  const days = calendars.flat().filter((d) => d.is_open).map((d) => d.calendar_date).sort();
  const day = days.filter((d) => d <= today).at(-1);
  expect(day, '种子日历须覆盖今天之前的最近交易日').toBeTruthy();
  const index = days.indexOf(day!);
  expect(index).toBeGreaterThan(0);
  expect(days.length).toBeGreaterThan(index + 3);
  const [entitlement, ex] = [days[index + 1], days[index + 2]];
  const code = isolatedPortfolioCode('E999', testInfo, scenario);
  expect(code.length).toBeLessThanOrEqual(20);
  await post(page, headers, '/api/portfolios', { code, name: `权益份额 ${code}` });
  return { code, headers, day: day!, apply: days[index - 1], entitlement, ex };
}

type Scenario = Awaited<ReturnType<typeof setupPortfolio>>;

async function seedHolding(page: Page, s: Scenario, snapshotDays: string[]) {
  const subscription = await post<{ id: number; confirm_date: string }>(page, s.headers, '/api/subscriptions', {
    portfolio_code: s.code,
    investor_code: 'ADMIN',
    platform_code: PLATFORM,
    sub_type: 'subscribe',
    amount: 10000,
    apply_date: s.apply,
  });
  expect(subscription.confirm_date).toBe(s.day);
  await post(page, s.headers, `/api/subscriptions/${subscription.id}/confirm`);
  const trade = await post<{ id: number }>(page, s.headers, '/api/trades', {
    portfolio_code: s.code,
    product_code: PRODUCT.code,
    market: PRODUCT.market,
    platform_code: PLATFORM,
    trade_type: 'buy',
    trade_date: s.day,
    amount: 1500,
    fee: 0,
  });
  await post(page, s.headers, `/api/trades/${trade.id}/confirm`);
  for (const target of snapshotDays) {
    const result = await post<{ success: boolean }>(page, s.headers, '/api/snapshots/generate', {
      portfolio_code: s.code,
      target_date: target,
    });
    expect(result.success).toBe(true);
  }
}

async function openCreateBase(page: Page, s: Scenario): Promise<Locator> {
  await gotoPortfolioSubpage(page, s.code as PortfolioCode, 'share-change-events');
  await page.getByRole('button', { name: '新建事件' }).click();
  const dlg = dialogByTitle(page, '新建份额变动事件');
  await openPopover(page, dlg.getByLabel('产品代码', { exact: true }), productPopover(page));
  const products = productPopover(page);
  await products.getByPlaceholder('搜索产品代码/名称').fill(PRODUCT.code);
  await productOption(products, PRODUCT.code, PRODUCT.market).click();
  await settlePopovers(page);
  await openPopover(page, dlg.getByLabel('平台', { exact: true }), platformPopover(page));
  await pickPlatformOption(platformPopover(page), PLATFORM);
  return dlg;
}

function waitEntitlementResponse(page: Page, entitlementDate: string) {
  return page.waitForResponse((r) => {
    if (r.request().method() !== 'GET') return false;
    const url = new URL(r.url());
    return url.pathname === ENTITLEMENT_URL
      && url.searchParams.get('entitlement_date') === entitlementDate;
  });
}

async function openCreateWithHit(page: Page, dlg: Locator, date: string) {
  const responsePromise = waitEntitlementResponse(page, date);
  await pickCalendarDay(page, dlg.getByLabel('权益登记日', { exact: true }), date);
  const response = await responsePromise;
  expect(response.ok(), await response.text()).toBeTruthy();
  const body = await response.json();
  expect(body.source).toBe('snapshot');
  expect(body.entitlement_shares).not.toBeNull();
  await expect(dlg.getByTestId('entitlement-shares-input')).toHaveValue(String(body.entitlement_shares));
  return body as { entitlement_shares: number; as_of: string };
}

async function finishCreateForm(page: Page, dlg: Locator, s: Scenario) {
  await pickCalendarDay(page, dlg.getByLabel('除息日', { exact: true }), s.ex);
  await dlg.getByLabel('每份分红金额（元）', { exact: true }).fill('0.5');
}

async function submitCreate(page: Page, dlg: Locator) {
  const [response] = await Promise.all([
    page.waitForResponse(
      (r) => r.request().method() === 'POST'
        && new URL(r.url()).pathname === '/api/share-change-events'
    ),
    dlg.getByRole('button', { name: '创建', exact: true }).click(),
  ]);
  expect(response.ok(), `POST /api/share-change-events: ${await response.text()}`).toBeTruthy();
  await expect(dlg).toBeHidden();
  return {
    event: await response.json() as ShareChangeEvent,
    payload: response.request().postDataJSON() as Record<string, unknown>,
  };
}

function syntheticSnapshotResponse(entitlementDate: string, shares: number) {
  return {
    entitlement_date: entitlementDate,
    as_of: entitlementDate,
    entitlement_shares: shares,
    snapshot_found: true,
    position_found: true,
    source: 'snapshot',
    missing_reason: null,
    position_count: 1,
  };
}

test.describe('新建事件登记日权益份额只读带出（#999，双端）', () => {
  test('有快照自动带出并展示来源，未手改提交不含 entitlement_shares', async ({ page }, testInfo) => {
    test.setTimeout(90_000);
    const errors = collectPageErrors(page);
    const s = await setupPortfolio(page, testInfo, 'A');
    await seedHolding(page, s, [s.day, s.entitlement]);
    const dlg = await openCreateBase(page, s);
    const body = await openCreateWithHit(page, dlg, s.entitlement);
    const hint = dlg.getByTestId('entitlement-shares-hint');
    await expect(hint.getByTestId('entitlement-shares-source')).toContainText('来源：登记日快照');
    await expect(hint.getByTestId('entitlement-shares-source')).toContainText(body.as_of);
    await expect(hint.getByTestId('entitlement-shares-source')).toContainText('确认时以后端按登记日重算为准');

    await finishCreateForm(page, dlg, s);
    const { event, payload } = await submitCreate(page, dlg);
    try {
      expect(payload).not.toHaveProperty('entitlement_shares');
      expect(errors).toEqual([]);
    } finally {
      const response = await page.request.delete(`/api/share-change-events/${event.id}`, { headers: s.headers });
      await expect(response).toBeOK();
    }
  });

  test('无快照字段为空并提示，手填后仍可创建 pending', async ({ page }, testInfo) => {
    test.setTimeout(90_000);
    const errors = collectPageErrors(page);
    const s = await setupPortfolio(page, testInfo, 'B');
    await seedHolding(page, s, [s.day]);
    const dlg = await openCreateBase(page, s);
    const responsePromise = waitEntitlementResponse(page, s.entitlement);
    await pickCalendarDay(page, dlg.getByLabel('权益登记日', { exact: true }), s.entitlement);
    const response = await responsePromise;
    expect(response.ok(), await response.text()).toBeTruthy();
    const body = await response.json();
    expect(body.source).toBe('missing_snapshot');
    await expect(dlg.getByTestId('entitlement-shares-input')).toHaveValue('');
    const hint = dlg.getByTestId('entitlement-shares-hint');
    await expect(hint.getByTestId('entitlement-shares-missing')).toContainText('登记日无持仓快照，无法自动带出');
    await expect(hint.getByTestId('entitlement-shares-missing')).toContainText('确认时仍按登记日快照重算');

    await dlg.getByTestId('entitlement-shares-input').fill('123.45');
    await expect(hint.getByTestId('entitlement-shares-manual-note')).toBeVisible();
    await finishCreateForm(page, dlg, s);
    const { event, payload } = await submitCreate(page, dlg);
    try {
      expect(payload).toHaveProperty('entitlement_shares', 123.45);
      expect(event.entitlement_shares).toBe(123.45);
      expect(event.status).toBe('pending');
      expect(errors).toEqual([]);
    } finally {
      const response = await page.request.delete(`/api/share-change-events/${event.id}`, { headers: s.headers });
      await expect(response).toBeOK();
    }
  });

  test('切换登记日时旧慢响应不覆盖新日期结果', async ({ page }, testInfo) => {
    test.setTimeout(90_000);
    const errors = collectPageErrors(page);
    const s = await setupPortfolio(page, testInfo, 'C');
    const dlg = await openCreateBase(page, s);
    await page.route(`**${ENTITLEMENT_URL}**`, async (route) => {
      const url = new URL(route.request().url());
      const date = url.searchParams.get('entitlement_date');
      if (date === s.entitlement) {
        await new Promise((resolve) => setTimeout(resolve, 1200));
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify(syntheticSnapshotResponse(s.entitlement, 111.11)),
        }).catch(() => undefined);
      } else {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify(syntheticSnapshotResponse(date ?? s.ex, 222.22)),
        }).catch(() => undefined);
      }
    });
    try {
      await pickCalendarDay(page, dlg.getByLabel('权益登记日', { exact: true }), s.entitlement);
      // 不等待慢响应，立即切到另一登记日
      await pickCalendarDay(page, dlg.getByLabel('权益登记日', { exact: true }), s.ex);
      const input = dlg.getByTestId('entitlement-shares-input');
      await expect(input).toHaveValue('222.22');
      // 等旧请求延迟窗口过去，仍不得被 111.11 覆盖
      await page.waitForTimeout(1400);
      await expect(input).toHaveValue('222.22');
      expect(errors).toEqual([]);
    } finally {
      await page.unroute(`**${ENTITLEMENT_URL}**`);
    }
  });

  test('查询失败为内联非阻断提示，仍可手填创建', async ({ page }, testInfo) => {
    test.setTimeout(90_000);
    const errors = collectPageErrors(page);
    const s = await setupPortfolio(page, testInfo, 'D');
    await page.route(`**${ENTITLEMENT_URL}**`, async (route) => {
      await route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ detail: { error: 'INTERNAL_ERROR', message: '模拟查询失败' } }),
      });
    });
    try {
      const dlg = await openCreateBase(page, s);
      await pickCalendarDay(page, dlg.getByLabel('权益登记日', { exact: true }), s.entitlement);
      const hint = dlg.getByTestId('entitlement-shares-hint');
      await expect(hint.getByTestId('entitlement-shares-query-error')).toBeVisible();
      await expect(dlg.getByTestId('entitlement-shares-input')).toHaveValue('');
      await dlg.getByTestId('entitlement-shares-input').fill('66.6');
      await finishCreateForm(page, dlg, s);
      const { event, payload } = await submitCreate(page, dlg);
      try {
        expect(payload).toHaveProperty('entitlement_shares', 66.6);
        expect(event.entitlement_shares).toBe(66.6);
        expect(errors).toEqual([]);
      } finally {
        const response = await page.request.delete(`/api/share-change-events/${event.id}`, { headers: s.headers });
        await expect(response).toBeOK();
      }
    } finally {
      await page.unroute(`**${ENTITLEMENT_URL}**`);
    }
  });

  test('手改、恢复快照值与负数/非法值前端拦截', async ({ page }, testInfo) => {
    test.setTimeout(90_000);
    const errors = collectPageErrors(page);
    const s = await setupPortfolio(page, testInfo, 'E');
    await seedHolding(page, s, [s.day, s.entitlement]);
    const dlg = await openCreateBase(page, s);
    const body = await openCreateWithHit(page, dlg, s.entitlement);
    const autoValue = String(body.entitlement_shares);
    const input = dlg.getByTestId('entitlement-shares-input');
    const hint = dlg.getByTestId('entitlement-shares-hint');

    // 手改后出现恢复操作；点击恢复快照值回到自动带出值并清除手改标记
    await input.fill('999');
    await expect(hint.getByTestId('entitlement-shares-manual-note')).toBeVisible();
    const restore = dlg.getByTestId('entitlement-shares-restore');
    await expect(restore).toBeVisible();
    await restore.click();
    await expect(input).toHaveValue(autoValue);
    await expect(hint.getByTestId('entitlement-shares-manual-note')).toHaveCount(0);

    await finishCreateForm(page, dlg, s);
    const sent: string[] = [];
    const listener = (r: { method(): string; url(): string }) => {
      if (r.method() === 'POST' && new URL(r.url()).pathname === '/api/share-change-events') {
        sent.push(r.url());
      }
    };
    page.on('request', listener);
    try {
      await input.fill('-1');
      await dlg.getByRole('button', { name: '创建', exact: true }).click();
      await expect(dlg.getByTestId('entitlement-shares-error')).toContainText('不能为负数');
      expect(sent).toHaveLength(0);
      await expect(dlg).toBeVisible();

      await input.fill('Infinity');
      await dlg.getByRole('button', { name: '创建', exact: true }).click();
      await expect(dlg.getByTestId('entitlement-shares-error')).toContainText('有效数字');
      expect(sent).toHaveLength(0);
      await expect(dlg).toBeVisible();
    } finally {
      page.off('request', listener);
    }

    await input.fill('88.5');
    await expect(dlg.getByTestId('entitlement-shares-error')).toHaveCount(0);
    const { event, payload } = await submitCreate(page, dlg);
    try {
      expect(payload).toHaveProperty('entitlement_shares', 88.5);
      expect(event.entitlement_shares).toBe(88.5);
      expect(errors).toEqual([]);
    } finally {
      const response = await page.request.delete(`/api/share-change-events/${event.id}`, { headers: s.headers });
      await expect(response).toBeOK();
    }
  });
});
