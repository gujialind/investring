/**
 * #996 现金转移防重确认：共享 Dialog 的真实 UI + 确定性 API 响应。
 *
 * 与 #994 申赎防重 E2E 同策略：不向共享 E2E 组合写入真实转移，避免 chromium/mobile
 * 并行与重试互相污染；后端自然键、双腿状态和真实落库由 integration 测试覆盖。
 */
import { expect, test } from '@playwright/test';
import type { Page, Route } from '@playwright/test';

import {
  dialogByTitle,
  gotoPortfolioSubpage,
  pickPlatformOption,
  platformPopover,
  type PortfolioCode,
} from './helpers';

const PORTFOLIO = 'E2E_ACTIVE';
const FROM_PLATFORM = 'HBZQ';
const TO_PLATFORM = 'TTJJ';
const TRANSFER_PATH = '**/api/portfolios/E2E_ACTIVE/cash-transfer';

function duplicateBody() {
  return {
    detail: {
      error: 'DUPLICATE_CASH_TRANSFER',
      message: '已存在相同参数的现金转移，请先核对',
      details: {
        existing_id: 456,
        existing_transfer_group: 'abc123def456',
        existing_status: 'confirmed',
        existing_sell_status: 'confirmed',
        existing_buy_status: 'pending',
        from_platform: FROM_PLATFORM,
        to_platform: TO_PLATFORM,
        transfer_date: '2026-12-14',
        amount: 5000,
        cross_day: false,
      },
    },
  };
}

async function openTransferDialog(page: Page) {
  await gotoPortfolioSubpage(page, PORTFOLIO as PortfolioCode, 'cash-flows');
  await page.getByTestId('btn-transfer').click();
  const dialog = dialogByTitle(page, '平台间现金转移');
  await expect(dialog).toBeVisible();
  return dialog;
}

async function selectPlatform(dialog: ReturnType<typeof dialogByTitle>, label: string, code: string) {
  const field = dialog.locator('.space-y-2').filter({ hasText: label }).first();
  const trigger = field.getByTestId('platform-trigger');
  await trigger.click();
  const popover = platformPopover(dialog.page());
  await pickPlatformOption(popover, code);
}

test.describe('现金转移重复确认（#996）', () => {
  test('返回核对不重发；仍要提交带 allow_duplicate 并关闭两层弹窗', async ({ page }) => {
    const posts: Array<Record<string, unknown>> = [];
    await page.route(TRANSFER_PATH, async (route: Route) => {
      if (route.request().method() !== 'POST') return route.continue();
      const body = route.request().postDataJSON() as Record<string, unknown>;
      posts.push(body);
      if (body.allow_duplicate !== true) {
        return route.fulfill({ status: 422, json: duplicateBody() });
      }
      return route.fulfill({
        status: 200,
        json: {
          transfer_group: 'newgroup78901',
          sell_trade_id: 789,
          buy_trade_id: 790,
          from_platform: FROM_PLATFORM,
          to_platform: TO_PLATFORM,
          amount: 5000,
          transfer_date: body.transfer_date,
          status: 'confirmed',
        },
      });
    });

    const dialog = await openTransferDialog(page);
    await selectPlatform(dialog, '转出平台', FROM_PLATFORM);
    await selectPlatform(dialog, '转入平台', TO_PLATFORM);
    await dialog.getByLabel('转移金额（元）').fill('5000');
    await dialog.getByLabel('跨天到账（T+1 确认，适用于银行转账等场景）').check();

    await dialog.getByRole('button', { name: '确认转移' }).click();
    const duplicate = page.getByTestId('duplicate-cash-transfer-dialog');
    await expect(duplicate).toBeVisible();
    await expect(duplicate.getByTestId('duplicate-transfer-group')).toHaveText('abc123def456');
    await expect(duplicate.getByTestId('duplicate-current-arrival')).toHaveText('跨天到账');
    await expect(duplicate.getByTestId('duplicate-existing-arrival')).toHaveText('当天到账');
    await expect(duplicate.getByTestId('duplicate-transfer-status')).toContainText('转出 已确认');
    await expect(duplicate.getByTestId('duplicate-transfer-status')).toContainText('转入 待确认');
    await test.info().attach('duplicate-cash-transfer-desktop-mobile', {
      body: await page.screenshot({ fullPage: true }),
      contentType: 'image/png',
    });
    // 重复错误由确认层承接，不能再弹全局 error toast。
    await expect(page.getByTestId('toast-card')).toHaveCount(0);
    expect(posts).toHaveLength(1);
    expect(posts[0]).toMatchObject({
      from_platform: FROM_PLATFORM,
      to_platform: TO_PLATFORM,
      amount: 5000,
      cross_day: true,
    });

    await duplicate.getByTestId('duplicate-back-to-check').click();
    await expect(duplicate).toBeHidden();
    await expect(dialog).toBeVisible();
    await expect(dialog.getByLabel('转移金额（元）')).toHaveValue('5000');
    await expect(dialog.getByLabel('跨天到账（T+1 确认，适用于银行转账等场景）')).toBeChecked();
    expect(posts, '返回核对不得再次 POST').toHaveLength(1);

    // 再次提交仍命中同一条模拟重复；Esc 只关确认层并保留主表单。
    await dialog.getByRole('button', { name: '确认转移' }).click();
    await expect(duplicate).toBeVisible();
    expect(posts).toHaveLength(2);
    await page.keyboard.press('Escape');
    await expect(duplicate).toBeHidden();
    await expect(dialog).toBeVisible();
    await expect(dialog.getByLabel('转移金额（元）')).toHaveValue('5000');
    expect(posts).toHaveLength(2);

    // 第三次提交后走“仍要提交”，原 payload 加 allow_duplicate。
    await dialog.getByRole('button', { name: '确认转移' }).click();
    await expect(duplicate).toBeVisible();
    expect(posts).toHaveLength(3);
    await duplicate.getByTestId('duplicate-confirm-submit').click();

    await expect(dialog).toBeHidden({ timeout: 15_000 });
    await expect(duplicate).toBeHidden();
    expect(posts).toHaveLength(4);
    expect(posts[3]).toMatchObject({
      ...posts[2],
      allow_duplicate: true,
    });
    // 原样保留首次 payload，不重新解析金额或丢掉 cross_day。
    expect(posts[3].amount).toBe(posts[2].amount);
    expect(posts[3].cross_day).toBe(true);
  });
});
