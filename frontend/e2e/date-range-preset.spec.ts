/**
 * 前端 E2E 测试：DateRangePicker 预设下拉与自定义日历（#1179，SPEC v1.0 T1–T9）
 *
 * 交互契约（visual-spec §10，#1179 Q1–Q4 全 A）：
 * - 打开一律先紧凑预设菜单（7 项顺序固定 + 自定义），不挂载日历；点「自定义」才同浮层切日历。
 * - 桌面点预设即时提交并关浮层（分页回 1）；移动点预设仅写外层 Sheet 草稿（0 列表请求），
 *   「应用筛选」才提交。自定义双端显式「确定/取消」，未确认关闭不污染已应用值与移动草稿。
 * - 触发器「维度 | 值」双段（空态仅维度名），现金流水默认开放上界显示「不限」且不误标闭合预设。
 *
 * 定位约定：菜单项/确定/取消一律收窄到当前 Popover 容器，避免与外层 Sheet footer 的「取消」
 * 或页面其它按钮同名串扰；日期串用 helpers.toISODate（本地口径，不用 toISOString）。
 */
import { expect, test, type Locator, type Page } from '@playwright/test';
import {
  E2E_ACTIVE,
  gotoPortfolioSubpage,
  openFilterPanelIfMobile,
  openPopover,
  settlePopovers,
  toISODate,
  type PortfolioSub,
} from './helpers';

const PRESETS = ['近7天', '本月', '近1月', '今年', '去年', '近1年', '近3年'] as const;

const PAGES: Array<{ sub: PortfolioSub; dimension: string }> = [
  { sub: 'trades', dimension: '交易日期' },
  { sub: 'subscriptions', dimension: '申购日期' },
  { sub: 'share-change-events', dimension: '除息日' },
  { sub: 'snapshots', dimension: '快照日期' },
  { sub: 'cash-flows', dimension: '现金日期' },
];

/** 当前打开的日期浮层容器（Radix Popper wrapper 内即 PopoverContent） */
function popper(page: Page): Locator {
  return page.locator('[data-radix-popper-content-wrapper]').last();
}

/** 按维度名定位日期触发器（有值时 accessible name 为「维度 值」，故用非 exact 子串匹配） */
function dateTrigger(scope: Page | Locator, dimension: string): Locator {
  return scope.getByRole('button', { name: new RegExp(dimension) }).first();
}

/** 打开预设菜单并等「自定义」可见（经 openPopover 处理 #524 吞点击窗口） */
async function openPresets(page: Page, trigger: Locator): Promise<void> {
  await openPopover(page, trigger, page.getByRole('button', { name: '自定义', exact: true }));
}

/** 从已打开的预设菜单进入自定义日历并等日历就绪 */
async function enterCustom(page: Page): Promise<void> {
  await popper(page).getByRole('button', { name: '自定义', exact: true }).click();
  await popper(page).locator('button.rdp-day_button').first().waitFor();
}

async function openFilterSheet(page: Page): Promise<Locator> {
  await page.getByRole('button', { name: /^筛选/ }).click();
  const sheet = page.getByRole('dialog', { name: '筛选' });
  await expect(sheet).toBeVisible();
  return sheet;
}

// ===========================================================================
// T1：五页双端打开先预设菜单（无日历），自定义才展开；自定义模式核对月数
// ===========================================================================
test.describe('T1 预设菜单优先（五页双端）', () => {
  for (const { sub, dimension } of PAGES) {
    test(`${sub}（${dimension}）：先预设菜单，自定义才展开日历`, async ({ page }, testInfo) => {
      await gotoPortfolioSubpage(page, E2E_ACTIVE, sub);
      await openFilterPanelIfMobile(page, testInfo);
      const trigger = dateTrigger(page, dimension);
      await openPresets(page, trigger);

      for (const name of PRESETS) {
        await expect(popper(page).getByRole('button', { name, exact: true })).toBeVisible();
      }
      await expect(popper(page).getByRole('button', { name: '自定义', exact: true })).toBeVisible();
      await expect(page.locator('button.rdp-day_button')).toHaveCount(0);
      // 几何可达：自定义入口底缘在视口内（吸底常驻，不靠容器内滚动才能点到）
      const viewportH = await page.evaluate(() => window.innerHeight);
      const customBox = await popper(page).getByRole('button', { name: '自定义', exact: true }).boundingBox();
      expect(customBox, '自定义入口无 boundingBox').not.toBeNull();
      expect(customBox!.y + customBox!.height).toBeLessThanOrEqual(viewportH + 1);

      await enterCustom(page);
      // 桌面 2 个月、移动 1 个月（用日历标题数核对月数，不依赖像素量测）
      const monthHeadings = await popper(page).getByRole('combobox', { name: 'Choose the Month' }).count();
      expect(monthHeadings).toBe(testInfo.project.name === 'mobile' ? 1 : 2);
      // 顶栏吸顶：「返回快捷选项」与「确定/取消」均在视口内
      for (const btn of [
        popper(page).getByRole('button', { name: /返回快捷选项/ }),
        popper(page).getByRole('button', { name: '确定', exact: true }),
      ]) {
        const box = await btn.boundingBox();
        expect(box, '按钮无 boundingBox').not.toBeNull();
        expect(box!.y).toBeGreaterThanOrEqual(0);
        expect(box!.y + box!.height).toBeLessThanOrEqual(viewportH + 1);
      }

      // Esc 只关日期浮层；移动时外层 Sheet 保持打开
      await page.keyboard.press('Escape');
      await settlePopovers(page);
      if (testInfo.project.name === 'mobile') {
        await expect(page.getByRole('dialog', { name: '筛选' })).toBeVisible();
      }
    });
  }
});

