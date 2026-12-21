/**
 * #522：双端现金分红到账日录入、编辑与回显；#744：红利再投资净值留空与确认预览明细；
 * #743：红利再投资份额确认日（仅再投资可见、晚于除息日、同日登记）与编辑清空；
 * #765：同日登记/除息的现金分红（到账日必填且严格晚于除息日、pending 期快照放行
 * 与派生在途、确认与到账全流程）。
 * 自建组合按 project/retry/场景区分；每轮使用新种子库，不推进共享 E2E_ACTIVE。
 * 预览夹具复用种子 000300.OF 的 D/D+1 净值，默认在自有组合生成 D/D+1 两日快照；
 * #744/#743 场景常规除息日 = D+2，取种子净值 1.6000（与 seed_e2e_active 的窗口一一对应）；
 * #743 同日场景的标准事件改用 D+1 除息日，故只生成 D 日快照，避免被最新快照日挡住。
 */
import { test, expect, type Locator, type Page, type TestInfo } from '@playwright/test';
import { addDays, format, nextSaturday, parseISO } from 'date-fns';
import type { ShareChangeEvent } from '../src/types/share-change-event';
import {
  E2E_PORT,
  authHeaders,
  collectPageErrors,
  dialogByTitle,
  gotoPortfolioSubpage,
  isolatedPortfolioCode,
  openPopover,
  pickPlatformOption,
  platformPopover,
  productOption,
  productPopover,
  settlePopovers,
  type PortfolioCode,
} from './helpers';

const PRODUCT = { code: '000300.OF', market: 'CN_OTC' };
const PLATFORM = 'HBZQ';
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
  // #743：份额确认日须为晚于除息日的交易日
  const confirmDay = days[index + 3];
  const weekend = format(nextSaturday(parseISO(ex)), 'yyyy-MM-dd');
  const code = isolatedPortfolioCode('E522', testInfo, scenario);
  expect(code.length).toBeLessThanOrEqual(20); // 兜底，主守门在 helpers.isolatedPortfolioCode
  await post(page, headers, '/api/portfolios', { code, name: `分红到账日 ${code}` });
  return { code, headers, day: day!, apply: days[index - 1], entitlement, ex, confirmDay, weekend };
}

type Scenario = Awaited<ReturnType<typeof setupPortfolio>>;

