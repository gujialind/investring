/**
 * 前端 E2E 测试：买入金额双字段联动（#193）
 *
 * 守护调仓交易表单「实际支付金额（含费，元）」/「净投入金额（扣费后，元）」
 * 双向联动契约，消除交割单录入口径错位（双重扣费陷阱）：
 *   - 正向联动：实付 + 手续费 → 净投入 = 实付 − 手续费；
 *   - 反向联动：净投入 + 手续费 → 实付 = 净投入 + 手续费；
 *   - 锚点跟随：手续费变化时按最后手改字段重算另一字段；
 *   - 手续费空/0 → 两字段相等；
 *   - 净额 ≤ 0 → 错误提示 + 提交禁用；
 *   - 提交契约：请求体仅含一个金额值且等于实付（含费）字段值；
 *   - 落库口径：创建后列表「金额」列显示净额；编辑 Dialog 预填双维度、差恰为手续费；
 *   - 卖出方向金额为纯派生量（#190）：只读展示毛额/实际到账，未填价格不展示。
 *
 * 数据说明：组合经 helpers 按 code 直达种子 draft 组合 E2E_PORT（#354），缺组合
 * 即硬失败、不 skip；表单交互用例（1-6、8）平台/产品数据缺失时仍优雅 skip。本 spec
 * 结构性绑定 E2E_PORT 而非 E2E_ACTIVE：落库用例（用例 7）依赖零快照组合的 1.0000
 * 首购窗口经 API「申购+确认」注入现金，在已有快照的 E2E_ACTIVE 上会 NAV_NOT_AVAILABLE。
 * 落库用例产品固定为种子场外基金 000300.OF（CN_OTC，#899）：不再取弹窗首项——产品列表
 * 按 created_at DESC（秒精度）排序，CI 负载跨秒时末位插入的 HK_MUTUAL 产品会排首项，
 * 其交易日按 HKEX 日历校验而 E2E 种子无 HKEX 行 → NON_TRADING_DAY 间歇红；固定 CN_OTC
 * 产品（走 SSE 日历、种子契约必含）消除排序非确定与日历缺口，硬失败不 skip（同 trade-in-transit）。
 * 种子零现金而买入创建按扣款平台校验可用现金，落库用例先经 API
 * 「申购+确认」向所选平台注入现金（申购确认日 T+1，申请日取交易日前一工作日，
 * 种子日历工作日即交易日；首购按净值 1.0 确认，残留申购不清理、重复注入无害）。
 * 交易日期经交易日历 API 锚定「today 起最近一个交易日」（#468）：周末/非交易日
 * 改选该日而非 test.skip，覆盖 7/7 确定化，消除跨日 skip→run 的 e2e-morph 假 diff。
 * 落库用例真实创建一笔买入并在用例内删除清理；创建前另经 API 清除同自然键
 * 残留（上轮中途失败或 CI 重试的遗留），防双 project 时间交叠/重试撞
 * DUPLICATE_TRADE。提交契约用例经 page.route 拦截 + abort，
 * 不落任何数据。双端复跑：TradesContent 为共享组件（「提交交易」Dialog 双端
 * 同构），mobile project 自动覆盖，无需单独用例。
 */
import { test, expect, type Page, type Locator } from '@playwright/test';
import {
  E2E_PORT,
  authHeaders,
  collectPageErrors,
  dialogByTitle,
  nearestTradingDay,
  openPopover,
  openSubmitTradeDialog,
  pickCalendarDay,
  pickFirstPlatformOption,
  pickFirstProduct,
  platformPopover,
  productOption,
  productPopover,
  settlePopovers,
  toISODate,
} from './helpers';

/** 选中首个交易平台（无平台数据优雅 skip），返回所选平台 code。
 *  注意：提交交易 Dialog 内有两个 SearchablePlatformSelect（交易平台 + 现金平台），
 *  触发按钮均挂 data-testid="platform-trigger"，须按 id 消歧 */
async function pickFirstPlatform(page: Page, dlg: Locator): Promise<string> {
  await openPopover(page, dlg.locator('button#platform_code'), platformPopover(page));
  return pickFirstPlatformOption(platformPopover(page));
}

/** 落库用例（用例 7）固定使用的场外基金（种子产品，confirm_days=1，CN_OTC 走 SSE 日历）。
 *  #899：不再用 pickFirstProduct 取弹窗首项——产品列表按 created_at DESC（秒精度）排序，
 *  种子末位插入的 HK_MUTUAL 产品 1001767344 在 CI 负载跨秒时会排到首项，而 HK_MUTUAL 交易日
 *  按 HKEX 日历校验（#777）、E2E 种子只铺 SSE 日历无 HKEX 行 → NON_TRADING_DAY 间歇红。
 *  固定 CN_OTC 产品同时消除「弹窗排序非确定」与「HKEX 日历缺口」两个成因；本用例守护金额
 *  联动落库口径，产品选择是 incidental，固定 CN 产品不损失覆盖（同 trade-in-transit 惯例）。 */
