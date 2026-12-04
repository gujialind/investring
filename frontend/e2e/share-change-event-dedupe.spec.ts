/**
 * 前端 E2E：份额事件重复录入确认框（#995 A10）
 *
 * 守护组件接线（纯函数单测覆盖不到的部分）：
 *   - 命中 `DUPLICATE_SHARE_EVENT` 时不叠加 error toast，只弹「检测到重复份额事件」确认框；
 *   - 确认框展示已有记录 id/状态与本次输入；
 *   - 「返回核对」不发第二次请求、创建框保留原输入；
 *   - 「仍要提交」只追加 `allow_duplicate: true` 重发（其余字段逐字不变），成功后关闭两个弹窗。
 *
 * 数据说明：后端真实防重已由 `backend/tests/integration/test_share_events_dedupe.py`
 * 覆盖，本用例只验前端接线，故用 `page.route` 拦截 `POST /api/share-change-events`：
 * 第一次回 422 重复、第二次回 200，避免在共享种子组合上留下真实事件。
 * 用基金级「份额拆分」绕开默认现金分红的同日到账日校验；产品经
 * `?action=create&product=...&market=...` 预填进入 active 组合 `E2E_ACTIVE`。
 */

import { test, expect, type Locator, type Page } from '@playwright/test';
import {
  E2E_ACTIVE,
  collectPageErrors,
  dialogByTitle,
  openPopover,
  portfolioPath,
  settlePopovers,
} from './helpers';

const PRODUCT = { code: '000300.OF', market: 'CN_OTC' };
const EXISTING_ID = 987654;

/** 打开预填产品的新建事件弹窗，切到基金级份额拆分并填好最小表单。 */
async function openCreateDialog(page: Page): Promise<Locator> {
  await page.goto(
    `${portfolioPath(E2E_ACTIVE, 'share-change-events')}` +
      `?action=create&product=${PRODUCT.code}&market=${PRODUCT.market}`
  );
  const dlg = dialogByTitle(page, '新建份额变动事件');
  await dlg.waitFor();
  // 基金级事件不需要平台；默认现金分红会因同日登记/除息要求到账日而拦截提交
  await openPopover(page, dlg.locator('#event_type'), page.getByRole('listbox'));
  await page.getByRole('option', { name: '份额拆分', exact: true }).click();
  await settlePopovers(page);
  await dlg.locator('#ratio').fill('2');
  await dlg.getByLabel('备注').fill('E2E 重复份额事件');
  return dlg;
}

test.describe('份额事件重复录入确认框（#995）', () => {
  test('命中重复只弹确认框，仍要提交追加 allow_duplicate', async ({ page }) => {
    const errors = collectPageErrors(page);
    const dlg = await openCreateDialog(page);

    const bodies: Record<string, unknown>[] = [];
    await page.route('**/api/share-change-events', async (route) => {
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
              error: 'DUPLICATE_SHARE_EVENT',
              message: '已存在相同参数的份额变动事件',
              details: {
                existing_id: EXISTING_ID,
                existing_status: 'pending',
                existing_event_type: 'share_split',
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
          product_code: PRODUCT.code,
          market: PRODUCT.market,
          event_type: 'share_split',
          status: 'pending',
        }),
      });
    });

    // 第一次提交 → 只弹确认框，不叠加 error toast
    await dlg.getByRole('button', { name: '创建', exact: true }).click();
    const dupDialog = page.getByTestId('share-event-duplicate-dialog');
    await expect(dupDialog).toBeVisible();
    await expect(dupDialog).toContainText(`#${EXISTING_ID}`);
    await expect(dupDialog).toContainText('份额拆分');
    await expect(dupDialog).toContainText('待确认');
    await expect(dupDialog).toContainText('本次：000300.OF');
    await expect(page.getByTestId('toast-card').filter({ hasText: '创建失败' })).toHaveCount(0);

    // 返回核对：关闭确认框、不发第二次请求、创建框保留输入
    await dupDialog.getByRole('button', { name: '返回核对' }).click();
    await expect(dupDialog).toBeHidden();
    await expect(dlg.locator('#ratio')).toHaveValue('2');
    expect(bodies, '返回核对不应发出第二次创建请求').toHaveLength(1);

    // 再次提交 → 仍要提交：只追加 allow_duplicate，成功后关闭两个弹窗
    await dlg.getByRole('button', { name: '创建', exact: true }).click();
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
