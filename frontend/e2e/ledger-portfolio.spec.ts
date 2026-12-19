// 夹具只经 API 写入自建组合，按 project/worker/retry 隔离。
import { test, expect, type Locator, type Page } from '@playwright/test';
import {
  openAppAndAuth, isolatedPortfolioCode, pickCalendarDay, openPopover,
  dialogByTitle, toISODate, platformPopover,
  pickPlatformOption, settlePopovers, expectDialogSingleScroll,
} from './helpers';

type Headers = { Authorization: string };

async function createLedgerViaApi(page: Page, headers: Headers, code: string, activate = false) {
  const resp = await page.request.post('/api/portfolios', {
    headers,
    data: { code, name: `台账夹具 ${code}`, kind: 'ledger', owner_investor_code: 'ADMIN' },
  });
  expect(resp, `创建台账组合 ${resp.status()} ${await resp.text()}`).toBeOK();
  if (activate) {
    const act = await page.request.post(`/api/portfolios/${code}/activate`, { headers });
    expect(act, `激活台账组合 ${act.status()} ${await act.text()}`).toBeOK();
  }
}

// gotoPortfolioDetail 的类型只接受两种净值种子码；台账沿用本 spec 的自建 code 导航。
async function gotoDetailAndWait(page: Page, code: string) {
  await page.goto(`/portfolio/${code}`);
  await page.getByRole('heading', { level: 1 }).first().waitFor({ state: 'visible', timeout: 15_000 });
}

function dayOffset(days: number): string {
  const date = new Date();
  date.setDate(date.getDate() + days);
  return toISODate(date);
}

async function seedEntry(page: Page, headers: Headers, code: string, date: string, value: number, platform = 'HBZQ') {
  const resp = await page.request.post(`/api/portfolios/${code}/ledger/entries`, {
    headers, data: { platform_code: platform, value_date: date, market_value: value, asset_kind: 'non_cash' },
  });
  expect(resp, `市值种子 ${resp.status()} ${await resp.text()}`).toBeOK();
  return resp.json() as Promise<{ id: number }>;
}

async function seedFlow(page: Page, headers: Headers, code: string, date: string, amount: number) {
  const resp = await page.request.post(`/api/portfolios/${code}/ledger/flows`, {
    headers, data: { platform_code: 'HBZQ', flow_date: date, direction: 'inflow', amount },
  });
  expect(resp, `进出种子 ${resp.status()} ${await resp.text()}`).toBeOK();
  return resp.json() as Promise<{ id: number }>;
}

async function openUpdate(page: Page, hasFlows: boolean): Promise<Locator> {
  await page.getByTestId('ledger-update-add').click();
  const dlg = dialogByTitle(page, '更新收益');
  await dlg.getByRole('button', { name: hasFlows ? '有资金进出' : '没有资金进出', exact: true }).click();
  return dlg;
}

async function choosePlatform(page: Page, row: Locator, code: string) {
  await openPopover(page, row.getByTestId('platform-trigger'), platformPopover(page));
  await pickPlatformOption(platformPopover(page), code);
}

async function chooseOption(page: Page, trigger: Locator, name: string) {
  const option = page.getByRole('option', { name, exact: true });
  await openPopover(page, trigger, option);
  await option.click();
  await settlePopovers(page);
}

async function submitUpdate(page: Page, dlg: Locator, code: string) {
  const [resp] = await Promise.all([
    page.waitForResponse((response) => response.url().endsWith(`/api/portfolios/${code}/ledger/updates`) && response.request().method() === 'POST'),
    dlg.getByRole('button', { name: '提交更新', exact: true }).click(),
  ]);
  expect(resp.ok(), `更新收益 ${resp.status()} ${await resp.text()}`).toBe(true);
  await expect(dlg).toBeHidden();
  return resp.request().postDataJSON();
}

function entryRow(page: Page, date: string, platform = 'HBZQ') {
  return page.locator(`[data-testid^="ledger-entry-row-"][data-platform-code="${platform}"][data-value-date="${date}"]`);
}

async function loginAsViewer(page: Page): Promise<void> {
  await page.context().clearCookies();
  await page.evaluate(() => window.localStorage.clear());
  await page.goto('/login');
  await page.getByLabel('用户名').fill('VIEWER');
  await page.getByLabel('密码').fill('viewer123');
  await page.getByRole('button', { name: '登录' }).click();
  await page.waitForURL(/\/(m\/)?dashboard/, { waitUntil: 'domcontentloaded' });
}

