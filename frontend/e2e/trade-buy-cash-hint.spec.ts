/**
 * 前端 E2E 测试：买入弹窗平台可用现金提示（issue #1012）
 *
 * 覆盖 SPEC v2 定稿 T1–T4（双端共享 TradesContent，同一 spec 由 chromium/mobile 自动双跑）：
 * - T1：选定有效扣款平台（显式扣款平台，留空回退交易平台）即发起带 platform_code 的
 *   请求并显示该平台当前可用现金（0 态显示 ¥0.00）；清回「同交易平台」回退到交易平台。
 * - T2：经 API 申购 + 确认注资后显示非零金额（固定 ¥20,000.00）。
 * - T3：请求失败整行替换为 destructive 错误块（不显示 0/旧金额），重试再失败仍只显示
 *   错误块；unroute 后重试成功恢复金额行。
 * - T4：有效平台变化触发新查询；修改金额/净投入/手续费、切换产品不改变 query key、
 *   不触发请求，请求 query 不带产品参数。
 *
 * 数据说明：
 * - T1/T3/T4 用种子 draft 组合 E2E_PORT（零现金），平台固定选 TTJJ/ZB（避开
 *   trade-buy-amount-linkage 用例 7 向「平台列表首项」注资的平台；SQLite 首项为 MYCF、
 *   MySQL 按主键字母序首项为 HBZQ，TTJJ/ZB 恒非首项）。
 * - T2 自建隔离组合（isolatedPortfolioCode 区分 project/worker/retry），避免 chromium 与
 *   mobile 双 project 并发向同一 E2E_PORT 平台重复注资导致金额不唯一；经
 *   helpers.injectCashViaSubscription（自 trade-buy-amount-linkage 上提复用）注入 20000。
 * - 失败/重试沿用 investor-query-error.spec.ts 的 page.route 500 → unroute → 重试模式；
 *   QueryClient 默认 retry:1，失败态在首次尝试 + 1 次重试后落定。
 */
import { test, expect, type Locator, type Page } from '@playwright/test';
import {
  E2E_PORT,
  collectPageErrors,
  createPortfolioViaApi,
  dialogByTitle,
  injectCashViaSubscription,
  isolatedPortfolioCode,
  nearestTradingDay,
  openAppAndAuth,
  openPopover,
  openSubmitTradeDialog,
  pickPlatformOption,
  platformPopover,
  productOption,
  productPopover,
  settlePopovers,
} from './helpers';

/** T1/T3/T4 的零现金测试平台（恒非种子平台列表首项，避免与其它 spec 注资串扰） */
const TRADE_PLATFORM = 'TTJJ';
const CASH_PLATFORM = 'ZB';
/** T4 验证有效平台变化用的第二交易平台（不断言其余额，仅断请求参数） */
const OTHER_TRADE_PLATFORM = 'MYCF';
/** T2 隔离组合注资平台 */
const FUND_PLATFORM = 'HBZQ';

const FAIL_JSON = { detail: { error: 'INTERNAL', message: '可用现金服务暂不可用' } };

function cashUrlIncludes(code: string): string {
  return `/api/positions/portfolio/${code}/available-cash`;
}

function waitCashRequest(page: Page, portfolioCode: string, platformCode?: string) {
  return page.waitForRequest((req) => {
    if (req.method() !== 'GET') return false;
    const url = new URL(req.url());
    if (!url.pathname.includes(cashUrlIncludes(portfolioCode))) return false;
    return platformCode ? url.searchParams.get('platform_code') === platformCode : true;
  });
}

async function selectPlatform(
  page: Page,
  dlg: Locator,
  fieldId: 'platform_code' | 'cash_platform_code',
  code: string,
): Promise<void> {
  await openPopover(page, dlg.locator(`button#${fieldId}`), platformPopover(page));
  await pickPlatformOption(platformPopover(page), code);
}

