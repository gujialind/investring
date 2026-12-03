/**
 * 前端 E2E：申赎重复提交确认框（#994 A11 / 评审 S3 证据缺口）
 *
 * 守护组件接线（纯函数单测覆盖不到的部分）：
 *   - 命中 `DUPLICATE_SUBSCRIPTION` 时不叠加 error toast，只弹「检测到重复申赎」确认框；
 *   - 确认框展示已有记录 id/状态与本次输入；
 *   - 「返回核对」不发第二次请求、创建框保留原输入；
 *   - 「仍要提交」只追加 `allow_duplicate: true` 重发（其余字段逐字不变），成功后关闭确认框与创建框。
 *
 * 数据说明：后端真实防重已由 `backend/tests/integration/test_subscriptions_dedupe.py`
 * 覆盖，本用例只验前端接线，故用 `page.route` 拦截 `POST /api/subscriptions`：
 * 第一次回 422 重复、第二次回 200，避免在共享种子组合上留下真实 pending 记录。
 * 进入 active 组合 `E2E_ACTIVE` 的申赎页（draft 组合首次申购会激活跳转，不适合本用例）。
 */

import { test, expect, type Locator, type Page } from '@playwright/test';
import {
  E2E_ACTIVE,
  collectPageErrors,
  dialogByTitle,
  gotoPortfolioSubpage,
  openPopover,
  pickPlatformOption,
  platformPopover,
  platformTrigger,
  settlePopovers,
} from './helpers';

const EXISTING_ID = 987654;

/** 打开「提交申请」弹窗并填好能通过前端校验的最小申购表单，返回弹窗 Locator。 */
async function fillSubscribeForm(page: Page): Promise<Locator> {
  await gotoPortfolioSubpage(page, E2E_ACTIVE, 'subscriptions');
  await page.getByRole('button', { name: '提交申请' }).first().click();
  const dlg = dialogByTitle(page, '提交申请');
  await dlg.waitFor();

  const investorSelect = dlg.locator('select#investor_code');
  const investorCount = await investorSelect.locator('option').count();
  test.skip(investorCount < 2, '环境中没有投资人数据');
  await investorSelect.selectOption({ index: 1 });

  const popover = platformPopover(page);
  await openPopover(page, platformTrigger(dlg, '请选择平台'), popover);
  const optionCount = await popover.getByTestId('platform-option').count();
  test.skip(optionCount === 0, '环境中没有平台数据');
  const platformCode = (await popover.getByTestId('platform-option').first().getAttribute('data-code')) ?? '';
  test.skip(!platformCode, '平台选项缺少 data-code');
  await pickPlatformOption(popover, platformCode);
  await settlePopovers(page);

  await dlg.getByLabel('金额（元）').fill('8888.88');
  return dlg;
}

test.describe('申赎重复提交确认框（#994）', () => {
  test('命中重复只弹确认框，仍要提交追加 allow_duplicate', async ({ page }) => {
    const errors = collectPageErrors(page);
    const dlg = await fillSubscribeForm(page);

    const bodies: Record<string, unknown>[] = [];
    await page.route('**/api/subscriptions', async (route) => {
      const request = route.request();
      if (request.method() !== 'POST') {
        await route.continue();
        return;
      }
      const payload = request.postDataJSON() as Record<string, unknown>;
      bodies.push(payload);
      // 未带 allow_duplicate 一律视为重复；只有显式放行才当作成功。
      if (payload.allow_duplicate !== true) {
        await route.fulfill({
          status: 422,
          contentType: 'application/json',
          body: JSON.stringify({
            detail: {
              error: 'DUPLICATE_SUBSCRIPTION',
              message: '已存在相同参数的申购记录',
              details: {
                existing_id: EXISTING_ID,
                existing_status: 'pending',
                sub_type: 'subscribe',
                amount: 8888.88,
              },
            },
          }),
        });
        return;
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          id: 123456,
          portfolio_code: E2E_ACTIVE,
          investor_code: bodies[0].investor_code,
          platform_code: bodies[0].platform_code,
          sub_type: 'subscribe',
          amount: 8888.88,
          apply_date: bodies[0].apply_date,
          status: 'pending',
        }),
      });
    });

    // 第一次提交 → 只弹确认框，不叠加 error toast
    await dlg.getByRole('button', { name: '提交申请' }).click();
    const dupDialog = page.getByRole('alertdialog').filter({ hasText: '检测到重复申赎' });
    await expect(dupDialog).toBeVisible();
    await expect(dupDialog).toContainText(`#${EXISTING_ID}`);
    await expect(dupDialog).toContainText('待确认');
    await expect(dupDialog).toContainText('8,888.88');
    await expect(page.getByTestId('toast-card').filter({ hasText: '申请提交失败' })).toHaveCount(0);

    // 返回核对：关闭确认框、不发第二次请求、创建框保留输入
    await dupDialog.getByRole('button', { name: '返回核对' }).click();
    await expect(dupDialog).toBeHidden();
    await expect(dlg.getByLabel('金额（元）')).toHaveValue('8888.88');
    expect(bodies, '返回核对不应发出第二次创建请求').toHaveLength(1);

    // 再次提交 → 仍要提交：只追加 allow_duplicate，成功后关闭两个弹窗
    await dlg.getByRole('button', { name: '提交申请' }).click();
    await expect(dupDialog).toBeVisible();
    await dupDialog.getByRole('button', { name: '仍要提交' }).click();
    await expect(dupDialog).toBeHidden();
    await expect(dlg).toBeHidden();

    expect(bodies, '重新提交 + 放行重试应共发出 3 次创建请求').toHaveLength(3);
    expect(bodies[1], '重新提交不应自行追加 allow_duplicate').toEqual(bodies[0]);
    const { allow_duplicate, ...retryRest } = bodies[2];
    expect(allow_duplicate).toBe(true);
    expect(retryRest, '重试只应追加 allow_duplicate，其余字段逐字不变').toEqual(bodies[0]);

    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });
});