const LEDGER_PRODUCT = { code: '000300.OF', market: 'CN_OTC' } as const;

/** 在「提交交易」弹窗内显式选定 LEDGER_PRODUCT（搜索 code → 按 code+market 定位选项）。 */
async function pickLedgerProduct(page: Page, dlg: Locator): Promise<void> {
  await openPopover(page, dlg.locator('button#product_code'), productPopover(page));
  const popover = productPopover(page);
  await popover.getByPlaceholder('搜索产品代码/名称').fill(LEDGER_PRODUCT.code);
  const row = productOption(popover, LEDGER_PRODUCT.code, LEDGER_PRODUCT.market);
  await row.waitFor({ timeout: 10_000 });
  await row.click({ timeout: 10_000 });
  await settlePopovers(page);
}

/** 买入金额两输入框 */
const actualInput = (dlg: Locator) => dlg.getByLabel('实际支付金额（含费，元）');
const netInput = (dlg: Locator) => dlg.getByLabel('净投入金额（扣费后，元）');
const feeInput = (dlg: Locator) => dlg.getByLabel('手续费（元）');

/**
 * 清除同自然键的残留 pending 买入（组合/产品/市场/平台/方向/交易日）。
 * 用例中途失败或 CI 重试（retries: 2）会残留上一轮创建的交易，不清除则本轮
 * 创建撞 DUPLICATE_TRADE（fullyParallel 双 project 时间交叠同样命中）。
 */
async function purgePendingSameBuys(
  page: Page,
  headers: { Authorization: string },
  portfolioCode: string,
  productCode: string,
  market: string,
  platformCode: string,
  tradeDateISO: string,
): Promise<void> {
  const qs = new URLSearchParams({
    portfolio_code: portfolioCode,
    status: 'pending',
    trade_type: 'buy',
    product_code: productCode,
    market,
    platform_code: platformCode,
    trade_date_start: tradeDateISO,
    trade_date_end: tradeDateISO,
    page_size: '50',
  });
  const listResp = await page.request.get(`/api/trades?${qs.toString()}`, { headers });
  expect(listResp.ok(), `残留清理：查询失败 ${listResp.status()}`).toBeTruthy();
  const { items } = (await listResp.json()) as { items: { id: number }[] };
  for (const t of items) {
    const delResp = await page.request.delete(`/api/trades/${t.id}`, { headers });
    expect(delResp.ok(), `残留清理：删除 #${t.id} 失败 ${delResp.status()}`).toBeTruthy();
  }
}

/**
 * 经 API「申购+确认」给指定平台注入可用现金（种子零现金，买入创建按扣款平台
 * 校验可用现金）。申购确认日为申请日下一交易日（T+1），故申请日取交易日前一
 * 工作日，使 CASH 腿 confirm_date 恰落交易日当天计入可用现金；种子日历工作日
 * 即交易日，倒推跳周末即可。残留申购不清理：E2E 库每次运行重建，双 project
 * 会以同一自然键再注入一次——本 helper 的语义就是重复注资，故显式
 * `allow_duplicate` 放行（#994 默认按自然键拦截，不全局关闭防重）。
 */
async function injectCashViaSubscription(
  page: Page,
  headers: { Authorization: string },
  portfolioCode: string,
  platformCode: string,
  tradeDateISO: string,
): Promise<void> {
  const apply = new Date(`${tradeDateISO}T00:00:00`);
  do {
    apply.setDate(apply.getDate() - 1);
  } while (apply.getDay() === 0 || apply.getDay() === 6);

  const createResp = await page.request.post('/api/subscriptions', {
    data: {
      portfolio_code: portfolioCode,
      investor_code: 'ADMIN',
      platform_code: platformCode,
      sub_type: 'subscribe',
      amount: 20000,
      apply_date: toISODate(apply),
      allow_duplicate: true,
    },
    headers,
  });
  expect(
    createResp.ok(),
    `注入现金：创建申购失败 ${createResp.status()} ${await createResp.text()}`
  ).toBeTruthy();
  const { id } = (await createResp.json()) as { id: number };
  const confirmResp = await page.request.post(`/api/subscriptions/${id}/confirm`, { headers });
  expect(
    confirmResp.ok(),
    `注入现金：确认申购失败 ${confirmResp.status()} ${await confirmResp.text()}`
  ).toBeTruthy();
}