async function selectSameAsTrade(page: Page, dlg: Locator): Promise<void> {
  await openPopover(page, dlg.locator('button#cash_platform_code'), platformPopover(page));
  await platformPopover(page).getByTestId('platform-special-option').click();
  await settlePopovers(page);
}

async function pickProduct(
  page: Page,
  dlg: Locator,
  product: { code: string; market: string },
): Promise<void> {
  await openPopover(page, dlg.locator('button#product_code'), productPopover(page));
  const popover = productPopover(page);
  await popover.getByPlaceholder('搜索产品代码/名称').fill(product.code);
  const row = productOption(popover, product.code, product.market);
  await row.waitFor({ timeout: 10_000 });
  await row.click({ timeout: 10_000 });
  await settlePopovers(page);
}

const actualInput = (dlg: Locator) => dlg.getByLabel('实际支付金额（含费，元）');
const netInput = (dlg: Locator) => dlg.getByLabel('净投入金额（扣费后，元）');
const feeInput = (dlg: Locator) => dlg.getByLabel('手续费（元）');

test.describe('买入弹窗平台可用现金提示（#1012）', () => {
  test('T1 选定有效扣款平台即查询，0 态显示 ¥0.00，清空回退交易平台', async ({ page }) => {
    const errors = collectPageErrors(page);
    const { dlg } = await openSubmitTradeDialog(page, E2E_PORT);
    const hint = dlg.getByTestId('buy-available-cash-hint');
    const cashRequests: string[] = [];
    page.on('request', (req) => {
      if (req.method() === 'GET' && req.url().includes(cashUrlIncludes(E2E_PORT))) {
        cashRequests.push(req.url());
      }
    });

    // 未选有效平台：不查询、不渲染提示行（产品不是启用条件）
    await expect(hint).toHaveCount(0);
    expect(cashRequests).toHaveLength(0);

    // A1/A2：仅选交易平台（扣款平台留空）→ 回退交易平台查询并显示 ¥0.00
    const req1 = waitCashRequest(page, E2E_PORT, TRADE_PLATFORM);
    await selectPlatform(page, dlg, 'platform_code', TRADE_PLATFORM);
    const first = await req1;
    expect(new URL(first.url()).searchParams.get('platform_code')).toBe(TRADE_PLATFORM);
    await expect(hint).toBeVisible();
    await expect(hint).toContainText('该平台当前可用现金：¥0.00');
    expect(cashRequests).toHaveLength(1);

    // 显式扣款平台变化 → 新查询带扣款平台 code
    const req2 = waitCashRequest(page, E2E_PORT, CASH_PLATFORM);
    await selectPlatform(page, dlg, 'cash_platform_code', CASH_PLATFORM);
    const second = await req2;
    expect(new URL(second.url()).searchParams.get('platform_code')).toBe(CASH_PLATFORM);
    await expect(hint).toContainText('¥0.00');
    expect(cashRequests).toHaveLength(2);

    // 扣款平台显式时改交易平台：有效平台未变，不发请求、仍显示扣款平台金额
    await selectPlatform(page, dlg, 'platform_code', OTHER_TRADE_PLATFORM);
    await expect(dlg.locator('button#platform_code')).toContainText(OTHER_TRADE_PLATFORM);
    await expect(hint).toContainText('¥0.00');
    expect(cashRequests).toHaveLength(2);

    // 清回「同交易平台」→ 回退到当前交易平台（新 key 首次查询）请求参数为交易平台 code
    const req3 = waitCashRequest(page, E2E_PORT, OTHER_TRADE_PLATFORM);
    await selectSameAsTrade(page, dlg);
    const third = await req3;
    expect(new URL(third.url()).searchParams.get('platform_code')).toBe(OTHER_TRADE_PLATFORM);
    await expect(dlg.locator('button#cash_platform_code')).toContainText('同交易平台');
    await expect(hint).toContainText('该平台当前可用现金：¥');
    expect(cashRequests).toHaveLength(3);

    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  test('T2 平台注资后提示行显示非零可用现金', async ({ page }, testInfo) => {
    const errors = collectPageErrors(page);
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('E2E1012', testInfo);
    await createPortfolioViaApi(page, headers, code);
    const tradeDate = await nearestTradingDay(page, headers);
    await injectCashViaSubscription(page, headers, code, FUND_PLATFORM, tradeDate);

    await page.goto(`/portfolio/${code}/trades`);
    const trigger = page.getByRole('button', { name: '提交交易' }).first();
    await trigger.waitFor({ state: 'visible', timeout: 15_000 });
    await trigger.click();
    const dlg = dialogByTitle(page, '提交交易');
    await dlg.waitFor({ timeout: 10_000 });

    const req = waitCashRequest(page, code, FUND_PLATFORM);
    await selectPlatform(page, dlg, 'platform_code', FUND_PLATFORM);
    await req;
    const hint = dlg.getByTestId('buy-available-cash-hint');
    await expect(hint).toBeVisible();
    await expect(hint).toContainText('该平台当前可用现金：¥20,000.00');

    // R2：切到未注资平台时，新 key 加载中不得残留旧平台金额（加 keepPreviousData 应使本段变红）。
    // 用 route 暂停新平台请求，确定性停在加载态，避免真实响应过快掩盖旧值残留。
    const switchRe = new RegExp(`/api/positions/portfolio/${code}/available-cash`);
    let releaseSwitch: (() => void) | undefined;
    let markHeld: (() => void) | undefined;
    const switchHeld = new Promise<void>((resolve) => {
      markHeld = resolve;
    });
    await page.route(switchRe, async (route) => {
      const platform = new URL(route.request().url()).searchParams.get('platform_code');
      if (platform === OTHER_TRADE_PLATFORM) {
        markHeld?.();
        await new Promise<void>((resolve) => {
          releaseSwitch = resolve;
        });
      }
      await route.continue();
    });
    await selectPlatform(page, dlg, 'platform_code', OTHER_TRADE_PLATFORM);
    await switchHeld;
    await expect(hint).toContainText('可用现金查询中');
    await expect(hint).not.toContainText('20,000.00');
    releaseSwitch?.();
    await expect(hint).toContainText('该平台当前可用现金：¥0.00');
    await page.unroute(switchRe);

    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  test('T3 查询失败整行替换为错误块，重试再失败仍无金额，恢复后显示金额', async ({ page }) => {
    const errors = collectPageErrors(page);
    const { dlg } = await openSubmitTradeDialog(page, E2E_PORT);
    const cashRe = new RegExp(`/api/positions/portfolio/${E2E_PORT}/available-cash`);
    let failResponses = 0;
    page.on('response', (resp) => {
      if (cashRe.test(resp.url()) && resp.status() === 500) failResponses += 1;
    });
    await page.route(cashRe, (route) => route.fulfill({ status: 500, json: FAIL_JSON }));

    const hint = dlg.getByTestId('buy-available-cash-hint');
    const errorBlock = dlg.getByTestId('buy-available-cash-error');

    await selectPlatform(page, dlg, 'platform_code', TRADE_PLATFORM);
    await expect(errorBlock).toBeVisible({ timeout: 15_000 });
    await expect(errorBlock).toContainText('可用量查询失败：可用现金服务暂不可用');
    await expect(errorBlock.getByRole('button', { name: '重试' })).toBeVisible();
    // Q1-A：失败替换整行，不保留旧金额、不显示 0。
    // 注：同 key 后台重取失败且本地已有缓存金额的分支需等过 staleTime 10s 才能触发；
    // 按评审建议不增加 +11s/project 的等待用例，「判序勿调整」护栏注释落在 TradesContent。
    await expect(hint).not.toContainText('¥');
    await expect(hint).toContainText('可用量查询失败');
    expect(failResponses).toBeGreaterThanOrEqual(1);

    // 保持 500 再点重试：仍只显示错误块、不出现金额
    const before = failResponses;
    await errorBlock.getByRole('button', { name: '重试' }).click();
    await expect.poll(() => failResponses, { timeout: 15_000 }).toBeGreaterThan(before);
    await expect(errorBlock).toBeVisible({ timeout: 15_000 });
    await expect(errorBlock).toContainText('可用量查询失败：可用现金服务暂不可用');
    await expect(hint).not.toContainText('¥');

    // 放行后重试成功：错误块撤下，恢复真实金额（E2E_PORT TTJJ 为 ¥0.00）
    await page.unroute(cashRe);
    const retried = waitCashRequest(page, E2E_PORT, TRADE_PLATFORM);
    await errorBlock.getByRole('button', { name: '重试' }).click();
    await retried;
    await expect(errorBlock).toHaveCount(0);
    await expect(hint).toContainText('该平台当前可用现金：¥0.00');

    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  test('T4 有效平台变化才发请求，金额/手续费/产品变化不触发请求', async ({ page }) => {
    const errors = collectPageErrors(page);
    const { dlg } = await openSubmitTradeDialog(page, E2E_PORT);
    const hint = dlg.getByTestId('buy-available-cash-hint');
    const cashRequests: string[] = [];
    page.on('request', (req) => {
      if (req.method() === 'GET' && req.url().includes(cashUrlIncludes(E2E_PORT))) {
        cashRequests.push(req.url());
      }
    });

    // 交易平台（扣款留空回退）→ +1
    const req1 = waitCashRequest(page, E2E_PORT, TRADE_PLATFORM);
    await selectPlatform(page, dlg, 'platform_code', TRADE_PLATFORM);
    await req1;
    await expect(hint).toContainText('¥0.00');
    expect(cashRequests).toHaveLength(1);

    // 切换交易平台（有效平台变化）→ +1
    const req2 = waitCashRequest(page, E2E_PORT, OTHER_TRADE_PLATFORM);
    await selectPlatform(page, dlg, 'platform_code', OTHER_TRADE_PLATFORM);
    await req2;
    await expect(dlg.locator('button#platform_code')).toContainText(OTHER_TRADE_PLATFORM);
    expect(cashRequests).toHaveLength(2);

    // 切换扣款平台（有效平台变化）→ +1
    const req3 = waitCashRequest(page, E2E_PORT, CASH_PLATFORM);
    await selectPlatform(page, dlg, 'cash_platform_code', CASH_PLATFORM);
    await req3;
    await expect(hint).toContainText('¥0.00');
    expect(cashRequests).toHaveLength(3);

    // 修改金额/净投入/手续费：输入联动值更新后仍无新请求
    await actualInput(dlg).fill('1000');
    await expect(netInput(dlg)).toHaveValue('1000.00');
    await feeInput(dlg).fill('5');
    await expect(netInput(dlg)).toHaveValue('995.00');
    await netInput(dlg).fill('900');
    await expect(actualInput(dlg)).toHaveValue('905.00');
    expect(cashRequests).toHaveLength(3);

    // 切换产品：不改变 query key、不触发请求，请求 query 不含产品参数
    await pickProduct(page, dlg, { code: '000300.OF', market: 'CN_OTC' });
    await expect(dlg.locator('button#product_code')).toContainText('000300');
    expect(cashRequests).toHaveLength(3);
    await pickProduct(page, dlg, { code: '510300.SH', market: 'CN_EXCHANGE' });
    await expect(dlg.locator('button#product_code')).toContainText('510300');
    expect(cashRequests).toHaveLength(3);

    for (const url of cashRequests) {
      const params = new URL(url).searchParams;
      expect(params.has('product')).toBe(false);
      expect(params.has('product_code')).toBe(false);
    }
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });
});