async function seedHolding(page: Page, s: Scenario, snapshotDays: string[] = [s.day, s.entitlement]) {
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

async function pickDay(page: Page, trigger: Locator, target: string) {
  const current = (await trigger.textContent())?.trim();
  await openPopover(page, trigger, page.locator('button.rdp-day_button').first());
  const day = page.locator(`button.rdp-day_button[data-day="${target}"]`);
  if ((await day.count()) === 0) {
    const from = current && /^\d{4}-\d{2}-\d{2}$/.test(current) ? current : format(new Date(), 'yyyy-MM-dd');
    const direction = target > from ? 'next' : 'previous';
    await page.locator(`button.rdp-button_${direction}`).click();
  }
  await expect(day).toBeEnabled();
  await day.click();
  await settlePopovers(page);
  await expect(trigger).toHaveText(target);
}

async function openCreate(
  page: Page,
  s: Scenario,
  dates: { entitlement?: string; ex?: string } = {},
) {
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
  await pickDay(page, dlg.getByLabel('权益登记日', { exact: true }), dates.entitlement ?? s.entitlement);
  await pickDay(page, dlg.getByLabel('除息日', { exact: true }), dates.ex ?? s.ex);
  await dlg.getByLabel('每份分红金额（元）', { exact: true }).fill('0.5');
  return dlg;
}

async function submitEvent(page: Page, dlg: Locator, id?: number) {
  const method = id === undefined ? 'POST' : 'PUT';
  const path = id === undefined ? '/api/share-change-events' : `/api/share-change-events/${id}`;
  const [response] = await Promise.all([
    page.waitForResponse((r) => r.request().method() === method && new URL(r.url()).pathname === path),
    dlg.getByRole('button', { name: id === undefined ? '创建' : '保存', exact: true }).click(),
  ]);
  expect(response.ok(), `${method} ${path}: ${await response.text()}`).toBeTruthy();
  await expect(dlg).toBeHidden();
  return {
    event: await response.json() as ShareChangeEvent,
    payload: response.request().postDataJSON() as Record<string, unknown>,
  };
}

/** 选择事件类型（Select 弹层，同一 Dialog 内多次切换用） */
async function pickEventType(page: Page, dlg: Locator, label: string) {
  await openPopover(page, dlg.getByLabel('事件类型', { exact: true }), page.getByRole('listbox'));
  await page.getByRole('option', { name: label, exact: true }).click();
  await settlePopovers(page);
}

/** 断言请求确实没发出去（客户端拦截）：监听 PUT/POST 命中事件端点即记为已发 */
function trackEventWrites(page: Page, id?: number) {
  const sent: string[] = [];
  const listener = (r: { method(): string; url(): string }) => {
    const path = new URL(r.url()).pathname;
    if ((r.method() === 'POST' && path === '/api/share-change-events')
      || (r.method() === 'PUT' && path === `/api/share-change-events/${id}`)) sent.push(path);
  };
  page.on('request', listener);
  return { sent, stop: () => page.off('request', listener) };
}

async function expectStoredDate(page: Page, s: Scenario, id: number, date: string | null) {
  const response = await page.request.get(`/api/share-change-events/${id}`, { headers: s.headers });
  await expect(response).toBeOK();
  expect((await response.json()).cash_pay_date).toBe(date);
}

/** 直取单对象端点回读落库值（#743 断言 share_confirm_date，列表行的派生列不可信） */
async function getStored(page: Page, headers: Headers, id: number) {
  const response = await page.request.get(`/api/share-change-events/${id}`, { headers });
  await expect(response).toBeOK();
  return await response.json() as ShareChangeEvent;
}

async function expectPreview(page: Page, row: Locator, id: number, date: string, isDefault = false) {
  const [response] = await Promise.all([
    page.waitForResponse((r) => new URL(r.url()).pathname === `/api/share-change-events/${id}/preview`),
    row.getByTitle('确认', { exact: true }).click(),
  ]);
  expect(response.ok(), await response.text()).toBeTruthy();
  const { preview } = await response.json();
  expect(Number(preview.cash_change)).toBe(500);
  const dlg = dialogByTitle(page, '确认份额变动事件');
  const values = dlg.getByTestId('event-confirm-preview');
  // 现金分红的红利金额（#744）与现金变化同值；#775 日期输入与后端预览分区定位。
  await expect(values.getByText('¥500.00', { exact: true })).toHaveCount(2);
  await expect(values.getByText('现金到账日', { exact: true })).toBeVisible();
  await expect(values.getByText(date, { exact: true })).toHaveCount(isDefault ? 2 : 1);
  await expect(values.getByText('（默认除息日）', { exact: true })).toHaveCount(isDefault ? 1 : 0);
  await expect(dlg.getByRole('button', { name: '确认', exact: true })).toBeEnabled();
  await dlg.getByRole('button', { name: '取消', exact: true }).click();
  await expect(dlg).toBeHidden();
}

test.describe('现金分红到账日（#522，双端）', () => {
  test('周末到账日创建、编辑、显式清空与预览回显', async ({ page }, testInfo) => {
    test.setTimeout(90_000);
    const errors = collectPageErrors(page);
    const s = await setupPortfolio(page, testInfo, 'A');
    await seedHolding(page, s);
    const create = await openCreate(page, s);
    await pickDay(page, create.getByLabel('现金到账日（可选）'), s.weekend);
    await expect(create.getByTestId('cash-pay-date-field')).toContainText(`有效到账日：${s.weekend}`);
    const { event, payload } = await submitEvent(page, create);
    expect(payload.cash_pay_date).toBe(s.weekend);

    try {
      await expectStoredDate(page, s, event.id, s.weekend);
      const row = page.locator('[data-testid^="share-event-"]').filter({ hasText: '现金分红' });
      await expect(row.getByTestId('event-cash-pay-date')).toHaveText(s.weekend);
      // 创建表单显式提交 shares_change/cash_change=0（既有表单行为），故为 0 值而非
      // #424 的 NULL「--」形态；REST 直造 NULL 行由 mobile-share-change-events.spec.ts 断言。
      await expect(row.getByTestId('event-shares-change')).toHaveText('0.00 份');
      await expect(row.getByTestId('event-cash-change')).toHaveText('¥0.00');
      await expectPreview(page, row, event.id, s.weekend);

      await row.getByTitle('编辑', { exact: true }).click();
      const edit = dialogByTitle(page, '编辑份额变动事件');
      await expect(edit.getByLabel('现金到账日（可选）')).toHaveText(s.weekend);
      const later = format(addDays(parseISO(s.weekend), 1), 'yyyy-MM-dd');
      await pickDay(page, edit.getByLabel('现金到账日（可选）'), later);
      const updated = await submitEvent(page, edit, event.id);
      expect(updated.payload.cash_pay_date).toBe(later);
      await expectStoredDate(page, s, event.id, later);
      await expect(row.getByTestId('event-cash-pay-date')).toHaveText(later);

      await row.getByTitle('编辑', { exact: true }).click();
      await expect(edit.getByLabel('现金到账日（可选）')).toHaveText(later);
      await edit.getByTestId('cash-pay-date-field').getByRole('button', { name: '清除日期' }).click();
      await expect(edit.getByLabel('现金到账日（可选）')).toHaveText('默认除息日');
      await expect(edit.getByTestId('cash-pay-date-field')).toContainText(`有效到账日：${s.ex}（默认除息日）`);
      const cleared = await submitEvent(page, edit, event.id);
      expect(cleared.payload).toHaveProperty('cash_pay_date', null);
      await expectStoredDate(page, s, event.id, null);
      await expect(row.getByTestId('event-cash-pay-date')).toHaveText(`${s.ex}默认除息日`);
      await expectPreview(page, row, event.id, s.ex, true);

      await row.getByTitle('编辑', { exact: true }).click();
      await expect(edit.getByLabel('现金到账日（可选）')).toHaveText('默认除息日');
      await edit.getByRole('button', { name: '取消', exact: true }).click();
      expect(errors).toEqual([]);
    } finally {
      const response = await page.request.delete(`/api/share-change-events/${event.id}`, { headers: s.headers });
      await expect(response).toBeOK();
    }
  });

  test('默认到账日创建及非现金类型显隐、切换后不提交遗留日期', async ({ page }, testInfo) => {
    // #754：操作列 +1 按钮加重移动端长链路（5 次类型切换 + 弹层开合）负担，
    // 2 核机 --workers=2 下按 #763 口径仅对 mobile 放宽预算（等待条件与断言不动）
    test.setTimeout(testInfo.project.name === 'mobile' ? 120_000 : 90_000);
    const s = await setupPortfolio(page, testInfo, 'B');
    const create = await openCreate(page, s);
    const createdIds: number[] = [];
    try {
      await expect(create.getByLabel('现金到账日（可选）')).toHaveText('默认除息日');
      const defaultEvent = await submitEvent(page, create);
      createdIds.push(defaultEvent.event.id);
      expect(defaultEvent.payload).not.toHaveProperty('cash_pay_date');
      await expectStoredDate(page, s, defaultEvent.event.id, null);
      const cashRow = page.locator('[data-testid^="share-event-"]').filter({ hasText: '现金分红' });
      await expect(cashRow.getByTestId('event-cash-pay-date')).toHaveText(`${s.ex}默认除息日`);

      // 同组合内分红族自然键唯一，第二个事件换除息日，避免与上方现金分红重复。
      const nextCreate = await openCreate(page, s, { ex: s.confirmDay });
      for (const label of ['分红再投资', '份额拆分', '份额合并', '红股送股', '强制调整']) {
        await pickDay(page, nextCreate.getByLabel('现金到账日（可选）'), s.weekend);
        await openPopover(page, nextCreate.getByLabel('事件类型', { exact: true }), page.getByRole('listbox'));
        await page.getByRole('option', { name: label, exact: true }).click();
        await settlePopovers(page);
        await expect(nextCreate.getByTestId('cash-pay-date-field')).toHaveCount(0);
        await openPopover(page, nextCreate.getByLabel('事件类型', { exact: true }), page.getByRole('listbox'));
        await page.getByRole('option', { name: '现金分红', exact: true }).click();
        await settlePopovers(page);
        await expect(nextCreate.getByLabel('现金到账日（可选）')).toHaveText('默认除息日');
      }
      await pickDay(page, nextCreate.getByLabel('现金到账日（可选）'), s.weekend);
      await openPopover(page, nextCreate.getByLabel('事件类型', { exact: true }), page.getByRole('listbox'));
      await page.getByRole('option', { name: '分红再投资', exact: true }).click();
      await settlePopovers(page);
      await nextCreate.getByLabel('再投资净值', { exact: true }).fill('1.5');
      const nonCash = await submitEvent(page, nextCreate);
      createdIds.push(nonCash.event.id);
      expect(nonCash.payload).not.toHaveProperty('cash_pay_date');
      await expectStoredDate(page, s, nonCash.event.id, null);
      const row = page.locator('[data-testid^="share-event-"]').filter({ hasText: '分红再投资' });
      await expect(row.getByTestId('event-cash-pay-date')).toHaveText('--');
      await row.getByTitle('编辑', { exact: true }).click();
      const edit = dialogByTitle(page, '编辑份额变动事件');
      await expect(edit.getByTestId('cash-pay-date-field')).toHaveCount(0);
      await edit.getByLabel('备注', { exact: true }).fill('非现金类型不提交到账日');
      const updated = await submitEvent(page, edit, nonCash.event.id);
      expect(updated.payload).not.toHaveProperty('cash_pay_date');
    } finally {
      for (const id of createdIds) {
        const response = await page.request.delete(`/api/share-change-events/${id}`, { headers: s.headers });
        await expect(response).toBeOK();
      }
    }
  });
});

test.describe('红利再投资净值留空与确认预览（#744，双端）', () => {
  test('净值留空创建、预览取除息日净值、缺净值禁用确认、编辑清空与非正数拦截', async ({ page }, testInfo) => {
    test.setTimeout(90_000);
    const errors = collectPageErrors(page);
    const s = await setupPortfolio(page, testInfo, 'C');
    await seedHolding(page, s);
    const create = await openCreate(page, s);
    await openPopover(page, create.getByLabel('事件类型', { exact: true }), page.getByRole('listbox'));
    await page.getByRole('option', { name: '分红再投资', exact: true }).click();
    await settlePopovers(page);
    const navInput = create.getByLabel('再投资净值', { exact: true });
    await expect(navInput).toHaveValue('');
    await expect(navInput).toHaveAttribute('placeholder', /留空则确认时取除息日净值/);
    const { event, payload } = await submitEvent(page, create);
    expect(payload).not.toHaveProperty('reinvest_nav');

    try {
      const stored = await page.request.get(`/api/share-change-events/${event.id}`, { headers: s.headers });
      expect((await stored.json()).reinvest_nav).toBeNull();
      const row = page.locator('[data-testid^="share-event-"]').filter({ hasText: '分红再投资' });

      // 真实预览：种子 000300.OF 在 D+2（= 除息日）净值 1.6000；持仓 1500/1.5 = 1000 份
      const [response] = await Promise.all([
        page.waitForResponse((r) => new URL(r.url()).pathname === `/api/share-change-events/${event.id}/preview`),
        row.getByTitle('确认', { exact: true }).click(),
      ]);
      expect(response.ok(), await response.text()).toBeTruthy();
      const { preview } = await response.json();
      expect(preview).toMatchObject({
        entitlement_shares: 1000, div_cash: 0.5, dividend_amount: 500,
        reinvest_nav: 1.6, nav_date: s.ex, shares_change: 312.5,
      });
      const confirmDlg = dialogByTitle(page, '确认份额变动事件');
      await expect(confirmDlg.getByText('参与分红份额', { exact: true })).toBeVisible();
      await expect(confirmDlg.getByText('1,000.00 份', { exact: true })).toBeVisible();
      await expect(confirmDlg.getByText('¥0.5000', { exact: true })).toBeVisible();
      await expect(confirmDlg.getByText('¥500.00', { exact: true })).toBeVisible();
      await expect(confirmDlg.getByText('1.6000', { exact: true })).toBeVisible();
      await expect(confirmDlg.getByText(`（${s.ex} 净值）`, { exact: true })).toBeVisible();
      await expect(confirmDlg.getByText('312.50 份', { exact: true })).toBeVisible();
      await confirmDlg.getByRole('button', { name: '取消', exact: true }).click();
      await expect(confirmDlg).toBeHidden();

      // 缺净值：预览 422 经 error 通道展示后端文案 + 就近补救指引，确认按钮禁用
      const missing = `产品${PRODUCT.code}在除息日${s.ex}的净值尚未同步，无法计算红利再投资份额`;
      await page.route(`**/api/share-change-events/${event.id}/preview?*`, (route) =>
        route.fulfill({
          status: 422,
          contentType: 'application/json',
          body: JSON.stringify({ detail: { error: 'MISSING_NAV', message: missing } }),
        }),
      );
      await row.getByTitle('确认', { exact: true }).click();
      await expect(confirmDlg.getByText(missing)).toBeVisible();
      await expect(confirmDlg.getByText('请在「产品」页同步该产品净值后重试')).toBeVisible();
      await expect(confirmDlg.getByRole('button', { name: '确认', exact: true })).toBeDisabled();
      await confirmDlg.getByRole('button', { name: '取消', exact: true }).click();
      await page.unroute(`**/api/share-change-events/${event.id}/preview?*`);

      // 编辑：非正数就地拦截不发请求；留空提交显式 null
      await row.getByTitle('编辑', { exact: true }).click();
      const edit = dialogByTitle(page, '编辑份额变动事件');
      const editNav = edit.getByLabel('再投资净值', { exact: true });
      await editNav.fill('0');
      let putSent = false;
      const onRequest = (r: { method(): string; url(): string }) => {
        if (r.method() === 'PUT' && r.url().includes(`/api/share-change-events/${event.id}`)) putSent = true;
      };
      page.on('request', onRequest);
      await edit.getByRole('button', { name: '保存', exact: true }).click();
      await expect(edit.getByText('再投资净值必须大于 0；净值未发布可留空', { exact: true })).toBeVisible();
      page.off('request', onRequest);
      expect(putSent).toBe(false);
      await editNav.fill('');
      const updated = await submitEvent(page, edit, event.id);
      expect(updated.payload).toHaveProperty('reinvest_nav', null);
      expect(errors).toEqual([]);
    } finally {
      const response = await page.request.delete(`/api/share-change-events/${event.id}`, { headers: s.headers });
      await expect(response).toBeOK();
    }
  });
});

test.describe('红利再投资份额确认日（#743，双端）', () => {
  test('字段仅再投资显示、不晚于除息日时客户端拦截、切类型不带出该字段', async ({ page }, testInfo) => {
    test.setTimeout(90_000);
    const errors = collectPageErrors(page);
    const s = await setupPortfolio(page, testInfo, 'D');
    await seedHolding(page, s);
    const create = await openCreate(page, s);
    const createdIds: number[] = [];
    const confirmTrigger = () => create.getByLabel('再投资份额确认日（可选）', { exact: true });
    try {
      // 默认类型（现金分红）与其他类型均不显示该字段
      await expect(create.getByTestId('share-confirm-date-field')).toHaveCount(0);
      for (const label of ['份额拆分', '份额合并', '红股送股', '强制调整']) {
        await pickEventType(page, create, label);
        await expect(create.getByTestId('share-confirm-date-field')).toHaveCount(0);
      }
      await pickEventType(page, create, '分红再投资');
      await expect(create.getByTestId('share-confirm-date-field')).toHaveCount(1);
      await expect(confirmTrigger()).toHaveText('默认除息日到账');

      // 确认日 = 除息日：客户端拦截（后端同口径 422），不发 POST
      await pickDay(page, confirmTrigger(), s.ex);
      const writes = trackEventWrites(page);
      await create.getByRole('button', { name: '创建', exact: true }).click();
      await expect(
        page.getByTestId('toast-card').filter({ hasText: '再投资份额确认日必须晚于除息日' })
      ).toBeVisible();
      writes.stop();
      expect(writes.sent).toEqual([]);

      // 改成晚于除息日的交易日：可提交并落库
      await pickDay(page, confirmTrigger(), s.confirmDay);
      const withConfirm = await submitEvent(page, create);
      createdIds.push(withConfirm.event.id);
      expect(withConfirm.payload.share_confirm_date).toBe(s.confirmDay);
      expect((await getStored(page, s.headers, withConfirm.event.id)).share_confirm_date).toBe(s.confirmDay);

      // 切走类型即清空：非再投资类型不把确认日带进 payload（后端 422 INVALID_PARAM）
      // 同组合内分红族自然键唯一，第二个事件换除息日，避免与上方再投资事件重复。
      const nextCreate = await openCreate(page, s, { ex: s.confirmDay });
      await pickEventType(page, nextCreate, '分红再投资');
      await pickDay(page, nextCreate.getByLabel('再投资份额确认日（可选）', { exact: true }), s.confirmDay);
      await pickEventType(page, nextCreate, '现金分红');
      await expect(nextCreate.getByTestId('share-confirm-date-field')).toHaveCount(0);
      const cashEvent = await submitEvent(page, nextCreate);
      createdIds.push(cashEvent.event.id);
      expect(cashEvent.payload).not.toHaveProperty('share_confirm_date');
      expect((await getStored(page, s.headers, cashEvent.event.id)).share_confirm_date).toBeNull();
      expect(errors).toEqual([]);
    } finally {
      for (const id of createdIds) {
        const response = await page.request.delete(`/api/share-change-events/${id}`, { headers: s.headers });
        await expect(response).toBeOK();
      }
    }
  });

  test('同日登记可创建、确认弹窗回显确认日、编辑清空发 null', async ({ page }, testInfo) => {
    test.setTimeout(90_000);
    const errors = collectPageErrors(page);
    const s = await setupPortfolio(page, testInfo, 'E');
    // 标准事件除息日 D+1 须晚于最新快照日，故只生成 D 日快照；同日事件 D+2 不受影响。
    await seedHolding(page, s, [s.day]);
    const createdIds: number[] = [];
    try {
      // 同日登记（issue 核心诉求）：权益登记日 = 除息日，须已设确认日
      const sameDayDlg = await openCreate(page, s);
      await pickEventType(page, sameDayDlg, '分红再投资');
      await pickDay(page, sameDayDlg.getByLabel('再投资份额确认日（可选）', { exact: true }), s.confirmDay);
      await pickDay(page, sameDayDlg.getByLabel('权益登记日', { exact: true }), s.ex);
      const sameDay = await submitEvent(page, sameDayDlg);
      createdIds.push(sameDay.event.id);
      const sameDayStored = await getStored(page, s.headers, sameDay.event.id);
      expect(sameDayStored.entitlement_date).toBe(s.ex);
      expect(sameDayStored.share_confirm_date).toBe(s.confirmDay);

      // 标准日期（权益登记日有持仓快照）：供确认弹窗取预览。
      // 同组合内分红族自然键唯一，改用更早的登记日/除息日，与同日事件区分。
      const standardDlg = await openCreate(page, s, { entitlement: s.day, ex: s.entitlement });
      await pickEventType(page, standardDlg, '分红再投资');
      await pickDay(page, standardDlg.getByLabel('再投资份额确认日（可选）', { exact: true }), s.confirmDay);
      const standard = await submitEvent(page, standardDlg);
      createdIds.push(standard.event.id);

      const reinvestRows = () => page.locator('[data-testid^="share-event-"]').filter({ hasText: '分红再投资' });
      const standardRow = reinvestRows().filter({ hasText: s.day });
      const sameDayRow = reinvestRows().filter({ hasText: s.ex }).filter({ hasNotText: s.entitlement });
      await expect(standardRow).toHaveCount(1);
      await expect(sameDayRow).toHaveCount(1);

      // #775：确认弹窗日期取后端候选的 share_effective_date，不从列表行推断。
      const [preview] = await Promise.all([
        page.waitForResponse((r) => new URL(r.url()).pathname === `/api/share-change-events/${standard.event.id}/preview`),
        standardRow.getByTitle('确认', { exact: true }).click(),
      ]);
      expect(preview.ok(), await preview.text()).toBeTruthy();
      const confirmDlg = dialogByTitle(page, '确认份额变动事件');
      await expect(confirmDlg.getByText('再投资份额确认日', { exact: true })).toBeVisible();
      await expect(confirmDlg.getByTestId('event-confirm-preview').getByText(s.confirmDay, { exact: true })).toHaveCount(1);
      await expect(confirmDlg.locator('button#confirm_share_confirm_date')).toHaveText(s.confirmDay);
      await confirmDlg.getByRole('button', { name: '取消', exact: true }).click();
      await expect(confirmDlg).toBeHidden();

      // 编辑清空 = 显式 null：标准日期事件清空后落库为 null
      await standardRow.getByTitle('编辑', { exact: true }).click();
      const edit = dialogByTitle(page, '编辑份额变动事件');
      const editTrigger = () => edit.getByLabel('再投资份额确认日（可选）', { exact: true });
      await expect(editTrigger()).toHaveText(s.confirmDay);
      await edit.getByTestId('share-confirm-date-field').getByRole('button', { name: '清除日期' }).click();
      await expect(editTrigger()).toHaveText('默认除息日到账');
      const cleared = await submitEvent(page, edit, standard.event.id);
      expect(cleared.payload).toHaveProperty('share_confirm_date', null);
      expect((await getStored(page, s.headers, standard.event.id)).share_confirm_date).toBeNull();

      // 同日事件清空会被后端拒（无确认日时仍要求 ex > entitlement）：请求确实发出去了
      await sameDayRow.getByTitle('编辑', { exact: true }).click();
      await expect(editTrigger()).toHaveText(s.confirmDay);
      await edit.getByTestId('share-confirm-date-field').getByRole('button', { name: '清除日期' }).click();
      const writes = trackEventWrites(page, sameDay.event.id);
      const [rejected] = await Promise.all([
        page.waitForResponse((r) => r.request().method() === 'PUT'
          && new URL(r.url()).pathname === `/api/share-change-events/${sameDay.event.id}`),
        edit.getByRole('button', { name: '保存', exact: true }).click(),
      ]);
      writes.stop();
      expect(rejected.status()).toBe(422);
      expect(writes.sent).toEqual([`/api/share-change-events/${sameDay.event.id}`]);
      await expect(
        page.getByTestId('toast-card').filter({ hasText: '更新失败' })
      ).toBeVisible();
      await edit.getByRole('button', { name: '取消', exact: true }).click();
      await expect(edit).toBeHidden();
      expect(errors).toEqual([]);
    } finally {
      for (const id of createdIds) {
        const response = await page.request.delete(`/api/share-change-events/${id}`, { headers: s.headers });
        await expect(response).toBeOK();
      }
    }
  });
});

test.describe('同日现金分红（#765，双端）', () => {
  test('同日创建须晚于除息日的到账日、pending 期快照放行、确认与到账全流程', async ({ page }, testInfo) => {
    test.setTimeout(120_000);
    const errors = collectPageErrors(page);
    const s = await setupPortfolio(page, testInfo, 'G');
    await seedHolding(page, s);

    // ① 创建：登记日改到与除息日同日 → 到账日字段切换为必填形态
    const create = await openCreate(page, s);
    await pickDay(page, create.getByLabel('权益登记日', { exact: true }), s.ex);
    await expect(create.getByLabel('现金到账日（必填）')).toBeVisible();
    await expect(create.getByTestId('cash-pay-date-field')).toContainText(
      '同日登记/除息：到账日必须晚于除息日'
    );

    // ② 未填到账日：客户端拦截（后端同口径 422），不发 POST
    let writes = trackEventWrites(page);
    await create.getByRole('button', { name: '创建', exact: true }).click();
    await expect(
      page.getByTestId('toast-card').filter({ hasText: '同日登记/除息的现金分红，现金到账日必须晚于除息日' }).first()
    ).toBeVisible();
    writes.stop();
    expect(writes.sent).toEqual([]);

    // ③ 到账日 == 除息日：仍拦截（须严格晚于）
    await pickDay(page, create.getByLabel('现金到账日（必填）'), s.ex);
    writes = trackEventWrites(page);
    await create.getByRole('button', { name: '创建', exact: true }).click();
    await expect(
      page.getByTestId('toast-card').filter({ hasText: '同日登记/除息的现金分红，现金到账日必须晚于除息日' }).first()
    ).toBeVisible();
    writes.stop();
    expect(writes.sent).toEqual([]);

    // ④ 到账日 > 除息日：创建成功并落库
    await pickDay(page, create.getByLabel('现金到账日（必填）'), s.confirmDay);
    const created = await submitEvent(page, create);
    const storedEvent = await getStored(page, s.headers, created.event.id);
    expect(storedEvent).toMatchObject({
      event_type: 'cash_dividend', status: 'pending',
      entitlement_date: s.ex, ex_date: s.ex, cash_pay_date: s.confirmDay,
    });

    const row = page.locator('[data-testid^="share-event-"]').filter({ hasText: '现金分红' });
    await expect(row.getByTestId('event-cash-pay-date')).toHaveText(s.confirmDay);

    // ⑤ pending 期除息日快照放行（统一前会被闸门阻断）：事件仍未确认也能生成
    const generated = await post<{ success: boolean }>(page, s.headers, '/api/snapshots/generate', {
      portfolio_code: s.code,
      target_date: s.ex,
    });
    expect(generated.success).toBe(true);
    expect((await getStored(page, s.headers, created.event.id)).status).toBe('pending');

    // ⑥ 编辑弹窗同日拦截：清空到账日后保存被客户端挡住、不发 PUT
    await row.getByTitle('编辑', { exact: true }).click();
    const edit = dialogByTitle(page, '编辑份额变动事件');
    await expect(edit.getByLabel('现金到账日（必填）')).toHaveText(s.confirmDay);
    await edit.getByTestId('cash-pay-date-field').getByRole('button', { name: '清除日期' }).click();
    writes = trackEventWrites(page, created.event.id);
    await edit.getByRole('button', { name: '保存', exact: true }).click();
    await expect(
      edit.getByText('同日登记/除息的现金分红，到账日必须晚于除息日', { exact: true })
    ).toBeVisible();
    writes.stop();
    expect(writes.sent).toEqual([]);
    await edit.getByRole('button', { name: '取消', exact: true }).click();
    await expect(edit).toBeHidden();

    // ⑦ 确认弹窗：预览按除息日快照基数计算（1000 份 × 0.5 = ¥500.00），
    //    到账日候选回显必填形态，确认后落库 confirmed
    const [preview] = await Promise.all([
      page.waitForResponse((r) => new URL(r.url()).pathname === `/api/share-change-events/${created.event.id}/preview`),
      row.getByTitle('确认', { exact: true }).click(),
    ]);
    expect(preview.ok(), await preview.text()).toBeTruthy();
    expect((await preview.json()).preview).toMatchObject({
      event_type: 'cash_dividend', entitlement_shares: 1000,
      cash_change: 500, cash_effective_date: s.confirmDay,
    });
    const confirmDlg = dialogByTitle(page, '确认份额变动事件');
    await expect(confirmDlg.getByLabel('现金到账日（必填）')).toBeVisible();
    await expect(confirmDlg.locator('button#confirm_cash_pay_date')).toHaveText(s.confirmDay);
    await expect(confirmDlg.getByTestId('confirm-cash-pay-date-field')).toContainText(
      '同日登记/除息：到账日必须晚于除息日'
    );
    const confirmPath = `/api/share-change-events/${created.event.id}/confirm`;
    const [confirmReq] = await Promise.all([
      page.waitForRequest((r) => r.method() === 'POST' && new URL(r.url()).pathname === confirmPath),
      confirmDlg.getByRole('button', { name: '确认', exact: true }).click(),
    ]);
    expect(confirmReq.postDataJSON()).toEqual({
      event_type: 'cash_dividend', cash_pay_date: s.confirmDay,
    });
    const confirmResp = await page.waitForResponse((r) => new URL(r.url()).pathname === confirmPath);
    expect(confirmResp.ok(), await confirmResp.text()).toBeTruthy();
    await expect(confirmDlg).toBeHidden();
    expect(await getStored(page, s.headers, created.event.id)).toMatchObject({
      status: 'confirmed', cash_change: 500,
    });
    await expect(row).toContainText('已确认');

    // ⑧ 到账日快照：现金入账日可正常生成（在途窗口关闭的账务由后端集成测试钉住）
    const arrival = await post<{ success: boolean }>(page, s.headers, '/api/snapshots/generate', {
      portfolio_code: s.code,
      target_date: s.confirmDay,
    });
    expect(arrival.success).toBe(true);
    expect(errors).toEqual([]);
  });
});

test.describe('每份分红金额正数校验（#764，双端）', () => {
  test('新建与编辑对 0/负值内联拦截不发请求，正值落库不变', async ({ page }, testInfo) => {
    test.setTimeout(90_000);
    const errors = collectPageErrors(page);
    const s = await setupPortfolio(page, testInfo, 'F');
    await seedHolding(page, s);
    const create = await openCreate(page, s);
    const divCash = create.getByLabel('每份分红金额（元）', { exact: true });
    const inline = create.getByText('每份分红金额必须大于 0', { exact: true });
    const createdIds: number[] = [];
    try {
      // 现金分红：0 值内联报错且不发 POST。openCreate 已预填 0.5（#522 用例断言
      // 0.5 × 基数份额 = 500 现金），故此处显式清零；表单初值本身也是 0，两者落到
      // 拦截判据上是同一份 formData 状态。
      await divCash.fill('0');
      await expect(divCash).toHaveValue('0');
      let writes = trackEventWrites(page);
      await create.getByRole('button', { name: '创建', exact: true }).click();
      await expect(inline).toBeVisible();
      writes.stop();
      expect(writes.sent).toEqual([]);

      // 红利再投资：负值（#743 处置期实测可创建，算出 shares_change = -3.86）同样拦截
      await pickEventType(page, create, '分红再投资');
      await expect(inline).toHaveCount(0);
      await divCash.fill('-0.0039');
      writes = trackEventWrites(page);
      await create.getByRole('button', { name: '创建', exact: true }).click();
      await expect(inline).toBeVisible();
      writes.stop();
      expect(writes.sent).toEqual([]);

      // 正值：拦截解除，正常创建落库
      await divCash.fill('0.5');
      await expect(inline).toHaveCount(0);
      const created = await submitEvent(page, create);
      createdIds.push(created.event.id);
      expect(created.payload).toHaveProperty('div_cash', 0.5);
      expect((await getStored(page, s.headers, created.event.id)).div_cash).toBe(0.5);

      // 编辑弹窗同口径：0/负值内联拦截不发 PUT，正值可保存
      const row = page.locator('[data-testid^="share-event-"]').filter({ hasText: '分红再投资' });
      await row.getByTitle('编辑', { exact: true }).click();
      const edit = dialogByTitle(page, '编辑份额变动事件');
      const editDivCash = edit.getByLabel('每份分红金额（元）', { exact: true });
      const editInline = edit.getByText('每份分红金额必须大于 0', { exact: true });
      await expect(editDivCash).toHaveValue('0.5');
      for (const bad of ['0', '-0.0039']) {
        await editDivCash.fill(bad);
        const putWrites = trackEventWrites(page, created.event.id);
        await edit.getByRole('button', { name: '保存', exact: true }).click();
        await expect(editInline).toBeVisible();
        putWrites.stop();
        expect(putWrites.sent).toEqual([]);
      }
      await editDivCash.fill('0.8');
      await expect(editInline).toHaveCount(0);
      const updated = await submitEvent(page, edit, created.event.id);
      expect(updated.payload).toHaveProperty('div_cash', 0.8);
      expect((await getStored(page, s.headers, created.event.id)).div_cash).toBe(0.8);
      expect(errors).toEqual([]);
    } finally {
      for (const id of createdIds) {
        const response = await page.request.delete(`/api/share-change-events/${id}`, { headers: s.headers });
        await expect(response).toBeOK();
      }
    }
  });
});