test.describe('台账型组合视图（#1086 v2）', () => {
  test('draft：无首购文案、有激活引导、不渲染登记入口（断言1 + S3）', async ({ page }, testInfo) => {
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('E905D', testInfo, 'L');
    await createLedgerViaApi(page, headers, code);
    await gotoDetailAndWait(page, code);
    await expect(page.getByText('请执行首次申购')).toHaveCount(0);
    await expect(page.getByText('初始净值固定为 1.0000')).toHaveCount(0);
    await expect(page.getByText('组合尚未激活')).toBeVisible();
    await expect(page.getByTestId('ledger-activate')).toBeVisible();
    await expect(page.getByTestId('ledger-update-add')).toHaveCount(0);
    await expect(page.getByTestId('ledger-entry-add')).toHaveCount(0);
    await expect(page.getByTestId('ledger-flow-add')).toHaveCount(0);
    await expect(page.getByText('资产分布')).toHaveCount(0);
    await expect(page.getByText('净值走势')).toHaveCount(0);
  });

  test('active：UI 两分支、多平台多进出批量成功；现金--、较上次与累计TWR（双端截图）', async ({ page }, testInfo) => {
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('E905A', testInfo, 'L');
    await createLedgerViaApi(page, headers, code, true);
    await gotoDetailAndWait(page, code);
    await expect(page.getByTestId('ledger-entry-add')).toHaveCount(0);
    await expect(page.getByTestId('ledger-flow-add')).toHaveCount(0);
    const firstDay = dayOffset(-4);
    const lastDay = dayOffset(-2);
    const dlg = await openUpdate(page, true);
    await pickCalendarDay(page, dlg.locator('button#ledger-update-date'), firstDay);
    const valueRows = dlg.getByTestId('ledger-update-entry');
    await expect(valueRows).toHaveCount(1); // 不强迫登记系统所有平台
    await choosePlatform(page, valueRows.nth(0), 'HBZQ');
    await expect(valueRows.nth(0).getByLabel('市值（元）')).toHaveValue('');
    await valueRows.nth(0).getByLabel('市值（元）').fill('100');
    await dlg.getByRole('button', { name: '添加平台', exact: true }).click();
    await choosePlatform(page, valueRows.nth(1), 'ZB');
    await valueRows.nth(1).getByLabel('市值（元）').fill('200');
    await chooseOption(page, valueRows.nth(1).getByRole('combobox'), '现金类');
    const flowRows = dlg.getByTestId('ledger-update-flow');
    await choosePlatform(page, flowRows.nth(0), 'HBZQ');
    await flowRows.nth(0).getByLabel('金额（元）').fill('120');
    await flowRows.nth(0).getByLabel('进出备注（可选）').fill('第一笔');
    await dlg.getByRole('button', { name: '添加资金进出', exact: true }).click();
    await choosePlatform(page, flowRows.nth(1), 'HBZQ');
    await chooseOption(page, flowRows.nth(1).getByRole('combobox'), '流出（撤资）');
    await flowRows.nth(1).getByLabel('金额（元）').fill('20');
    await dlg.getByRole('button', { name: '添加资金进出', exact: true }).click();
    await choosePlatform(page, flowRows.nth(2), 'ZB');
    await flowRows.nth(2).getByLabel('金额（元）').fill('200');
    await expect(dlg.getByTestId('ledger-update-total')).toHaveText('输入合计资产：¥300.00');
    await expectDialogSingleScroll(dlg, '更新收益批量表单', { bottomAction: dlg.getByRole('button', { name: '提交更新' }) });
    const device = testInfo.project.name === 'mobile' ? 'mobile' : 'desktop';
    await dlg.screenshot({ path: testInfo.outputPath(`ledger-updates-${device}-form.png`) });
    const payload = await submitUpdate(page, dlg, code);
    expect(payload.entries).toHaveLength(2);
    expect(payload.flows).toHaveLength(3);
    expect(payload.flows[1]).toMatchObject({ platform_code: 'HBZQ', direction: 'outflow', amount: 20 });
    expect(payload.value_date).toBe(firstDay);
    await expect(page.locator('[data-testid^="ledger-flow-row-"]')).toHaveCount(3);
    await expect(entryRow(page, firstDay).getByTestId('ledger-entry-prev-return')).toHaveText('--');
    await expect(entryRow(page, firstDay)).toContainText('首次记录');
    await expect(entryRow(page, firstDay, 'ZB').getByTestId('ledger-entry-prev-return')).toHaveText('--');

    const next = await openUpdate(page, false);
    await pickCalendarDay(page, next.locator('button#ledger-update-date'), lastDay);
    const equity = next.getByTestId('ledger-update-entry').filter({ hasText: '(HBZQ)' });
    const cash = next.getByTestId('ledger-update-entry').filter({ hasText: '(ZB)' });
    await expect(equity.getByTestId('ledger-update-previous')).toContainText(`${firstDay} · ¥100.00`);
    await expect(equity.getByLabel('市值（元）')).toHaveValue('');
    await expect(cash.getByLabel('市值（元）')).toHaveValue('');
    await equity.getByLabel('市值（元）').fill('110');
    await cash.getByLabel('市值（元）').fill('200');
    const nextPayload = await submitUpdate(page, next, code);
    expect(nextPayload.flows).toEqual([]);
    await expect(entryRow(page, lastDay).getByTestId('ledger-entry-prev-return')).toHaveText('+10.00%');
    await expect(entryRow(page, lastDay).getByTestId('ledger-entry-prev-return')).toHaveClass(/text-gain/);
    await expect(entryRow(page, lastDay, 'ZB').getByTestId('ledger-entry-prev-return')).toHaveText('--');
    await expect(page.getByTestId('ledger-performance-twr')).not.toHaveText('--');
    await expect(page.getByTestId('ledger-performance-as-of')).toContainText(`截至 ${lastDay} · 2天前更新`);
    await expect(page.getByTestId('ledger-totals-as-of')).toHaveText(`截至 ${lastDay}`);
    await expect(page.getByText('MWR 年化', { exact: true })).toBeVisible();
    await expect(page.getByText('累计 TWR', { exact: true })).toBeVisible();
    await expect(page.getByText('计入本金进出 3 笔')).toBeVisible();
    for (const label of ['区间收益与年化', '近1月', '近3月', '近6月', '今年以来', '近1年', '近3年', '最大回撤', '年化波动率', '期初净值', '净值走势', '资产分布']) {
      await expect(page.getByText(label, { exact: true })).toHaveCount(0);
    }
    await page.getByRole('columnheader', { name: '较上次', exact: true }).scrollIntoViewIfNeeded();
    await page.getByRole('table').first().locator('..').screenshot({ path: testInfo.outputPath(`ledger-updates-${device}-previous-return.png`) });
    await page.screenshot({ path: testInfo.outputPath(`ledger-updates-${device}.png`), fullPage: true });
  });

  test('回填日期参照严格早于所选日期；上次记录不预填、真实零收益不丢失', async ({ page }, testInfo) => {
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('E1086B', testInfo, 'L');
    await createLedgerViaApi(page, headers, code, true);
    const d0 = dayOffset(-6), d1 = dayOffset(-4), d2 = dayOffset(-2), d3 = dayOffset(-1);
    await seedEntry(page, headers, code, d0, 100);
    await seedEntry(page, headers, code, d2, 200);
    await seedEntry(page, headers, code, d3, 200);
    await gotoDetailAndWait(page, code);
    await expect(entryRow(page, d3).getByTestId('ledger-entry-prev-return')).toHaveText('0.00%');
    const dlg = await openUpdate(page, false);
    const row = dlg.getByTestId('ledger-update-entry');
    await pickCalendarDay(page, dlg.locator('button#ledger-update-date'), d3);
    await expect(row.getByTestId('ledger-update-previous')).toHaveText(`上次记录：${d2} · ¥200.00`);
    await expect(row.getByText(/该平台当日已有市值记录/)).toBeVisible();
    await pickCalendarDay(page, dlg.locator('button#ledger-update-date'), d0);
    await expect(row.getByTestId('ledger-update-previous')).toHaveText('上次记录：无更早记录');
    await pickCalendarDay(page, dlg.locator('button#ledger-update-date'), d1);
    await expect(row.getByTestId('ledger-update-previous')).toHaveText(`上次记录：${d0} · ¥100.00`);
    await expect(row.getByLabel('市值（元）')).toHaveValue('');
    await row.getByLabel('市值（元）').fill('150');
    await dlg.getByRole('button', { name: '添加平台', exact: true }).click();
    await dlg.getByRole('button', { name: '移除平台 2', exact: true }).click();
    await submitUpdate(page, dlg, code);
    await expect(entryRow(page, d1).getByTestId('ledger-entry-prev-return')).toHaveText('+50.00%');
    await expect(entryRow(page, d2).getByTestId('ledger-entry-prev-return')).toHaveText('+33.33%');
    await expect(entryRow(page, d3).getByTestId('ledger-entry-prev-return')).toHaveText('0.00%');
    await expect(page.getByTestId('ledger-performance-twr')).toHaveText('+100.00%');
    await expect(page.getByTestId('ledger-performance-as-of')).toContainText(d3);
  });

  test('同日市值不隐式覆盖；已有估值时可仅提交flows且entries为空', async ({ page }, testInfo) => {
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('E1086F', testInfo, 'L');
    await createLedgerViaApi(page, headers, code, true);
    const today = dayOffset(0);
    await seedEntry(page, headers, code, today, 100);
    await gotoDetailAndWait(page, code);
    let posts = 0;
    page.on('request', (request) => { if (request.url().endsWith(`/ledger/updates`) && request.method() === 'POST') posts++; });
    const dlg = await openUpdate(page, true);
    await pickCalendarDay(page, dlg.locator('button#ledger-update-date'), today);
    await expect(dlg.getByText(/该平台当日已有市值记录/)).toBeVisible();
    const row = dlg.getByTestId('ledger-update-entry');
    await row.getByLabel('市值（元）').fill('999');
    const flow = dlg.getByTestId('ledger-update-flow');
    await choosePlatform(page, flow, 'HBZQ');
    await flow.getByLabel('金额（元）').fill('100');
    await dlg.getByRole('button', { name: '提交更新' }).click();
    await expect(dlg.getByText('该平台当日已有市值记录，请到历史记录编辑；仅登记资金进出时请将市值留空')).toBeVisible();
    expect(posts).toBe(0);
    await row.getByLabel('市值（元）').fill('');
    const payload = await submitUpdate(page, dlg, code);
    expect(payload.entries).toEqual([]);
    expect(payload.flows).toHaveLength(1);
    expect(posts).toBe(1);
    await expect(entryRow(page, today)).toContainText('¥100.0000');
    await expect(page.locator('[data-testid^="ledger-entry-row-"]')).toHaveCount(1);
  });

  test('删除配对估值后TWR降级；历史进出原日期纠错与市值编辑路径保留', async ({ page }, testInfo) => {
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('E1086H', testInfo, 'L');
    await createLedgerViaApi(page, headers, code, true);
    const d0 = dayOffset(-6), d1 = dayOffset(-4), d2 = dayOffset(-2);
    await seedEntry(page, headers, code, d0, 100);
    await seedFlow(page, headers, code, d0, 100);
    const paired = await seedEntry(page, headers, code, d1, 150);
    const flow = await seedFlow(page, headers, code, d1, 50);
    const last = await seedEntry(page, headers, code, d2, 160);
    await gotoDetailAndWait(page, code);
    await expect(page.getByTestId('ledger-performance-twr')).not.toHaveText('--');
    await page.getByTestId(`ledger-entry-delete-${paired.id}`).click();
    const confirm = page.getByRole('alertdialog');
    await expect(confirm).toContainText('配对估值缺失');
    await confirm.getByRole('button', { name: '确认删除' }).click();
    await expect(page.getByTestId(`ledger-entry-row-${paired.id}`)).toHaveCount(0);
    await expect(page.getByTestId('ledger-performance-twr')).toHaveText('--');
    await expect(page.getByTestId('ledger-performance')).toContainText('计算范围内资金进出缺少同平台同日估值');
    await expect(entryRow(page, d2).getByTestId('ledger-entry-prev-return')).toHaveText('--');
    await expect(entryRow(page, d2)).toContainText('资金进出缺少同平台同日估值');
    await page.getByTestId(`ledger-flow-edit-${flow.id}`).click();
    const flowDlg = dialogByTitle(page, '编辑本金进出');
    await expect(flowDlg).toContainText('保持原日期可纠正金额、方向与备注');
    await flowDlg.getByLabel('金额（元）').fill('40');
    await flowDlg.getByLabel('备注（可选）').fill('历史金额纠错');
    await flowDlg.getByRole('button', { name: '保存', exact: true }).click();
    await expect(flowDlg).toBeHidden();
    await expect(page.getByTestId(`ledger-flow-row-${flow.id}`)).toContainText('¥40.00');
    await expect(page.getByTestId(`ledger-flow-row-${flow.id}`)).toContainText('历史金额纠错');
    await page.getByTestId(`ledger-entry-edit-${last.id}`).click();
    const entryDlg = dialogByTitle(page, '编辑市值记录');
    await expect(entryDlg.getByLabel('市值日期')).toBeDisabled();
    await entryDlg.getByLabel('市值（元）').fill('170');
    await entryDlg.getByRole('button', { name: '保存', exact: true }).click();
    await expect(entryDlg).toBeHidden();
    await expect(page.getByTestId(`ledger-entry-row-${last.id}`)).toContainText('¥170.0000');
    await expect(page.getByTestId('ledger-performance-twr')).toHaveText('--');
    const device = testInfo.project.name === 'mobile' ? 'mobile' : 'desktop';
    await page.screenshot({ path: testInfo.outputPath(`ledger-updates-${device}-missing-valuation.png`), fullPage: true });
  });

  test('重新打开更新收益刷新跨会话参照；重取期间禁止提交、失败可重试', async ({ page }, testInfo) => {
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('E1148R', testInfo, 'L');
    await createLedgerViaApi(page, headers, code, true);
    const previousDay = dayOffset(-2);
    const today = dayOffset(0);
    await seedEntry(page, headers, code, previousDay, 100);
    await gotoDetailAndWait(page, code);
    await expect(entryRow(page, previousDay)).toBeVisible();
    const entryUrl = new RegExp(`/api/portfolios/${code}/ledger/entries(?:\\?|$)`);
    const firstRead = page.waitForResponse(entryUrl);
    const platformsRead = page.waitForResponse(/\/api\/platforms(?:\?|$)/);
    const dlg = await openUpdate(page, false);
    expect((await firstRead).ok()).toBe(true);
    expect((await platformsRead).ok()).toBe(true);
    await pickCalendarDay(page, dlg.locator('button#ledger-update-date'), today);
    const row = dlg.getByTestId('ledger-update-entry');
    await expect(row.getByTestId('ledger-update-previous')).toContainText(`${previousDay} · ¥100.00`);
    await row.getByLabel('市值（元）').fill('321');
    await row.getByLabel('市值备注（可选）').fill('刷新保留草稿');
    await seedEntry(page, headers, code, dayOffset(-1), 200);
    await seedEntry(page, headers, code, today, 250);
    let releaseRead!: () => void;
    const readGate = new Promise<void>((resolve) => { releaseRead = resolve; });
    await page.route(entryUrl, async (route) => { await readGate; await route.continue(); });
    const nextRead = page.waitForRequest((request) => entryUrl.test(request.url()) && request.method() === 'GET');
    await dlg.getByRole('button', { name: '取消', exact: true }).click();
    await expect(dlg).toBeHidden();
    await page.getByTestId('ledger-update-add').click();
    await nextRead;
    await expect(dlg.getByText('正在刷新平台与历史记录')).toBeVisible();
    await expect(dlg.getByRole('button', { name: '提交更新', exact: true })).toBeDisabled();
    releaseRead();
    await expect(dlg.getByRole('button', { name: '没有资金进出', exact: true })).toBeEnabled();
    await dlg.getByRole('button', { name: '没有资金进出', exact: true }).click();
    await pickCalendarDay(page, dlg.locator('button#ledger-update-date'), today);
    await expect(row.getByTestId('ledger-update-previous')).toContainText(`${dayOffset(-1)} · ¥200.00`);
    await expect(dlg.getByText(/该平台当日已有市值记录，请到历史记录编辑，不会自动覆盖/)).toBeVisible();
    await row.getByLabel('市值（元）').fill('321');
    await row.getByLabel('市值备注（可选）').fill('刷新保留草稿');
    await page.unroute(entryUrl);
    let failRead = true;
    await page.route(entryUrl, async (route) => {
      if (failRead) await route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: { message: '参照刷新失败' } }) });
      else await route.continue();
    });
    await dlg.getByRole('button', { name: '取消', exact: true }).click();
    await expect(dlg).toBeHidden();
    await page.getByTestId('ledger-update-add').click();
    await expect(dlg.getByText('加载失败：参照刷新失败')).toBeVisible();
    await expect(dlg.getByRole('button', { name: '没有资金进出', exact: true })).toBeDisabled();
    await expect(dlg.getByRole('button', { name: '提交更新', exact: true })).toBeDisabled();
    failRead = false;
    await dlg.getByRole('button', { name: '重试', exact: true }).click();
    await expect(dlg.getByText('加载失败：参照刷新失败')).toHaveCount(0);
    await expect(dlg.getByRole('button', { name: '没有资金进出', exact: true })).toBeEnabled();
    await dlg.getByRole('button', { name: '没有资金进出', exact: true }).click();
    await pickCalendarDay(page, dlg.locator('button#ledger-update-date'), today);
    await row.getByLabel('市值（元）').fill('321');
    await dlg.getByRole('button', { name: '提交更新', exact: true }).click();
    await expect(dlg.getByText('该平台当日已有市值记录，请到历史记录编辑；仅登记资金进出时请将市值留空')).toBeVisible();
    await expect(row.getByLabel('市值（元）')).toHaveValue('321');
    const device = testInfo.project.name === 'mobile' ? 'mobile' : 'desktop';
    await dlg.screenshot({ path: testInfo.outputPath(`ledger-refreshed-${device}.png`) });
  });

  test('提交失败保留日期/市值/多进出输入、禁重复、单层toast；关闭重开清空', async ({ page }, testInfo) => {
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('E1086W', testInfo, 'L');
    await createLedgerViaApi(page, headers, code, true);
    await gotoDetailAndWait(page, code);
    let posts = 0;
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => { release = resolve; });
    const endpoint = `**/api/portfolios/${code}/ledger/updates`;
    await page.route(endpoint, async (route) => {
      posts++;
      await gate;
      await route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: { message: '批量更新失败测试' } }) });
    });
    const dlg = await openUpdate(page, true);
    const today = dayOffset(0);
    await pickCalendarDay(page, dlg.locator('button#ledger-update-date'), today);
    await choosePlatform(page, dlg.getByTestId('ledger-update-entry'), 'HBZQ');
    await dlg.getByLabel('市值（元）').fill('120');
    await dlg.getByLabel('市值备注（可选）').fill('市值草稿');
    const flowRows = dlg.getByTestId('ledger-update-flow');
    await choosePlatform(page, flowRows.nth(0), 'HBZQ');
    await flowRows.nth(0).getByLabel('金额（元）').fill('100');
    await dlg.getByRole('button', { name: '添加资金进出' }).click();
    await choosePlatform(page, flowRows.nth(1), 'HBZQ');
    await chooseOption(page, flowRows.nth(1).getByRole('combobox'), '流出（撤资）');
    await flowRows.nth(1).getByLabel('金额（元）').fill('20');
    await flowRows.nth(1).getByLabel('进出备注（可选）').fill('撤资草稿');
    const request = page.waitForRequest((req) => req.url().endsWith(`/ledger/updates`) && req.method() === 'POST');
    await dlg.getByRole('button', { name: '提交更新' }).click();
    await request;
    await expect(dlg.getByRole('button', { name: '提交更新' })).toBeDisabled();
    await page.keyboard.press('Enter');
    expect(posts).toBe(1);
    release();
    const failureToast = page.getByTestId('toast-card').filter({ hasText: '更新失败' });
    await expect(failureToast).toHaveCount(1);
    await expect(failureToast).toContainText('批量更新失败测试');
    await expect(dlg.locator('button#ledger-update-date')).toHaveText(today);
    await expect(dlg.getByLabel('市值（元）')).toHaveValue('120');
    await expect(dlg.getByLabel('市值备注（可选）')).toHaveValue('市值草稿');
    await expect(flowRows).toHaveCount(2);
    await expect(flowRows.nth(1).getByRole('combobox')).toHaveText('流出（撤资）');
    await expect(flowRows.nth(1).getByLabel('金额（元）')).toHaveValue('20');
    await expect(flowRows.nth(1).getByLabel('进出备注（可选）')).toHaveValue('撤资草稿');
    await expect(dlg.getByRole('button', { name: '提交更新' })).toBeEnabled();
    const device = testInfo.project.name === 'mobile' ? 'mobile' : 'desktop';
    await dlg.screenshot({ path: testInfo.outputPath(`ledger-updates-${device}-failure.png`) });
    await dlg.getByRole('button', { name: '取消', exact: true }).click();
    const fresh = await openUpdate(page, true);
    await expect(fresh.locator('button#ledger-update-date')).toHaveText('选择日期（任意自然日）');
    await expect(fresh.getByLabel('市值（元）')).toHaveValue('');
    await expect(fresh.getByLabel('市值备注（可选）')).toHaveValue('');
    await expect(fresh.getByTestId('ledger-update-flow')).toHaveCount(1);
    await expect(fresh.getByLabel('金额（元）')).toHaveValue('');
  });

  for (const source of ['entries', 'platforms'] as const) {
    test(`${source}加载失败不能当空态，Dialog阻断提交并可重试恢复`, async ({ page }, testInfo) => {
      const headers = await openAppAndAuth(page);
      const code = isolatedPortfolioCode(source === 'entries' ? 'E1086E' : 'E1086P', testInfo, 'L');
      await createLedgerViaApi(page, headers, code, true);
      const endpoint = source === 'entries' ? new RegExp(`/api/portfolios/${code}/ledger/entries(?:\\?|$)`) : /\/api\/platforms(?:\?|$)/;
      await page.route(endpoint, (route) => route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: { message: `${source}读取故障` } }) }));
      await gotoDetailAndWait(page, code);
      await page.getByTestId('ledger-update-add').click();
      const dlg = dialogByTitle(page, '更新收益');
      await expect(dlg.getByText(`加载失败：${source}读取故障`)).toBeVisible();
      await expect(dlg.getByRole('button', { name: '提交更新' })).toHaveCount(0);
      await expect(dlg.getByText('无更早记录', { exact: true })).toHaveCount(0);
      if (source === 'entries') await expect(page.getByText('暂无市值记录', { exact: true })).toHaveCount(0);
      await page.unroute(endpoint);
      await Promise.all([
        page.waitForRequest((request) => endpoint.test(request.url())),
        dlg.getByRole('button', { name: '重试', exact: true }).click(),
      ]);
      await dlg.getByRole('button', { name: '没有资金进出', exact: true }).click();
      await expect(dlg.getByRole('button', { name: '提交更新' })).toBeEnabled();
      await expect(dlg.getByText(/读取故障/)).toHaveCount(0);
      await expect(dlg.getByTestId('ledger-update-entry')).toHaveCount(1);
    });
  }

  test('viewer：台账写入口不可见（S8，非仅提交403）', async ({ page }, testInfo) => {
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('E905V', testInfo, 'L');
    await createLedgerViaApi(page, headers, code, true);
    await loginAsViewer(page);
    await gotoDetailAndWait(page, code);
    await expect(page.getByText('台账汇总')).toBeVisible();
    await expect(page.getByTestId('ledger-update-add')).toHaveCount(0);
    await expect(page.getByTestId('ledger-entry-add')).toHaveCount(0);
    await expect(page.getByTestId('ledger-flow-add')).toHaveCount(0);
    await expect(page.getByTestId('ledger-activate')).toHaveCount(0);
  });

  test('仪表盘 R8 合并：台账计入总资产/总收益与活跃行XIRR（双端目检取证）', async ({ page }, testInfo) => {
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('E905R', testInfo, 'L');
    await createLedgerViaApi(page, headers, code, true);
    const today = dayOffset(0);
    await seedEntry(page, headers, code, today, 100);
    await seedFlow(page, headers, code, today, 100);
    await page.goto('/dashboard');
    await expect(page.getByTestId('dashboard-summary-total_value')).toBeVisible();
    await expect(page.getByTestId('dashboard-summary-total_profit')).toBeVisible();
    await expect(page.getByText('不含台账型')).toHaveCount(0);
    const row = page.locator(`[data-testid="dashboard-portfolio-row"][data-portfolio-code="${code}"]`);
    await expect(row.getByTestId('dashboard-portfolio-value')).toHaveText('¥100.00');
    await expect(row.getByTestId('dashboard-portfolio-profit')).toHaveText('¥0.00');
    await expect(row.getByTestId('dashboard-portfolio-xirr')).toHaveText('--');
    await page.locator('section[aria-label="家庭财务汇总"]').screenshot({ path: testInfo.outputPath('dashboard-r8-summary.png') });
    await row.screenshot({ path: testInfo.outputPath('dashboard-r8.png') });
  });

  test('S2：真实点击激活后汇总从--变0且更新入口出现（totals失效回归）', async ({ page }, testInfo) => {
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('E905S', testInfo, 'L');
    await createLedgerViaApi(page, headers, code);
    await gotoDetailAndWait(page, code);
    await expect(page.getByText('¥0.0000')).toHaveCount(0);
    await page.getByTestId('ledger-activate').click();
    await expect(page.getByTestId('toast-card').filter({ hasText: '激活成功' })).toBeVisible();
    await expect(page.getByText('¥0.0000').first()).toBeVisible();
    await expect(page.getByTestId('ledger-update-add')).toBeVisible();
  });

  test('绩效慢响应期间显示加载态，不提前宣称没有估值', async ({ page }, testInfo) => {
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('E1086L', testInfo, 'L');
    await createLedgerViaApi(page, headers, code, true);
    const today = dayOffset(0);
    await seedEntry(page, headers, code, today, 100);
    let release!: () => void;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    await page.route(`**/api/portfolios/${code}/performance`, async (route) => {
      await gate;
      await route.continue();
    });
    const request = page.waitForRequest((req) => req.url().endsWith(`/api/portfolios/${code}/performance`));
    await gotoDetailAndWait(page, code);
    await request;
    try {
      await expect(page.getByTestId('ledger-performance-loading')).toBeVisible();
      await expect(page.getByTestId('ledger-performance-loading')).toHaveAttribute('aria-busy', 'true');
      await expect(page.getByTestId('ledger-performance')).toHaveCount(0);
      await expect(page.getByText('暂无估值记录。', { exact: true })).toHaveCount(0);
    } finally {
      release();
    }
    await expect(page.getByTestId('ledger-performance-loading')).toHaveCount(0);
    await expect(page.getByTestId('ledger-performance-as-of')).toContainText(today);
  });

  test('B1：绩效请求失败渲染错误态+重试，而非收益--空态', async ({ page }, testInfo) => {
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('E905B', testInfo, 'L');
    await createLedgerViaApi(page, headers, code, true);
    const endpoint = `**/api/portfolios/${code}/performance`;
    await page.route(endpoint, (route) => route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: { message: '绩效服务故障' } }) }));
    await gotoDetailAndWait(page, code);
    await expect(page.getByText('绩效服务故障')).toBeVisible();
    await expect(page.getByTestId('ledger-performance')).toHaveCount(0);
    await expect(page.getByRole('button', { name: /重试/ })).toBeVisible();
    await page.unroute(endpoint);
    await page.getByRole('button', { name: /重试/ }).click();
    await expect(page.getByTestId('ledger-performance-twr')).toHaveText('--');
    await expect(page.getByTestId('ledger-performance-mwr')).toHaveText('--');
    await expect(page.getByTestId('ledger-performance-as-of')).toHaveText('截至 --');
    await expect(page.getByText('绩效服务故障')).toHaveCount(0);
  });

  test('绩效原因解释与未来估值日期不显示负天数；保留短历史提示', async ({ page }, testInfo) => {
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('E1086D', testInfo, 'L');
    await createLedgerViaApi(page, headers, code, true);
    const future = dayOffset(2);
    await page.route(`**/api/portfolios/${code}/performance`, async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      await route.fulfill({ response, json: { ...body, as_of_date: future, twr_chained: null, twr_chained_reason: 'invalid_base', annualization_reliable: false, holding_days: 2, cash_flow_count: 1 } });
    });
    await gotoDetailAndWait(page, code);
    await expect(page.getByTestId('ledger-performance-twr')).toHaveText('--');
    await expect(page.getByTestId('ledger-performance')).toContainText('计算基准无效');
    await expect(page.getByTestId('ledger-performance')).toContainText('不足 90 天');
    await expect(page.getByTestId('ledger-performance-as-of')).toHaveText(`截至 ${future} · 估值日期在未来`);
    await expect(page.getByTestId('ledger-performance-as-of')).not.toContainText('-2天前');
  });
});