test.describe('买入金额双字段联动（#193）', () => {
  // ---- 用例 1：正向联动——实付 1000 + fee 5 → 净投入 995.00 ----
  test('填实付与手续费后净投入自动联动', async ({ page }) => {
    const errors = collectPageErrors(page);
    const { dlg } = await openSubmitTradeDialog(page, E2E_PORT);

    await actualInput(dlg).fill('1000');
    // fee 未填时净额 = 实付（缺省 0 手续费）
    await expect(netInput(dlg)).toHaveValue('1000.00');
    await feeInput(dlg).fill('5');
    await expect(netInput(dlg)).toHaveValue('995.00');

    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  // ---- 用例 2：反向联动——净投入 995 + fee 5 → 实付 1000.00 ----
  test('填净投入与手续费后实付自动联动', async ({ page }) => {
    const errors = collectPageErrors(page);
    const { dlg } = await openSubmitTradeDialog(page, E2E_PORT);

    await netInput(dlg).fill('995');
    await expect(actualInput(dlg)).toHaveValue('995.00');
    await feeInput(dlg).fill('5');
    await expect(actualInput(dlg)).toHaveValue('1000.00');
    await expect(netInput(dlg)).toHaveValue('995');

    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  // ---- 用例 3：锚点跟随——改手续费按最后手改字段重算另一字段 ----
  test('手续费变化按锚点字段重算（锚在净投入/实付两种）', async ({ page }) => {
    const errors = collectPageErrors(page);
    const { dlg } = await openSubmitTradeDialog(page, E2E_PORT);

    // 锚在净投入：净额不变、实付重算
    await netInput(dlg).fill('995');
    await feeInput(dlg).fill('10');
    await expect(netInput(dlg)).toHaveValue('995');
    await expect(actualInput(dlg)).toHaveValue('1005.00');

    // 锚切实付：实付不变、净额重算
    await actualInput(dlg).fill('1000');
    await expect(netInput(dlg)).toHaveValue('990.00');
    await feeInput(dlg).fill('20');
    await expect(actualInput(dlg)).toHaveValue('1000');
    await expect(netInput(dlg)).toHaveValue('980.00');

    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  // ---- 用例 4：手续费空或 0 → 两字段相等 ----
  test('手续费为 0 时两字段数值相等', async ({ page }) => {
    const errors = collectPageErrors(page);
    const { dlg } = await openSubmitTradeDialog(page, E2E_PORT);

    await actualInput(dlg).fill('1000');
    await feeInput(dlg).fill('0');
    await expect(netInput(dlg)).toHaveValue('1000.00');

    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  // ---- 用例 5：净额 ≤ 0 → 错误提示 + 提交禁用 ----
  test('手续费不小于实付时提示错误且无法提交', async ({ page }) => {
    const errors = collectPageErrors(page);
    const { dlg } = await openSubmitTradeDialog(page, E2E_PORT);
    await pickFirstProduct(page, dlg);
    await pickFirstPlatform(page, dlg);

    await actualInput(dlg).fill('3');
    await feeInput(dlg).fill('5');
    await expect(netInput(dlg)).toHaveValue('-2.00');

    await expect(dlg.getByRole('alert').filter({ hasText: '净投入金额需大于 0' })).toBeVisible();
    await expect(dlg.getByRole('button', { name: '提交交易' })).toBeDisabled();

    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  // ---- 用例 6：提交契约——请求体仅含费值一个金额（route 拦截不落数据）----
  test('提交请求体金额等于实付字段值且无冗余金额字段', async ({ page }) => {
    const errors = collectPageErrors(page);
    const { dlg } = await openSubmitTradeDialog(page, E2E_PORT);
    await pickFirstProduct(page, dlg);
    await pickFirstPlatform(page, dlg);

    await actualInput(dlg).fill('1000');
    await feeInput(dlg).fill('5');
    await expect(netInput(dlg)).toHaveValue('995.00');

    let postBody: string | null = null;
    await page.route(/\/api\/trades(\?|$)/, async (route) => {
      const req = route.request();
      if (req.method() === 'POST') {
        postBody = req.postData();
        await route.abort();
        return;
      }
      await route.continue();
    });
    await dlg.getByRole('button', { name: '提交交易' }).click();
    await expect.poll(() => postBody, { timeout: 10_000 }).not.toBeNull();

    const body = JSON.parse(postBody!) as Record<string, unknown>;
    expect(body.trade_type).toBe('buy');
    expect(body.amount).toBe(1000);
    expect(body.fee).toBe(5);
    // 净投入仅前端展示维度，不进请求体；含费值以 amount 单字段传达
    expect('net_amount' in body).toBe(false);
    expect('actual_amount' in body).toBe(false);

    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  // ---- 用例 7：落库口径 + 编辑预填——列表金额为净额，编辑双维度差恰为手续费 ----
  test('创建买入后列表显示净额，编辑弹窗预填双维度', async ({ page }) => {
    const errors = collectPageErrors(page);
    const { dlg, portfolioCode } = await openSubmitTradeDialog(page, E2E_PORT);
    await pickLedgerProduct(page, dlg);
    const product = LEDGER_PRODUCT;
    const platformCode = await pickFirstPlatform(page, dlg);
    const headers = await authHeaders(page);
    // 锚定「today 起最近一个交易日」（#468）：周末/非交易日改选该日而非 skip
    const tradeDate = await nearestTradingDay(page, headers);
    if (tradeDate !== toISODate(new Date())) {
      // 选日走 helpers.pickCalendarDay（#640 S-2 收敛：此处原为第 5 份 ISO 口径拷贝）
      await pickCalendarDay(page, dlg.locator('button#trade_date'), tradeDate);
    }
    await purgePendingSameBuys(page, headers, portfolioCode, product.code, product.market, platformCode, tradeDate);
    await injectCashViaSubscription(page, headers, portfolioCode, platformCode, tradeDate);

    await actualInput(dlg).fill('1234.56');
    await feeInput(dlg).fill('5');
    await expect(netInput(dlg)).toHaveValue('1229.56');
    await dlg.getByRole('button', { name: '提交交易' }).click();
    // 创建成功 Dialog 关闭（重复交易等异常路径会保留 Dialog）
    await expect(dlg).toBeHidden({ timeout: 15_000 });

    // 列表「金额」列为净额（#173 口径）：1234.56 − 5 = 1229.56
    // #907 移动卡化：桌面 tr 与移动 trade-card 双模定位（金额在卡内 kv 网格，编辑/删除在卡操作行）
    const row = page.locator('table tbody tr, [data-testid="trade-card"]').filter({ hasText: '¥1,229.56' }).first();
    await row.waitFor({ timeout: 15_000 });

    // 编辑预填双维度：实付 = actual_amount、净投入 = amount，差恰为手续费
    await row.locator('button[title="编辑"]').click();
    const editDlg = dialogByTitle(page, '编辑交易');
    await editDlg.waitFor();
    await expect(editDlg.getByLabel('实际支付金额（含费，元）')).toHaveValue('1234.56');
    await expect(editDlg.getByLabel('净投入金额（扣费后，元）')).toHaveValue('1229.56');
    await page.keyboard.press('Escape');
    await expect(editDlg).toBeHidden();

    // 清理：删除该交易（防双 project 重复运行撞 DUPLICATE_TRADE）
    await row.locator('button[title="删除"]').click();
    const deleteDlg = page.getByRole('alertdialog').filter({ hasText: '删除交易' });
    await deleteDlg.waitFor();
    // #874 常驻护栏：solid 危险载体分工（正则收紧到 -solid）
    const deleteConfirmBtn = deleteDlg.getByRole('button', { name: '确认' });
    await expect(deleteConfirmBtn).toHaveClass(/(?:^|\s)bg-destructive-solid(?:\s|$)/);
    await expect(deleteConfirmBtn).toHaveClass(/text-white/);
    await deleteDlg.getByRole('button', { name: '确认' }).click();
    await expect(row).toBeHidden({ timeout: 15_000 });

    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  // ---- 用例 8：卖出方向金额为纯派生量——只读展示毛额/到手，无价格不展示 ----
  test('卖出表单只读展示毛额与实际到账，未填价格不展示', async ({ page }) => {
    const errors = collectPageErrors(page);
    const { dlg } = await openSubmitTradeDialog(page, E2E_PORT);

    await dlg.getByRole('button', { name: '卖出' }).click();
    await dlg.getByLabel('份额').fill('100');
    await dlg.getByLabel('价格').fill('10');
    await feeInput(dlg).fill('5');

    await expect(dlg.getByText('毛额（份额×价格）')).toBeVisible();
    await expect(dlg.getByText('¥1,000.00')).toBeVisible();
    await expect(dlg.getByText('实际到账（毛额−手续费）')).toBeVisible();
    await expect(dlg.getByText('¥995.00')).toBeVisible();

    // 清空价格（场外未传价）→ 派生展示区消失
    await dlg.getByLabel('价格').fill('');
    await expect(dlg.getByText('毛额（份额×价格）')).toHaveCount(0);

    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });
});