// ===========================================================================
// T2：桌面预设点击即时查询、回第一页、触发器显示预设名与维度
// ===========================================================================
test('T2 桌面：点预设即时提交查询并回第 1 页', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === 'mobile', '桌面即时提交，移动草稿提交由 T3 用例覆盖');
  const path = '/api/trades';
  const initial = page.waitForResponse(
    (r) => new URL(r.url()).pathname === path && r.status() === 200,
  );
  await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
  await initial;

  const trigger = dateTrigger(page, '交易日期');
  await openPresets(page, trigger);
  const now = new Date();
  const expectedFrom = toISODate(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 6));
  const expectedTo = toISODate(now);
  const query = page.waitForResponse((r) => {
    const url = new URL(r.url());
    return (
      url.pathname === path &&
      url.searchParams.get('page') === '1' &&
      url.searchParams.get('trade_date_start') === expectedFrom &&
      url.searchParams.get('trade_date_end') === expectedTo &&
      r.status() === 200
    );
  });
  await popper(page).getByRole('button', { name: '近7天', exact: true }).click();
  await query;
  await settlePopovers(page);
  await expect(trigger).toContainText('交易日期');
  await expect(trigger).toContainText('近7天');
});

// ===========================================================================
// T3：移动预设只写 Sheet 草稿（0 请求），应用筛选才提交一次请求
// ===========================================================================
test('T3 移动：点预设只改草稿，应用筛选才查询', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== 'mobile', '移动草稿语义，桌面即时提交由 T2 覆盖');
  const path = '/api/trades';
  const initial = page.waitForResponse(
    (r) => new URL(r.url()).pathname === path && r.status() === 200,
  );
  await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
  await initial;
  await page.clock.install();
  const requests: string[] = [];
  page.on('request', (r) => {
    const url = new URL(r.url());
    if (url.pathname === path && r.method() === 'GET') requests.push(r.url());
  });

  const sheet = await openFilterSheet(page);
  const trigger = dateTrigger(sheet, '交易日期');
  await openPresets(page, trigger);
  await popper(page).getByRole('button', { name: '近7天', exact: true }).click();
  await settlePopovers(page);

  await expect(sheet).toBeVisible();
  await expect(trigger).toContainText('近7天');
  await page.clock.fastForward(400);
  expect(requests).toHaveLength(0);

  const applied = page.waitForResponse((r) => {
    const url = new URL(r.url());
    return (
      url.pathname === path &&
      url.searchParams.has('trade_date_start') &&
      url.searchParams.get('page') === '1' &&
      r.status() === 200
    );
  });
  await sheet.getByRole('button', { name: '应用筛选', exact: true }).click();
  await applied;
  await expect(sheet).toBeHidden();
  expect(requests.length).toBeGreaterThan(0);
  expect(requests.length).toBeLessThanOrEqual(2);
});

