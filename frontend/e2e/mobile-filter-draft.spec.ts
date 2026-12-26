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

const STATUS_CASES = [
  { sub: 'trades', path: '/api/trades', param: 'status', value: 'confirmed', option: '已确认' },
  { sub: 'subscriptions', path: '/api/subscriptions', param: 'status', value: 'confirmed', option: '已确认' },
  { sub: 'share-change-events', path: '/api/share-change-events', param: 'status', value: 'confirmed', option: '已确认' },
  { sub: 'cash-flows', path: `/api/portfolios/${E2E_ACTIVE}/cash-flows`, param: 'status', value: 'in_transit', option: '在途' },
] as const;

function isListRequest(request: import('@playwright/test').Request, path: string): boolean {
  return new URL(request.url()).pathname === path && request.method() === 'GET';
}

async function openSheet(page: Page): Promise<{ trigger: Locator; sheet: Locator }> {
  const trigger = page.getByRole('button', { name: /^筛选/, includeHidden: true });
  await trigger.click();
  const sheet = page.getByRole('dialog', { name: '筛选' });
  await expect(sheet).toBeVisible();
  await expect(trigger).toHaveAttribute('aria-expanded', 'true');
  const controls = await trigger.getAttribute('aria-controls');
  expect(controls).toBeTruthy();
  await expect(page.locator(`[id="${controls}"]`)).toBeVisible();
  return { trigger, sheet };
}

async function chooseStatus(page: Page, sheet: Locator, option: string): Promise<void> {
  const trigger = sheet.getByRole('combobox').first();
  const target = page.getByRole('option', { name: option, exact: true });
  await openPopover(page, trigger, target);
  await target.click();
  await settlePopovers(page);
  await expect(trigger).toContainText(option);
}

async function chooseQuickRange(page: Page, trigger: Locator, label: string): Promise<void> {
  const quick = page.getByRole('button', { name: label, exact: true });
  await openPopover(page, trigger, quick);
  // #1179：预设点击即写外层 Sheet 草稿并关闭日期浮层，不再点「确定」
  await quick.click();
  await expect(trigger).toContainText(label);
  await settlePopovers(page);
}