// ===========================================================================
// T4：自定义单日确定、区间确定、取消/返回不污染已应用值
// ===========================================================================
test('T4 桌面：自定义单日/区间确定提交，取消与返回不污染', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === 'mobile', '自定义确定/取消双端同构，移动端草稿取消由移动草稿 spec 覆盖');
  await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
  const trigger = dateTrigger(page, '交易日期');
  const now = new Date();
  const d10 = toISODate(new Date(now.getFullYear(), now.getMonth(), 10));
  const d15 = toISODate(new Date(now.getFullYear(), now.getMonth(), 15));

  // 单日：先清空使草稿为空，首击得 {D, D}
  await page.getByRole('button', { name: '清除日期区间' }).first().click();
  await openPresets(page, trigger);
  await enterCustom(page);
  await popper(page).locator(`button.rdp-day_button[data-day="${d15}"]`).first().click();
  await popper(page).getByRole('button', { name: '确定', exact: true }).click();
  await settlePopovers(page);
  await expect(trigger).toContainText(`${d15} ~ ${d15}`);

  // 手改后「取消」不提交，原值不变
  await openPresets(page, trigger);
  await enterCustom(page);
  await popper(page).locator(`button.rdp-day_button[data-day="${d10}"]`).first().click();
  await popper(page).getByRole('button', { name: '取消', exact: true }).click();
  await settlePopovers(page);
  await expect(trigger).toContainText(`${d15} ~ ${d15}`);

  // 返回快捷选项不提交，且重开仍回预设菜单（不残留 custom 视图）
  await openPresets(page, trigger);
  await enterCustom(page);
  await popper(page).getByRole('button', { name: /返回快捷选项/ }).click();
  await expect(popper(page).getByRole('button', { name: '近7天', exact: true })).toBeVisible();
  await expect(page.locator('button.rdp-day_button')).toHaveCount(0);
  await page.keyboard.press('Escape');
  await settlePopovers(page);
  await expect(trigger).toContainText(`${d15} ~ ${d15}`);

  // 区间确定：清空后先点 10 号再点 15 号
  await page.getByRole('button', { name: '清除日期区间' }).first().click();
  await openPresets(page, trigger);
  await enterCustom(page);
  await popper(page).locator(`button.rdp-day_button[data-day="${d10}"]`).first().click();
  await popper(page).locator(`button.rdp-day_button[data-day="${d15}"]`).first().click();
  await popper(page).getByRole('button', { name: '确定', exact: true }).click();
  await settlePopovers(page);
  await expect(trigger).toContainText(`${d10} ~ ${d15}`);
});

// ===========================================================================
// T6：选中标识与已提交值一致（含手选恰等于预设、清空后全部无标识）
// ===========================================================================
test('T6 桌面：预设勾选联动、手选命中预设、清空全部无标识', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === 'mobile', '菜单内选中标识逻辑双端同构');
  await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
  const trigger = dateTrigger(page, '交易日期');

  // 默认「近1年」命中预设
  await openPresets(page, trigger);
  await expect(popper(page).getByRole('button', { name: '近1年', exact: true })).toHaveAttribute('aria-current', 'true');

  // 切到近7天后重开核对
  await popper(page).getByRole('button', { name: '近7天', exact: true }).click();
  await settlePopovers(page);
  await openPresets(page, trigger);
  await expect(popper(page).getByRole('button', { name: '近7天', exact: true })).toHaveAttribute('aria-current', 'true');
  await expect(popper(page).getByRole('button', { name: '近1年', exact: true })).not.toHaveAttribute('aria-current', 'true');

  // 手选恰等于近7天 → 重开自动匹配近7天（先清空使内部草稿为空，保证首击 from、再击 to 得精确区间）
  const now = new Date();
  const from = toISODate(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 6));
  const to = toISODate(now);
  await page.keyboard.press('Escape');
  await settlePopovers(page);
  await page.getByRole('button', { name: '清除日期区间' }).first().click();
  await openPresets(page, trigger);
  await enterCustom(page);
  await popper(page).locator(`button.rdp-day_button[data-day="${from}"]`).first().click();
  await popper(page).locator(`button.rdp-day_button[data-day="${to}"]`).first().click();
  await popper(page).getByRole('button', { name: '确定', exact: true }).click();
  await settlePopovers(page);
  await openPresets(page, trigger);
  await expect(popper(page).getByRole('button', { name: '近7天', exact: true })).toHaveAttribute('aria-current', 'true');

  // 非预设闭合区间（当月 8 号 ~ 11 号，4 天跨度不属于任何预设）→ 仅自定义带标识
  await page.keyboard.press('Escape');
  await settlePopovers(page);
  await page.getByRole('button', { name: '清除日期区间' }).first().click();
  await openPresets(page, trigger);
  await enterCustom(page);
  const a = toISODate(new Date(now.getFullYear(), now.getMonth(), 8));
  const b = toISODate(new Date(now.getFullYear(), now.getMonth(), 11));
  await popper(page).locator(`button.rdp-day_button[data-day="${a}"]`).first().click();
  await popper(page).locator(`button.rdp-day_button[data-day="${b}"]`).first().click();
  await popper(page).getByRole('button', { name: '确定', exact: true }).click();
  await settlePopovers(page);
  await openPresets(page, trigger);
  for (const name of PRESETS) {
    await expect(popper(page).getByRole('button', { name, exact: true })).not.toHaveAttribute('aria-current', 'true');
  }
  await expect(popper(page).getByRole('button', { name: '自定义', exact: true })).toHaveAttribute('aria-current', 'true');

  // 打开状态下点 X 清空 → 浮层关闭、重开全部无勾选
  await page.keyboard.press('Escape');
  await settlePopovers(page);
  await page.getByRole('button', { name: '清除日期区间' }).first().click();
  await settlePopovers(page);
  await openPresets(page, trigger);
  for (const name of PRESETS) {
    await expect(popper(page).getByRole('button', { name, exact: true })).not.toHaveAttribute('aria-current', 'true');
  }
  await expect(popper(page).getByRole('button', { name: '自定义', exact: true })).not.toHaveAttribute('aria-current', 'true');
});

// ===========================================================================
// T7：现金流水默认开放上界不误标为闭合预设，摘要不误报「共 1 天」
// ===========================================================================
test('T7 桌面：现金流水开放上界触发器、菜单勾选与摘要准确', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === 'mobile', '开放上界展示逻辑双端同构');
  const path = `/api/portfolios/${E2E_ACTIVE}/cash-flows`;
  const initial = page.waitForResponse((r) => {
    const url = new URL(r.url());
    return url.pathname === path && url.searchParams.has('from_date') && r.status() === 200;
  });
  await gotoPortfolioSubpage(page, E2E_ACTIVE, 'cash-flows');
  const resp = await initial;
  const reqUrl = new URL(resp.url());
  expect(reqUrl.searchParams.has('to_date')).toBe(false);

  const trigger = dateTrigger(page, '现金日期');
  await expect(trigger).toContainText('现金日期');
  await expect(trigger).toContainText('~ 不限');

  await openPresets(page, trigger);
  await expect(popper(page).getByTestId('date-range-summary')).toContainText('起（截止不限）');
  for (const name of PRESETS) {
    await expect(popper(page).getByRole('button', { name, exact: true })).not.toHaveAttribute('aria-current', 'true');
  }
  await expect(popper(page).getByRole('button', { name: '自定义', exact: true })).not.toHaveAttribute('aria-current', 'true');

  await enterCustom(page);
  await expect(popper(page).locator('span').filter({ hasText: '起（截止不限）' }).first()).toBeVisible();
  await expect(popper(page)).not.toContainText('共 1 天');
});

// ===========================================================================
// T9：同页双日期（交易/确认）有值仍可区分；移动菜单顶部完整摘要无 hover 可读
// ===========================================================================
test('T9 双端：同页双日期维度可区分，完整日期无需 hover 可读', async ({ page }, testInfo) => {
  await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
  const scope: Page | Locator = testInfo.project.name === 'mobile' ? await openFilterSheet(page) : page;
  const trade = dateTrigger(scope, '交易日期');
  const confirm = dateTrigger(scope, '确认日期');

  await openPresets(page, confirm);
  await popper(page).getByRole('button', { name: '近7天', exact: true }).click();
  await settlePopovers(page);
  await openPresets(page, trade);
  await popper(page).getByRole('button', { name: '本月', exact: true }).click();
  await settlePopovers(page);

  await expect(trade).toContainText('交易日期');
  await expect(trade).toContainText('本月');
  await expect(confirm).toContainText('确认日期');
  await expect(confirm).toContainText('近7天');

  // 打开确认日期菜单 → 顶部只读摘要为完整年月日，且不需 hover（移动尤其关键）
  await openPresets(page, confirm);
  await expect(popper(page).getByTestId('date-range-summary')).toHaveText(/\d{4}-\d{2}-\d{2} ~ \d{4}-\d{2}-\d{2}/);

  if (testInfo.project.name === 'mobile') {
    // 外层取消：内层草稿不提交，重开恢复已应用值
    const sheet = page.getByRole('dialog', { name: '筛选' });
    await expect(sheet).toBeVisible();
    await page.keyboard.press('Escape');
    await settlePopovers(page);
    await expect(sheet).toBeVisible();
    await sheet.getByRole('button', { name: '取消', exact: true }).click();
    await expect(sheet).toBeHidden();
    await openFilterSheet(page);
    await expect(dateTrigger(page, '交易日期')).toContainText('近1年');
  }
});