test.describe('移动筛选草稿（#944 D2/A9）', () => {
  for (const item of STATUS_CASES) {
    test(`${item.sub}：修改不请求，应用才提交，取消与重置不污染已应用条件`, async ({ page }, testInfo) => {
      test.skip(testInfo.project.name !== 'mobile', '移动端草稿交互，桌面即时应用由单独用例覆盖');
      const initial = page.waitForResponse((response) =>
        new URL(response.url()).pathname === item.path && response.status() === 200,
      );
      await gotoPortfolioSubpage(page, E2E_ACTIVE, item.sub as PortfolioSub);
      await initial;
      await page.clock.install();
      const requests: string[] = [];
      page.on('request', (request) => {
        if (isListRequest(request, item.path)) requests.push(request.url());
      });

      let { trigger, sheet } = await openSheet(page);
      await chooseStatus(page, sheet, item.option);
      await page.clock.fastForward(400);
      expect(requests).toHaveLength(0);

      await sheet.getByRole('button', { name: '取消', exact: true }).click();
      await expect(sheet).toBeHidden();
      await expect(trigger).not.toHaveAttribute('aria-controls');
      await expect(trigger).toBeFocused();
      await page.clock.fastForward(400);
      expect(requests).toHaveLength(0);

      ({ trigger, sheet } = await openSheet(page));
      await expect(sheet.getByRole('combobox').filter({ hasText: '全部状态' })).toBeVisible();
      await chooseStatus(page, sheet, item.option);
      const applied = page.waitForResponse((response) => {
        const url = new URL(response.url());
        return url.pathname === item.path && url.searchParams.get(item.param) === item.value && response.status() === 200;
      });
      await sheet.getByRole('button', { name: '应用筛选', exact: true }).click();
      await applied;
      await expect(sheet).toBeHidden();
      await expect(trigger).toHaveText(/筛选1/);

      if (item.sub === 'trades') {
        ({ trigger, sheet } = await openSheet(page));
        await chooseQuickRange(page, sheet.getByRole('button', { name: /交易日期/ }).first(), '近3年');
        const ranged = page.waitForResponse((response) => {
          const url = new URL(response.url());
          return url.pathname === item.path && url.searchParams.get('status') === 'confirmed' &&
            url.searchParams.has('trade_date_start') && response.status() === 200;
        });
        await sheet.getByRole('button', { name: '应用筛选', exact: true }).click();
        await ranged;
        await expect(sheet).toBeHidden();
        await expect(trigger).toHaveText(/筛选2/);
        await page.getByTestId('trade-card').first().getByRole('button', { name: '详情' }).click();
        await expect(page).toHaveURL(/[?&]trade=/);
        await page.goBack();
        await expect(page).not.toHaveURL(/[?&]trade=/);
        await expect(trigger).toHaveText(/筛选2/);
      }

      ({ trigger, sheet } = await openSheet(page));
      await expect(sheet.getByRole('combobox').filter({ hasText: item.option })).toBeVisible();
      await sheet.getByRole('button', { name: '重置', exact: true }).click();
      await expect(sheet.getByRole('combobox').filter({ hasText: '全部状态' })).toBeVisible();
      await page.clock.fastForward(400);
      expect(requests).toHaveLength(item.sub === 'trades' ? 2 : 1);
      await sheet.getByRole('button', { name: '应用筛选', exact: true }).click();
      await expect(sheet).toBeHidden();
      await expect(trigger).toHaveText('筛选');
      const reopened = await openSheet(page);
      await expect(reopened.sheet.getByRole('combobox').filter({ hasText: '全部状态' })).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(reopened.sheet).toBeHidden();
    });
  }

  test('snapshots：日期草稿取消后恢复，应用才生成新区间请求', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '移动端草稿交互，桌面即时应用由单独用例覆盖');
    const path = `/api/snapshots/portfolios/${E2E_ACTIVE}/list`;
    const initial = page.waitForResponse((response) => new URL(response.url()).pathname === path && response.status() === 200);
    await gotoPortfolioSubpage(page, E2E_ACTIVE, 'snapshots');
    await initial;
    await page.clock.install();
    const requests: string[] = [];
    page.on('request', (request) => {
      if (isListRequest(request, path)) requests.push(request.url());
    });
    let { sheet } = await openSheet(page);
    const snapshotDate = () => sheet.getByRole('button', { name: /快照日期/ }).first();
    const originalLabel = await snapshotDate().textContent();
    await chooseQuickRange(page, snapshotDate(), '近7天');
    await page.clock.fastForward(400);
    expect(requests).toHaveLength(0);
    await sheet.getByRole('button', { name: '取消', exact: true }).click();
    await expect(sheet).toBeHidden();

    ({ sheet } = await openSheet(page));
    await expect(snapshotDate()).toHaveText(originalLabel ?? '');
    await chooseQuickRange(page, snapshotDate(), '近7天');
    const applied = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return url.pathname === path && url.searchParams.has('start_date') && url.searchParams.has('end_date') && response.status() === 200;
    });
    await sheet.getByRole('button', { name: '应用筛选', exact: true }).click();
    await applied;
    await expect(sheet).toBeHidden();
    expect(requests).toHaveLength(1);
  });

  test('关闭、遮罩与 Esc 均放弃草稿，重开恢复已应用状态', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '移动端草稿交互，桌面即时应用由单独用例覆盖');
    test.setTimeout(120_000);
    const path = '/api/trades';
    const initial = page.waitForResponse((response) => new URL(response.url()).pathname === path && response.status() === 200);
    await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
    await initial;
    await page.clock.install();
    const requests: string[] = [];
    page.on('request', (request) => {
      if (isListRequest(request, path)) requests.push(request.url());
    });

    for (const method of ['取消', '关闭', 'Esc', '遮罩'] as const) {
      const { sheet } = await openSheet(page);
      await chooseStatus(page, sheet, '待确认');
      if (method === '取消') await sheet.getByRole('button', { name: '取消', exact: true }).click();
      else if (method === '关闭') await sheet.getByRole('button', { name: '关闭', exact: true }).click();
      else if (method === 'Esc') await page.keyboard.press('Escape');
      else await page.mouse.click(5, 5);
      await expect(sheet).toBeHidden();
      await page.clock.fastForward(400);
      expect(requests, `${method} 不得提交草稿`).toHaveLength(0);
      const reopened = await openSheet(page);
      await expect(reopened.sheet.getByRole('combobox').filter({ hasText: '全部状态' })).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(reopened.sheet).toBeHidden();
    }
  });

  test('倒置日期选择被归一为有效区间，应用前不发送列表请求', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '移动端草稿交互，桌面即时应用由单独用例覆盖');
    const path = '/api/trades';
    const initial = page.waitForResponse((response) => new URL(response.url()).pathname === path && response.status() === 200);
    await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
    await initial;
    await page.clock.install();
    const requests: string[] = [];
    page.on('request', (request) => {
      if (isListRequest(request, path)) requests.push(request.url());
    });
    const { sheet } = await openSheet(page);
    await sheet.getByRole('button', { name: '清除日期区间', exact: true }).click();
    const dateTrigger = sheet.getByRole('button', { name: '交易日期', exact: true });
    // #1179：打开先预设菜单，点「自定义」才展开日历（倒置日期归一语义不变）
    const customBtn = page.getByRole('button', { name: '自定义', exact: true });
    await openPopover(page, dateTrigger, customBtn);
    await customBtn.click();
    await page.locator('button.rdp-day_button').first().waitFor();
    const now = new Date();
    const later = toISODate(new Date(now.getFullYear(), now.getMonth(), 20));
    const earlier = toISODate(new Date(now.getFullYear(), now.getMonth(), 10));
    await page.locator(`button.rdp-day_button[data-day="${later}"]`).click();
    await page.locator(`button.rdp-day_button[data-day="${earlier}"]`).click();
    await page.getByRole('button', { name: '确定', exact: true }).click();
    await settlePopovers(page);
    await expect(sheet.locator('button').filter({ hasText: `${earlier} ~ ${later}` })).toBeVisible();
    await expect(sheet.getByRole('alert')).toHaveCount(0);
    await expect(sheet.getByRole('button', { name: '应用筛选', exact: true })).toBeEnabled();
    await page.clock.fastForward(400);
    expect(requests).toHaveLength(0);
    const applied = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return url.pathname === path && url.searchParams.get('trade_date_start') === earlier &&
        url.searchParams.get('trade_date_end') === later && response.status() === 200;
    });
    await sheet.getByRole('button', { name: '应用筛选', exact: true }).click();
    await applied;
    await expect(sheet).toBeHidden();
  });

  test('跨午夜后重置仍按当前日期计算默认区间', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '移动端草稿重置，桌面即时筛选由单独用例覆盖');
    test.setTimeout(120_000);
    const path = '/api/trades';
    const initial = page.waitForResponse((response) => new URL(response.url()).pathname === path && response.status() === 200);
    await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
    await initial;
    await page.clock.install();
    const nextDay = new Date();
    nextDay.setDate(nextDay.getDate() + 1);
    nextDay.setHours(12, 0, 0, 0);
    await page.clock.setFixedTime(nextDay);
    const expectedFrom = new Date(nextDay);
    expectedFrom.setFullYear(nextDay.getFullYear() - 1);

    const { trigger, sheet } = await openSheet(page);
    await sheet.getByRole('button', { name: '重置', exact: true }).click();
    await sheet.getByRole('button', { name: '应用筛选', exact: true }).click();
    await expect(sheet).toBeHidden();
    await expect(trigger).toHaveText('筛选');

    const reopened = await openSheet(page);
    const dateTrigger = reopened.sheet.getByRole('button', { name: /交易日期/ }).first();
    // #1179：默认近1年触发器显示预设名，完整日期经 title 与菜单顶部摘要核对
    await expect(dateTrigger).toHaveAttribute(
      'title',
      `交易日期：${toISODate(expectedFrom)} ~ ${toISODate(nextDay)}`,
    );
    const summary = page.getByTestId('date-range-summary');
    await openPopover(page, dateTrigger, summary);
    await expect(summary).toHaveText(`${toISODate(expectedFrom)} ~ ${toISODate(nextDay)}`);
    // Esc 1 关日期浮层（不误关外层 Sheet），Esc 2 才关 Sheet
    await page.keyboard.press('Escape');
    await settlePopovers(page);
    await expect(reopened.sheet).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(reopened.sheet).toBeHidden();
  });
});

type LockGeometry = {
  marginRight: string;
  paddingLeft: string;
  paddingRight: string;
  bodyWidth: number;
  mainWidth: number | null;
  headerWidth: number | null;
  locked: boolean;
  coarse: boolean;
  innerWidth: number;
  clientWidth: number;
  scrollOverflow: number;
};

/** 读取滚动锁相关的 body/正文几何；#991 二次打开断言共用。 */
async function readLockGeometry(page: Page): Promise<LockGeometry> {
  return page.evaluate(() => {
    const bodyStyle = getComputedStyle(document.body);
    const main = document.querySelector('main');
    const header = document.querySelector('[data-testid="page-header"]');
    return {
      marginRight: bodyStyle.marginRight,
      paddingLeft: bodyStyle.paddingLeft,
      paddingRight: bodyStyle.paddingRight,
      bodyWidth: document.body.getBoundingClientRect().width,
      mainWidth: main ? main.getBoundingClientRect().width : null,
      headerWidth: header ? header.getBoundingClientRect().width : null,
      locked: document.body.hasAttribute('data-scroll-locked'),
      coarse: window.matchMedia('(pointer: coarse)').matches,
      innerWidth: window.innerWidth,
      clientWidth: document.documentElement.clientWidth,
      scrollOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    };
  });
}

async function chooseTradeType(page: Page, sheet: Locator, option: string): Promise<void> {
  // 类型下拉是筛选栏最后一个 combobox；选完后占位文案变化，不能按「全部类型」筛选定位。
  const trigger = sheet.getByRole('combobox').last();
  const target = page.getByRole('option', { name: option, exact: true });
  await openPopover(page, trigger, target);
  await target.click();
  await settlePopovers(page);
  await expect(trigger).toContainText(option);
}

/** #991 复现入口：调仓页筛选「买入」并应用，返回关闭 Sheet 后的几何基线。 */
async function applyBuyFilter(page: Page): Promise<LockGeometry> {
  const { sheet } = await openSheet(page);
  await chooseTradeType(page, sheet, '买入');
  const applied = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return url.pathname === '/api/trades' && url.searchParams.get('trade_type') === 'buy' && response.status() === 200;
  });
  await sheet.getByRole('button', { name: '应用筛选', exact: true }).click();
  await applied;
  await expect(sheet).toBeHidden();
  await expect(page.locator('body')).not.toHaveAttribute('data-scroll-locked');
  return readLockGeometry(page);
}

function expectBodyUnshrunk(before: LockGeometry, during: LockGeometry): void {
  expect(during.marginRight).toBe('0px');
  expect(during.paddingLeft).toBe('0px');
  expect(during.paddingRight).toBe('0px');
  expect(Math.abs(during.bodyWidth - before.bodyWidth)).toBeLessThanOrEqual(1);
  expect(before.mainWidth).not.toBeNull();
  expect(during.mainWidth).not.toBeNull();
  expect(Math.abs(during.mainWidth! - before.mainWidth!)).toBeLessThanOrEqual(1);
  // 标题栏同宽即不会出现逐字竖排的窄条。
  expect(before.headerWidth).not.toBeNull();
  expect(during.headerWidth).not.toBeNull();
  expect(Math.abs(during.headerWidth! - before.headerWidth!)).toBeLessThanOrEqual(1);
  expect(during.scrollOverflow).toBeLessThanOrEqual(1);
}

test.describe('筛选 Sheet 二次打开不塌陷（#991）', () => {
  test.use({ viewport: { width: 360, height: 800 } });

  test('360px：应用筛选后二次打开，coarse 下横向补偿为 0，正文保持整页宽', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '滚动锁兜底只在触屏 pointer: coarse 生效');
    const initial = page.waitForResponse((response) =>
      new URL(response.url()).pathname === '/api/trades' && response.status() === 200,
    );
    await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
    await initial;

    const before = await applyBuyFilter(page);
    expect(before.coarse).toBe(true);
    expect(before.locked).toBe(false);

    const { sheet } = await openSheet(page);
    await expect(page.locator('body')).toHaveAttribute('data-scroll-locked');
    const during = await readLockGeometry(page);
    expect(during.locked).toBe(true);
    expectBodyUnshrunk(before, during);
    await expect(sheet).toBeVisible();

    await page.keyboard.press('Escape');
    await expect(sheet).toBeHidden();
    await expect(page.locator('body')).not.toHaveAttribute('data-scroll-locked');
  });

  test('模拟 Android innerWidth 膨胀：coarse 归零兜底，不再写入数百 px body margin', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '模拟 Android Blink 膨胀，仅在触屏项目验证');
    const initial = page.waitForResponse((response) =>
      new URL(response.url()).pathname === '/api/trades' && response.status() === 200,
    );
    await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
    await initial;

    const before = await applyBuyFilter(page);
    // 模拟 Blink 在非 fixed 内容溢出时 innerWidth 随布局宽度膨胀；clientWidth 不变。
    await page.evaluate(() => {
      Object.defineProperty(window, 'innerWidth', { configurable: true, get: () => 664 });
    });
    const inflated = await readLockGeometry(page);
    expect(inflated.innerWidth).toBe(664);
    expect(inflated.clientWidth).toBe(before.clientWidth);

    const { sheet } = await openSheet(page);
    await expect(page.locator('body')).toHaveAttribute('data-scroll-locked');
    const during = await readLockGeometry(page);
    // 修复前 react-remove-scroll-bar 会写入 margin-right: 304px !important。
    expectBodyUnshrunk(before, during);
    await expect(sheet).toBeVisible();

    // 嵌套锁：库对第二次加锁只计数，样式仍是同一条注入规则；膨胀条件下再开 Select 仍须归零。
    const trigger = sheet.getByRole('combobox').last();
    const target = page.getByRole('option', { name: '买入', exact: true });
    await openPopover(page, trigger, target);
    expectBodyUnshrunk(before, await readLockGeometry(page));
    await target.click();
    await settlePopovers(page);
    expectBodyUnshrunk(before, await readLockGeometry(page));
    await expect(sheet).toBeVisible();

    await page.keyboard.press('Escape');
    await expect(sheet).toBeHidden();
  });
});

test.describe('筛选 Sheet 二次打开不塌陷（#991，320px 压力档）', () => {
  test.use({ viewport: { width: 320, height: 800 } });

  test('320px：应用筛选后二次打开，正文与标题宽度不变', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '滚动锁兜底只在触屏 pointer: coarse 生效');
    const initial = page.waitForResponse((response) =>
      new URL(response.url()).pathname === '/api/trades' && response.status() === 200,
    );
    await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
    await initial;

    const before = await applyBuyFilter(page);
    expect(before.coarse).toBe(true);

    const { sheet } = await openSheet(page);
    await expect(page.locator('body')).toHaveAttribute('data-scroll-locked');
    const during = await readLockGeometry(page);
    expectBodyUnshrunk(before, during);
    await expect(sheet).toBeVisible();

    await page.keyboard.press('Escape');
    await expect(sheet).toBeHidden();
  });
});

test('桌面状态筛选仍即时应用，不出现草稿 sheet', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name === 'mobile', '桌面即时筛选，移动草稿由移动用例覆盖');
  const path = '/api/trades';
  const initial = page.waitForResponse((response) => new URL(response.url()).pathname === path && response.status() === 200);
  await gotoPortfolioSubpage(page, E2E_ACTIVE, 'trades');
  await initial;
  await openFilterPanelIfMobile(page, testInfo);
  const query = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return url.pathname === path && url.searchParams.get('status') === 'confirmed' && response.status() === 200;
  });
  const trigger = page.getByRole('combobox').filter({ hasText: '全部状态' });
  const option = page.getByRole('option', { name: '已确认', exact: true });
  await openPopover(page, trigger, option);
  await option.click();
  await query;
  await expect(page.getByRole('dialog', { name: '筛选' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: '应用筛选', exact: true })).toHaveCount(0);
});
