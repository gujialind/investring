/**
 * 前端 E2E 测试：回归守卫用例
 *
 * 本文件针对排查报告中已修复的 P0 问题设立回归防线，
 * 每个用例注明其防止复发的具体问题。
 */
import { test, expect, type Page } from '@playwright/test';
import {
  E2E_ACTIVE,
  E2E_PORT,
  activatePortfolioViaApi,
  closePortfolioViaApi,
  collectPageErrors,
  createPortfolioViaApi,
  gotoPortfolioDetail,
  gotoPortfolioSubpage,
  expectMobilePageInsets,
  isolatedPortfolioCode,
  nearestTradingDay,
  openAppAndAuth,
  openFilterPanelIfMobile,
  openPortfolioMoreMenu,
  openPopover,
  openSettingsSection,
  portfolioPath,
  settlePopovers,
  captureNavCardThemes,
  expectNavCurveGeometry,
  expectNavCurveKeyboardNavigation,
  expectNavCurvePointerInteraction,
  expectNavRangeLayout,
  mockPortfolioNavCurve,
  navCurveInCard,
  setNavTextScale,
  NAV_CURVE_STANDARD,
  type PortfolioCode,
} from './helpers';
// 运行时导入导航单源：断言清单与返回出口由同一份数据派生，不在 spec 里抄第三份（#650）
import { NAV_ITEMS, mobileExitPaths } from '../src/components/shared/navItems';

test.describe('页面渲染回归（防 P0 复发）', () => {
  // #715：任务页（双端）下线，功能迁到设置页「日志管理」Tab 与产品页「批量净值同步」。
  // 防回归：导航项与旧路由都不该复活（旧 P0-2「tasks.map 白屏」随页面删除已无载体）。
  test('任务页已下线：主导航无「任务」项、/settings/tasks 不再渲染任务管理页（#715）', async ({
    page,
  }) => {
    await page.goto('/dashboard');
    // 桌面 TopNav 与窄屏/移动 BottomNav 都不得复活旧任务入口。
    await expect(page.getByTestId('top-nav').locator('a[href="/settings/tasks"]')).toHaveCount(0);
    await expect(page.getByTestId('bottom-nav').locator('a[href="/settings/tasks"]')).toHaveCount(0);
    // 旧路由已删：standalone 落 not-found，绝不再出现「任务管理」标题
    await page.goto('/settings/tasks');
    await expect(page.getByRole('heading', { name: '任务管理' })).toHaveCount(0);
  });

  // 防 P0-7：主导航曾有指向不存在页面的「日志」死链
  test('主导航不应包含指向未实现页面的死链', async ({ page }) => {
    await page.goto('/dashboard');
    await expect(page.getByTestId('top-nav').locator('a[href="/settings/logs"]')).toHaveCount(0);
    await expect(page.getByTestId('bottom-nav').locator('a[href="/settings/logs"]')).toHaveCount(0);
  });

  // 防 P0-5 的既有意图（前后端契约一致）保留，判据按 #820 反转、再按扩围口径放宽：
  // 后端 DELETE /api/portfolios/{code} 放行「空壳两态」，于是
  // **draft/closed 详情必须有删除入口，active 必须没有**（入口不按「是否真空壳」预判，
  // 有账 closed 的拦截在后端 409，见 portfolio-delete.spec.ts）。
  // 形态一律自建，不复用 E2E_PORT——#636 已证明它会被 trade-buy-amount-linkage 激活，
  // 拿它断 draft 会随用例执行顺序漂移。
  test('组合详情页删除入口按形态出现：draft/closed 有、active 无（#820 扩围）', async ({ page }, testInfo) => {
    // authHeaders 经 localStorage 取 token，须先落到同源页（about:blank 会 SecurityError）
    const headers = await openAppAndAuth(page);

    const draftCode = isolatedPortfolioCode('E820R', testInfo, 'D');
    await createPortfolioViaApi(page, headers, draftCode);
    await page.goto(`/portfolio/${draftCode}`);
    await openPortfolioMoreMenu(page, testInfo);
    await expect(page.getByTestId(`portfolio-delete-${draftCode}`)).toHaveCount(1);

    // closed 夹具必须「先激活再关闭」：#820 收紧后 draft 直接 close 会 422。
    // 激活必落 subscription 行，故这是「closed 且有账」形态——入口仍出现（不本地预判），
    // closed 空壳（API 不可构造）的成功删除由后端集成测试承担。
    const closedCode = isolatedPortfolioCode('E820R', testInfo, 'C');
    await createPortfolioViaApi(page, headers, closedCode);
    await activatePortfolioViaApi(page, headers, closedCode);
    await closePortfolioViaApi(page, headers, closedCode);
    await page.goto(`/portfolio/${closedCode}`);
    await openPortfolioMoreMenu(page, testInfo);
    await expect(page.getByTestId(`portfolio-delete-${closedCode}`)).toHaveCount(1);

    // active 用种子契约组合（形态由 backend/tests/integration/test_seed_contract.py 锁定）
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    await openPortfolioMoreMenu(page, testInfo);
    await expect(page.getByTestId(`portfolio-delete-${E2E_ACTIVE}`)).toHaveCount(0);
  });
});

test.describe('移动端渲染回归（防 P0 复发）', () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  // 防 P0-1：/m/login 曾被 m/layout 鉴权守卫拦截，渲染为空白导致移动端完全无法登录
  test('移动端登录页应渲染登录表单', async ({ page }) => {
    await page.goto('/m/login');
    await expect(page.getByLabel('用户名')).toBeVisible();
    await expect(page.getByLabel('密码')).toBeVisible();
    await expect(page.getByRole('button', { name: '登录' })).toBeVisible();
  });
});

test.describe('移动端布局回归（防 P0-8 复发）', () => {
  // 防 P0-8：/m 页面曾直接复用含 MainLayout 的 PC 页面，导致桌面 TopNav + 底部 Tab 双导航
  test('移动端管理页不应出现桌面 TopNav', async ({ page }, testInfo) => {
    // 仅 mobile 项目有意义：桌面 UA 访问 /m/products 会被 proxy 重定向
    // 回 /products（含桌面 TopNav），断言必挂（此前编译慢时幸免）
    test.skip(testInfo.project.name !== 'mobile', '移动端布局断言仅针对移动项目');

    await page.goto('/m/products');
    // 移动端布局只应有自己的壳与 BottomNav，不得挂载桌面 TopNav。
    await expect(page.getByTestId('top-nav')).toHaveCount(0);
  });
});

test.describe('DateRangePicker 矮视口回归（防 #161 复发）', () => {
  // 防 #161：矮视口下日期区间弹层曾溢出视口、「确定」按钮不可达；
  // #161 以 max-h-[min(calc(100dvh_-_2rem),44rem)] + sticky footer 修复，
  // PR #164 修正 calc 任意值空格语法后高度兜底才真正生效——本用例以修正后行为为准。
  // 仅桌面项目有意义（mobile 项目 numberOfMonths=1、视口语义不同）
  test.use({ viewport: { width: 1280, height: 600 } });

  test('600px 视口下日期区间弹层「确定」按钮应在视口内可达', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name === 'mobile', '矮视口断言仅针对桌面项目');

    // 数据无关：任意组合的 trades 子页筛选栏都有 DateRangePicker，用 E2E_PORT 直达
    await gotoPortfolioSubpage(page, E2E_PORT, 'trades');

    // #1179：默认「近1年」触发器为「交易日期 | 近1年」（不再含 ~），按维度定位 → 自定义 → 确定可达
    const trigger = page.getByRole('button').filter({ hasText: '交易日期' }).first();
    const custom = page.getByRole('button', { name: '自定义', exact: true });
    await openPopover(page, trigger, custom);
    await custom.click();

    const confirmBtn = page.getByRole('button', { name: '确定' });
    await expect(confirmBtn).toBeVisible();
    const box = await confirmBtn.boundingBox();
    expect(box, '「确定」按钮未渲染出 boundingBox').not.toBeNull();
    if (box) {
      expect(box.y).toBeGreaterThanOrEqual(0);
      expect(box.y + box.height).toBeLessThanOrEqual(600);
    }
    await page.keyboard.press('Escape');
    await settlePopovers(page);
  });
});

test.describe('持仓明细维度二级分组（防 #109 / #114 复发，#128 维度化）', () => {
  // 防 #109：同分组产品曾各自独立成卡、无分组级合计；
  // 关系式断言（子分组头合计 = 名下各卡市值之和），不硬绑定生产快照数字
  // V4 定稿 + #114 修正：分组 chip 始终位于产品名之上（与大类同名除外），
  // chip 行合计恒显示（无论名下 1 卡还是多卡）；
  // data-testid="asset-group-header" 挂在所有 chip 行上
  // #128：分组数据源从 asset_name 换成维度 name；#915：二级分组改为维度子集
  // 组合键（默认子集 D3：股票/债券 region,segment、商品 segment、现金平铺）
  // #595 聚合语义不变；#944 Phase 7.1 桌面卡改为账表行，移动仍为聚合卡
  test('子分组头合计金额应等于名下各产品市值之和（含单卡分组）', async ({ page }) => {
    // E2E_ACTIVE 种子契约：2 日快照 + 510300.SH 持仓 → 持仓明细区必渲染（不再优雅 skip）。
    // 移动端经 middleware 重定向到 /m 详情页，PortfolioHoldings 为双端共享组件，故本
    // 用例在 mobile project 同样真跑（旧 `href^="/portfolio/"` 定位曾使其在移动端恒 skip）。
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    await expect(page.getByText('持仓明细')).toBeVisible({ timeout: 10_000 });

    const headers = page.locator('[data-testid="asset-group-header"]');
    // #595 起持仓聚合数据独立于首屏门加载：标题先渲染、数据后到——
    // count() 无重试，先等首个 chip 可见再计数（防数据未回时的 0 计数竞态）
    await expect(headers.first()).toBeVisible({ timeout: 10_000 });
    const headerCount = await headers.count();
    // 510300.SH=ASSET_STOCK 按默认子集 region,segment 组合键分组（#915，键「中国·综合」）、
    // 组名与大类「股票」不同名 → 子分组 chip 必渲染
    expect(headerCount, 'E2E_ACTIVE 持仓应渲染出至少一个子分组头').toBeGreaterThanOrEqual(1);

    // 卡内首个两位小数数字 = 市值大数字（行 1）；占比一位小数不匹配
    const firstAmount = (text: string) =>
      Number(text.replace(/\s+/g, ' ').match(/[\d,]+\.\d{2}/)?.[0].replace(/,/g, ''));

    for (let i = 0; i < headerCount; i++) {
      const header = headers.nth(i);
      const group = header.locator('xpath=ancestor::*[@data-testid="asset-group"]');
      const cards = group.locator(
        '[data-testid="holding-product-card"], [data-testid="holding-product-row"]',
      );
      expect(await cards.count()).toBeGreaterThanOrEqual(1);

      const headerTotal = firstAmount(await header.innerText());
      let cardSum = 0;
      const cardCount = await cards.count();
      for (let j = 0; j < cardCount; j++) {
        cardSum += firstAmount(await cards.nth(j).innerText());
      }
      expect(headerTotal).toBeCloseTo(cardSum, 1);
    }
  });
});

test.describe('组合净值走势卡双端一致（#649）', () => {
  // 抽取前：区间切换只在桌面落地（#99），移动端恒全量、无 chips、空数据整卡不渲染；
  // 桌面页级分支不论区间恒写「该区间暂无净值数据」。移动端那句「暂无净值数据」来自
  // NavCurve 内置空态，而抽取前该页只在有数据时才渲染曲线，故内置句在组合页是不可达
  // 分支（只在产品/平台页曲线卡生效）——两套文案是潜在漂移，不是两端各自呈现过的观感。
  // 抽取后组件自持 navRange 与 start_date，双端同能力、空态文案单点。
  test('区间 chips 双端同款：默认成立以来不带 start_date，切区间后按区间起点重新取数', async ({ page }) => {
    // 「成立以来 = 不带 start_date」是移动端默认态与抽取前恒全量等价的锚点，注册必须在 goto 前
    const fullRange = page.waitForRequest(
      (r) => r.url().includes('/nav-history') && !r.url().includes('start_date='),
      { timeout: 10_000 },
    );
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    await fullRange;

    const card = page.getByTestId('portfolio-nav-trend-card');
    await expect(card).toBeVisible();
    // 默认「成立以来」= 移动端抽取前的恒全量行为，双端同一初值（同一缓存键）
    await expect(page.getByTestId('nav-range-all')).toHaveAttribute('aria-pressed', 'true');

    // 归属与取值都钉住：只断 URL 里「有 start_date=」时，6m/1y/3y 的分支写反照样全绿。
    // 容差 30 天远小于相邻窗口间隔（182/365/1096），能吸收 setMonth 月末进位与闰年，
    // 又不至于放过整档窗口取错。
    const expectedDaysBack: Record<string, number> = { '6m': 182, '1y': 365, '3y': 1096 };
    for (const [key, days] of Object.entries(expectedDaysBack)) {
      const ranged = page.waitForRequest(
        (r) => r.url().includes('/nav-history') && r.url().includes('start_date='),
        { timeout: 10_000 },
      );
      await page.getByTestId(`nav-range-${key}`).click();
      const sent = new URL((await ranged).url()).searchParams.get('start_date') ?? '';
      expect(sent, `${key} 应带 yyyy-mm-dd 形式的 start_date`).toMatch(/^\d{4}-\d{2}-\d{2}$/);
      const [year, month, day] = sent.split('-').map(Number);
      // 按本地时区解析（不做 UTC 切片，#640 U-4），与组件侧 toDateOnly 同一时钟
      const daysBack = Math.round(
        (Date.now() - new Date(year, month - 1, day).getTime()) / 86_400_000,
      );
      expect(
        Math.abs(daysBack - days),
        `${key} 起点 ${sent} 偏离 ${days} 天过多`,
      ).toBeLessThanOrEqual(30);
      await expect(page.getByTestId(`nav-range-${key}`)).toHaveAttribute('aria-pressed', 'true');
    }
    await expect(page.getByTestId('nav-range-all')).toHaveAttribute('aria-pressed', 'false');
  });

  test('空数据：卡片仍渲染 + 卡内空态，全量态与区间态措辞由组件单点决定', async ({ page }) => {
    // 延迟 3s  fulfill，制造一个可断言的「加载中」窗口（#649 L2 S2：加载期不得写成空态）
    await page.route('**/nav-history**', async (route) => {
      await new Promise((r) => setTimeout(r, 3_000));
      await route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
    });
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const card = page.getByTestId('portfolio-nav-trend-card');
    // 移动端抽取前是「整卡不渲染」，现与桌面一致：卡恒在、加载期 spinner、空数据才落空态。
    await expect(card).toBeVisible();
    // 取数在途时先出 spinner：修复前此处会渲染空态文案，本断言即红
    await expect(card.getByText('暂无净值数据', { exact: true })).toHaveCount(0);
    // 措辞用 exact 断言——「该区间暂无净值数据」本身包含「暂无净值数据」，
    // 非 exact 会让全量态断言在区间态文案下也假绿
    await expect(card.getByText('暂无净值数据', { exact: true })).toBeVisible();
    await page.getByTestId('nav-range-1y').click();
    await expect(card.getByText('该区间暂无净值数据', { exact: true })).toBeVisible();
    // 与本 spec 下一条失败用例互为负向：两条各自 route 各自页面，同页可区分性只能靠
    // 「空态这条不含失败文案、失败那条不含空态文案」成对承载（#663④ 的判序要求）
    await expect(card).not.toContainText('加载失败');
  });

  test('净值走势卡读取失败 → 失败态而非「暂无净值数据」（#663④，形态最重的一处）', async ({
    page,
  }) => {
    // 抽取前后这里是同一个失效面：useNavHistory 不取 isError，失败直接落进空态分支，
    // 把「取不到」说成「这个区间没有净值」——用户与排障者从页面上无从区分。
    // 判据限定在组合侧 nav-history：产品侧同名端点前缀不同段，/returns 与 /performance
    // 也在同页，写宽了会以错误理由变红或变绿（不复用本 spec 上面的 '**/nav-history**'，
    // 那条同时命中两个端点，只是恰好没串台）。
    await page.route(/\/api\/portfolios\/[^/]+\/nav-history(\?|$)/, (route) =>
      route.fulfill({
        status: 500,
        json: { detail: { error: 'INTERNAL', message: '净值序列服务暂不可用' } },
      })
    );
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const card = page.getByTestId('portfolio-nav-trend-card');
    await expect(card).toBeVisible();
    await expect(card).toContainText('加载失败：净值序列服务暂不可用', { timeout: 10_000 });
    // 承重的一条：失败不得伪装成空态（全量与区间两句都不许出现）
    await expect(card).not.toContainText('暂无净值数据');
    const retry = card.getByRole('button', { name: '重试' });
    await expect(retry).toBeVisible();
    const refetched = page.waitForRequest(
      (r) => r.method() === 'GET' && /\/api\/portfolios\/[^/]+\/nav-history/.test(r.url()),
      { timeout: 10_000 },
    );
    await retry.click();
    await refetched;
  });
});

test.describe('净值折线图焦点与绘图区（#941）', () => {
  test('A2/A3 普通刻度回收留白，pointer/touch 无粗框，Tab/方向键保留 Tooltip 与选中点', async ({ page }, testInfo) => {
    test.setTimeout(60_000);
    const errors = collectPageErrors(page);
    await mockPortfolioNavCurve(page);
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const card = page.getByTestId('portfolio-nav-trend-card');
    const curve = navCurveInCard(card);
    const geometry = await expectNavCurveGeometry(card, '组合净值标准夹具', {
      requireReferenceLabel: true,
    });
    expect(geometry.plotWidth, '普通刻度夹具应回收有效绘图区').toBeGreaterThan(200);
    expect(curve).toHaveCSS('height', testInfo.project.name === 'mobile' ? '200px' : '300px');

    const focusedTags = await expectNavCurvePointerInteraction(
      page,
      card,
      testInfo.project.name === 'mobile' ? 'touch' : 'mouse',
      '组合净值指针',
    );
    if (testInfo.project.name !== 'mobile') {
      expect(focusedTags, '鼠标必须实际覆盖根 SVG 与内部可聚焦 g，不得只测根').toContain('svg');
      expect(focusedTags).toContain('g');
    }

    await expectNavCurveKeyboardNavigation(page, card, NAV_CURVE_STANDARD, '组合净值键盘');
    await captureNavCardThemes(page, card, testInfo.outputPath('nav941-portfolio-standard'));
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  test('A4 组合区间：320/360/390 与 125% 下整颗换行、文字单行、常规宽度四颗同排', async ({ page }, testInfo) => {
    test.setTimeout(90_000);
    await mockPortfolioNavCurve(page);
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const card = page.getByTestId('portfolio-nav-trend-card');
    const group = card.getByRole('group', { name: '净值区间' });
    const height = page.viewportSize()?.height ?? 720;
    const isMobile = testInfo.project.name === 'mobile';
    const normalWidth = isMobile ? 390 : 1280;
    const widths = isMobile ? [320, 360, 390] : [768, 1024, 1280];

    await page.setViewportSize({ width: normalWidth, height });
    await expectNavRangeLayout(group, `组合区间 ${normalWidth} 常规字号`, { fontSize: 12, singleRow: true });
    for (const scale of [100, 125] as const) {
      await setNavTextScale(page, scale);
      for (const width of widths) {
        await page.setViewportSize({ width, height });
        await expect(async () => {
          await expectNavCurveGeometry(card, `组合图表 ${width}px/${scale}%`, { minSvgWidth: 0 });
          await expectNavRangeLayout(group, `组合区间 ${width}px/${scale}%`, {
            fontSize: scale === 125 ? 15 : 12,
          });
        }).toPass({ timeout: 5_000 });
      }
    }

    // 真实键盘往返把首颗按钮置于 focus-visible，确认 ring 未被换行/卡片裁掉。
    const first = group.getByRole('button').first();
    await first.focus();
    await page.keyboard.press('Tab');
    await page.keyboard.press('Shift+Tab');
    await expect(first).toBeFocused();
    expect(await first.evaluate((el) => getComputedStyle(el).boxShadow)).not.toBe('none');
    await page.setViewportSize({ width: isMobile ? 320 : 768, height });
    await expectNavCurveGeometry(card, `组合图表 ${isMobile ? 320 : 768}px/125% 最终态`, { minSvgWidth: 0 });
    await expectNavRangeLayout(group, `组合区间 ${isMobile ? 320 : 768}px/125% 最终态`, { fontSize: 15 });
    await captureNavCardThemes(page, card, testInfo.outputPath(`nav941-portfolio-ranges-${isMobile ? 320 : 768}-125`));
  });
});

test.describe('产品列表失败态（#663⑤）', () => {
  test('产品列表读取失败 → 卡内失败态与重试，不与「暂无产品」同形', async ({ page }) => {
    // 断言必须 scope 到卡内：useProductList 失败时 hook 还会弹标题为「产品列表加载失败」
    // 的 toast，页面级 toContainText('加载失败') 会在 toast 存活期假绿、3s 后假红。
    // 不额外断「旧行集仍在屏上」：实测请求失败时 react-query 会清空 data，那个前提
    // 不成立（也因此本页的 `products.length === 0` 前件恒真、判序不可观测，见组件注释）。
    await page.route(/\/api\/products(\?|$)/, (route) =>
      route.fulfill({
        status: 500,
        json: { detail: { error: 'INTERNAL', message: '产品目录服务暂不可用' } },
      })
    );
    await page.goto('/products');
    const card = page.getByTestId('products-list-card');
    await expect(card).toContainText('加载失败：产品目录服务暂不可用', { timeout: 10_000 });
    // 承重负向：旧形态用 EmptyState 承载失败，与真·空态只差文案、共用同一视觉形态
    await expect(card).not.toContainText('暂无产品');
    const retry = card.getByRole('button', { name: '重试' });
    await expect(retry).toBeVisible();
    const refetched = page.waitForRequest(
      (r) => r.method() === 'GET' && /\/api\/products(\?|$)/.test(r.url()),
      { timeout: 10_000 },
    );
    await retry.click();
    await refetched;
  });
});

// #715：任务页下线后，执行历史与 log_cleanup 手动触发迁到设置页「日志管理」Tab，
// 批量净值同步迁到产品页。这里钉三件：读侧失败不伪装空态（口径①，照 nav-history 范例）、
// 迁移后入口可达、批量同步按钮在产品页可见。E2E 只有 admin 会话，viewer 不可见由
// AdminGuard / useRoleCheck 结构保证，不在此断。
test.describe('日志管理 Tab 与批量同步迁移（#715）', () => {
  test('登录日志读取失败 → 失败态而非「暂无登录日志」，重试真重发', async ({ page }) => {
    // 判据限定 /api/system/logs/login：同页还会打 audit/error/executions 端点，
    // 写宽了会以错误理由变红/变绿。scope 到卡内断言，避免命中 toast 等旁路文案。
    await page.route(/\/api\/system\/logs\/login(\?|$)/, (route) =>
      route.fulfill({
        status: 500,
        json: { detail: { error: 'INTERNAL', message: '登录日志服务暂不可用' } },
      }),
    );
    await openSettingsSection(page, '日志管理', '日志管理');
    const card = page.getByTestId('login-logs-card');
    await expect(card).toContainText('加载失败：登录日志服务暂不可用', { timeout: 10_000 });
    // 承重负向：失败不得伪装成空态（这是迁移前 TasksContent/日志读侧的病）
    await expect(card).not.toContainText('暂无登录日志');
    const retry = card.getByRole('button', { name: '重试' });
    await expect(retry).toBeVisible();
    // 必须在失败态可见后注册，否则 react-query 首取的自动重试会在「没点重试」时也命中
    const refetched = page.waitForRequest(
      (r) => r.method() === 'GET' && /\/api\/system\/logs\/login(\?|$)/.test(r.url()),
      { timeout: 10_000 },
    );
    await retry.click();
    await refetched;
  });

  test('执行历史子 Tab 可达：卡片、task 过滤、「立即清理」按钮均在（log_cleanup 迁移后入口）', async ({
    page,
  }) => {
    await openSettingsSection(page, '日志管理', '日志管理');
    await page.getByRole('tab', { name: '执行历史' }).click();
    const card = page.getByTestId('executions-card');
    await expect(card).toBeVisible({ timeout: 10_000 });
    // 只断 chrome（卡片 + 控件），不断行集：E2E 库执行记录可能为空，空态即 EmptyState
    await expect(card.getByTestId('executions-task-filter')).toBeVisible();
    await expect(card.getByTestId('log-cleanup-run')).toBeVisible();
  });

  test('产品页「批量净值同步」按钮可见（nav_sync 迁移后入口）', async ({ page }, testInfo) => {
    await page.goto('/products');
    if (testInfo.project.name === 'mobile') {
      // #904 P1：移动次动作收 ⋯ 抽屉，先开抽屉再断入口（桌面仍页头直给）
      await page.getByTestId('products-more-trigger').click();
    }
    await expect(page.getByTestId('batch-nav-sync')).toBeVisible({ timeout: 10_000 });
  });
});

test.describe('桌面窄屏底部导航（#658 L2 Blocker 1 回归网）', () => {
  // 防 Blocker 1：basePath 写成 "/" 时 href 拼成 "//dashboard" 这种协议相对 URL（指向名为
  // dashboard 的 host），桌面窄屏五个入口整体离开本站、激活高亮恒假。此前三层门禁结构上
  // 碰不到这一面：chromium project 固定 1280 宽（本导航被 lg:hidden 隐藏）、mobile project
  // 走 /m 前缀（拼接恰好正确）、vitest 分母不含 components。
  test.use({ viewport: { width: 900, height: 800 } });

  test('窄屏底部导航 href 同源、当前项带 aria-current、点击到达同站一级页', async ({ page }, testInfo) => {
    test.skip(
      testInfo.project.name !== 'chromium',
      '桌面窄视口断言仅针对桌面项目（mobile 项目 390px 视口走 /m 端，另一条用例覆盖）',
    );

    const nav = page.getByTestId('bottom-nav');
    await page.goto('/dashboard');
    await expect(nav).toBeVisible();
    const origin = new URL(page.url()).origin;

    // 协议相对形态是本次回归的唯一特征：钉住它比钉住链接条数更判得出修复前后
    await expect(nav.locator('a[href^="//"]')).toHaveCount(0);
    for (const item of NAV_ITEMS.filter((i) => i.mobileTab)) {
      await expect(nav.locator(`a[href="${item.href}"]`)).toHaveCount(1);
    }
    // 高亮本身是类名（定位器契约禁止按它定位），aria-current 是同一判定的可测面
    await expect(nav.locator('a[href="/dashboard"][aria-current="page"]')).toHaveCount(1);

    await nav.locator('a[href="/portfolio"]').click();
    await page.waitForURL('**/portfolio');
    const after = new URL(page.url());
    expect(
      `${after.origin}${after.pathname}`,
      `点击应留在本站一级页，实际落到 ${page.url()}`,
    ).toBe(`${origin}/portfolio`);
    await expect(nav.locator('a[href="/portfolio"][aria-current="page"]')).toHaveCount(1);
  });
});

test.describe('非主导航管理页的站内出口（#658 L2 Blocker 2 / #894 补桌面侧）', () => {
  // 本用例原以「桌面端这些页走侧边栏，无此形态」为由 skip 桌面端。该前提在 #878 把
  // 投资人/平台/分类设为 inNav:false（顶部导航不再列出）后已失效，桌面因此既漏了出口、
  // 守卫又静默放行——与 e2e/AGENTS.md 禁止的「把未证前提写进 skip」同一种病。
  // 现双端真跑：出口自 #904 起由页头 PageHeader 面包屑承载（布局不再渲染返回行），
  // href 仍由 mobileExitPaths 按自己的轴派生；viewer 无权限态出口在 AdminGuard。
  test('经页内入口进入后可返回宿主页，不再「可达即被困」', async ({ page }, testInfo) => {
    const isMobile = testInfo.project.name === 'mobile';
    const basePath: '' | '/m' = isMobile ? '/m' : '';

    // 先走一遍真实入口：钉住组件里的路径字面量与 navItems 的 entryHost 仍对齐
    // （#878 平台管理入口从设置页迁到产品页头部）
    await page.goto(`${basePath}/products`);
    if (isMobile) {
      // #904 P1：移动语境入口收 ⋯ 抽屉，先开抽屉再走入口（桌面页头直给）
      await page.getByTestId('products-more-trigger').click();
    }
    await page.getByRole('link', { name: '平台管理' }).click();
    await page.waitForURL(`**${basePath}/platforms`);

    for (const exit of mobileExitPaths(basePath)) {
      await page.goto(exit.path);
      const back = page.getByRole('link', { name: `返回${exit.label}` });
      await expect(back, `${exit.path} 应有站内出口`).toBeVisible();

      // 该页不在本端主导航里——这正是出口必须存在的理由，也是修复前桌面红的那一条
      if (isMobile) {
        // MobileLayout 在所有 /m 内容页渲染顶栏，但只在一级 Tab 页渲染底部导航
        await expect(page.getByTestId('mobile-top-bar')).toBeVisible();
        await expect(page.getByTestId('bottom-nav')).toHaveCount(0);
      } else {
        // 桌面宽屏 TopNav 可见，但不列出语境分布入口页
        await expect(page.getByTestId('top-nav').locator(`a[href="${exit.path}"]`)).toHaveCount(0);
      }

      await back.click();
      await page.waitForURL(`**${exit.href}`);
      expect(new URL(page.url()).pathname, `返回应落在 ${exit.href}`).toBe(exit.href);
    }
  });
});

test.describe('桌面窄屏管理页出口（#894/#944：TopNav 隐藏 + 底部导航不含该页）', () => {
  // 最严重的一档：<lg 时 TopNav hidden lg:block 不显示，底部导航又按 mobileTab 过滤同样
  // 不含这三页，页内唯一出路只剩指向 /dashboard 的紧凑头栏 Logo（不是宿主页）。
  // chromium project 固定 1280 宽，只跑宽屏会整档漏掉，故显式降视口（手法同上一条
  // #658 窄屏导航用例）。
  test.use({ viewport: { width: 900, height: 800 } });

  test('窄屏三页仍有返回宿主出口，TopNav 隐藏且底部导航不含该页', async ({ page }, testInfo) => {
    test.skip(
      testInfo.project.name !== 'chromium',
      '桌面窄视口断言仅针对桌面项目（mobile 项目 390px 走 /m 端、由 MobileLayout 提供出口，镜像用例是上一条双端出口断言）',
    );

    const nav = page.getByTestId('bottom-nav');
    for (const exit of mobileExitPaths('')) {
      await page.goto(exit.path);
      await expect(
        page.getByRole('link', { name: `返回${exit.label}` }),
        `${exit.path} 窄屏应有站内出口`,
      ).toBeVisible();
      await expect(page.getByTestId('top-nav')).toBeHidden();
      await expect(page.getByTestId('mobile-top-bar')).toHaveCount(0);
      await expect(nav).toBeVisible();
      await expect(nav.locator(`a[href="${exit.path}"]`)).toHaveCount(0);
    }
  });
});

test.describe('图标返回按钮的可访问名（#894 B）', () => {
  // 这 7 处曾是纯图标、既无可见文本也无 aria-label：读屏听不出是返回，E2E 也无法按
  // role+name 定位。对照页 products/[code] 一直带 aria-label="返回"，故此前没暴露。
  // toBeVisible 的 strict mode 同时钉住「唯一命中」——同名多命中会直接红。
  test('组合详情与六个子页的返回按钮均可按 role+name 唯一命中', async ({ page }, testInfo) => {
    const portfolioHref = `${testInfo.project.name === 'mobile' ? '/m' : ''}/portfolio/${E2E_ACTIVE}`;
    const portfolioListHref = `${testInfo.project.name === 'mobile' ? '/m' : ''}/portfolio`;
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    await expect(page.getByRole('link', { name: '返回组合列表' })).toBeVisible();

    // positions 的渲染信号桌面专属（见 helpers SUBPAGE_READY 注），移动端自行 goto
    if (testInfo.project.name === 'mobile') {
      await page.goto(portfolioPath(E2E_ACTIVE, 'positions'));
      await page.getByTestId('cash-update-trigger').waitFor({ state: 'visible', timeout: 15_000 });
    } else {
      await gotoPortfolioSubpage(page, E2E_ACTIVE, 'positions');
    }
    const positionsCrumb = page.getByRole('link', { name: '返回组合详情' });
    await expect(positionsCrumb).toBeVisible();
    await expect(positionsCrumb).toHaveText('E2E 活跃组合');
    await expect(positionsCrumb).toHaveAttribute('href', portfolioHref);
    if (testInfo.project.name === 'mobile') {
      await expectMobilePageInsets(page, [
        page.getByTestId('positions-summary'),
        page.getByTestId('positions-list').locator(':scope > :first-child'),
      ]);
    }

    const flowContents = {
      trades: 'trade-list-card-content',
      subscriptions: 'subscription-list-card-content',
      'share-change-events': 'event-list-card-content',
      snapshots: 'snapshot-list-card-content',
      'cash-flows': 'cash-flow-list-card-content',
    } as const;
    for (const sub of ['trades', 'subscriptions', 'share-change-events', 'snapshots', 'cash-flows'] as const) {
      await gotoPortfolioSubpage(page, E2E_ACTIVE, sub);
      const content = page.getByTestId(flowContents[sub]);
      await expect(content).toBeVisible();
      const geometry = await content.evaluate((element) => {
        const section = element.parentElement!;
        const style = getComputedStyle(section);
        return {
          tag: section.tagName,
          radius: style.borderRadius,
          background: style.backgroundColor,
          border: style.borderTopWidth,
          contentX: element.getBoundingClientRect().x,
          sectionX: section.getBoundingClientRect().x,
          headingX: section.querySelector('h2')?.getBoundingClientRect().x ?? -1,
        };
      });
      const titleX = (await page.getByRole('heading', { level: 1 }).boundingBox())!.x;
      expect(geometry.tag, `${sub} 列表采用阅读分段`).toBe('SECTION');
      expect(geometry.radius, `${sub} 外壳无圆角`).toBe('0px');
      expect(geometry.background, `${sub} 外壳沿用页面底色`).toBe('rgba(0, 0, 0, 0)');
      expect(geometry.border, `${sub} 普通分段使用轻线`).toBe('1px');
      for (const x of [geometry.contentX, geometry.sectionX, geometry.headingX]) {
        expect(Math.abs(x - titleX), `${sub} 页头、区块标题与内容同轴`).toBeLessThanOrEqual(1);
      }
      if (testInfo.project.name === 'chromium') {
        const surface = await page.getByTestId('page-header').locator(':scope > div')
          .evaluate((element) => getComputedStyle(element).backgroundColor);
        await expect(content.locator('thead')).toHaveCSS('background-color', surface);
      }
      if (sub === 'snapshots' || sub === 'cash-flows') {
        const sections = sub === 'snapshots'
          ? [page.getByTestId('snapshot-status-card'), page.getByRole('region', { name: '快照操作', exact: true })]
          : [page.getByRole('region', { name: '现金概览', exact: true })];
        for (const section of sections) {
          await expect(section).toHaveCSS('border-radius', '0px');
          await expect(section).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
          expect(Math.abs((await section.boundingBox())!.x - titleX), `${sub} 概览/操作同轴`).toBeLessThanOrEqual(1);
        }
      }
      const crumb = page.getByRole('link', { name: '返回组合详情' });
      await expect(crumb, `${sub} 的返回按钮应有可访问名`).toBeVisible();
      await expect(crumb).toHaveText('E2E 活跃组合');
      await expect(crumb).toHaveAttribute('href', portfolioHref);
      if (sub === 'snapshots') {
        if (testInfo.project.name === 'mobile') {
          await expectMobilePageInsets(page, [page.getByTestId('snapshot-status-card')]);
        }
        await expect(page.getByRole('link', { name: '返回组合列表' })).toHaveAttribute(
          'href',
          portfolioListHref,
        );
      }
    }
  });
});

// #683 A/C：两处读侧路径**从未接入失败态**（不是「有 QueryErrorState 副本没收敛」）。
// 补的是缺掉的失败分支，病是「后端 5xx 被渲染成这里没有数据」。
test.describe('读侧失败伪装成空态（#683 A 平台页 / C 交易列表页）', () => {
  test('平台列表读取失败 → 失败态优先于「暂无平台」，重试真重发（#683 A1）', async ({ page }) => {
    // PlatformsContent 原先只解 data/isLoading：5xx 时 hook 弹一条几秒即消失的 toast
    // （#214 车道，本批按维护者判定**保留**、不撤，撤它会连带撤掉 5 处选择框的失败提示），
    // 页面主体却照旧断言「环境里没有平台」——用户会去重复新建（同 code 撞 ALREADY_EXISTS）。
    // 断言取**完整前缀串**：toast 标题「平台列表加载失败」+ 正文 message 拼接后不含带全角
    // 冒号的「加载失败：」，故页面级直达该串即唯一命中，本页 <Card> 无需新增 data-testid。
    await page.route(/\/api\/platforms(\?|$)/, (route) =>
      route.fulfill({
        status: 500,
        json: { detail: { error: 'INTERNAL', message: '平台目录服务暂不可用' } },
      }),
    );
    await page.goto('/platforms');
    await expect(page.getByText('加载失败：平台目录服务暂不可用')).toBeVisible({ timeout: 10_000 });
    // 承重负向：失败不得伪装成空态
    await expect(page.getByText('暂无平台')).toHaveCount(0);
    const retry = page.getByRole('button', { name: '重试' });
    await expect(retry).toBeVisible();
    // waitForRequest 必须在失败态可见之后注册，否则 retry:1 的自动重试会在「没点重试」时也命中
    const refetched = page.waitForRequest(
      (r) => r.method() === 'GET' && /\/api\/platforms(\?|$)/.test(r.url()),
      { timeout: 10_000 },
    );
    await retry.click();
    await refetched;
  });

  test('平台列表正常态仍渲染行集、两句兜底文案都不出现（#683 A2，防把空态改坏）', async ({ page }, testInfo) => {
    // 不 mock。本批只把「失败」从「空态」里分出来，真·有数据与真·空的形态都不许被顺带改坏。
    await page.goto('/platforms');
    if (testInfo.project.name === 'mobile') {
      // #897 方案 A：移动改卡片列表后行集断言改卡片锚点；桌面仍断 cells（旧断言去向）
      await expect(page.getByTestId('platform-card').filter({ hasText: '华宝证券' })).toBeVisible({ timeout: 10_000 });
      await expect(page.getByTestId('platform-card').filter({ hasText: '蚂蚁财富' })).toBeVisible();
    } else {
      await expect(page.getByRole('cell', { name: '华宝证券' })).toBeVisible({ timeout: 10_000 });
      await expect(page.getByRole('cell', { name: '蚂蚁财富' })).toBeVisible();
    }
    await expect(page.getByText('暂无平台')).toHaveCount(0);
    await expect(page.getByText('加载失败')).toHaveCount(0);
  });

  test('调仓交易列表读取失败 → 失败态优先于两个空态、不给出「重置筛选」（#683 C1）', async ({ page }) => {
    // 本页失败原先落「暂无交易记录」；带任何筛选时更糟——落「无符合筛选条件的记录」**外加一个
    // 「重置筛选」按钮**，把后端故障引导成「你筛错了」（C2 专门钉这一形态）。
    // useTradeList 不弹 toast（与 usePlatformList 不同），失败块是本唯一出口，因此判据必须
    // scoped 到 /api/trades：写宽会把同页 /api/platforms 也 mock 掉，多出一个不相干出口。
    await page.route(/\/api\/trades(\?|$)/, (route) =>
      route.fulfill({
        status: 500,
        json: { detail: { error: 'INTERNAL', message: '调仓交易列表服务暂不可用' } },
      }),
    );
    // 用 portfolioPath 而非 gotoPortfolioSubpage：后者的渲染信号是页内按钮，失败态下不必依赖
    await page.goto(portfolioPath(E2E_ACTIVE, 'trades'));
    await expect(page.getByText('加载失败：调仓交易列表服务暂不可用')).toBeVisible({ timeout: 10_000 });
    await expect(page.getByText('暂无交易记录')).toHaveCount(0);
    await expect(page.getByText('无符合筛选条件的记录')).toHaveCount(0);
    // 锚定正则不可省：getByRole 的 name 默认是大小写不敏感**子串**匹配（helpers.ts 已把该事实
    // 写成本仓惯例），裸 '重置' 与「重置筛选」互相命中。这里要断的是 EmptyState 里那个缺席，
    // 而筛选栏的「重置」按钮**该在场**（故障期不没收用户的退出口），故不能用它做失败判据。
    await expect(page.getByRole('button', { name: /^重置筛选$/ })).toHaveCount(0);
    const retry = page.getByRole('button', { name: '重试' });
    await expect(retry).toBeVisible();
    const refetched = page.waitForRequest(
      (r) => r.method() === 'GET' && /\/api\/trades(\?|$)/.test(r.url()),
      { timeout: 10_000 },
    );
    await retry.click();
    await refetched;
  });

  test('带筛选时交易列表读取失败仍落失败态，不落「无符合筛选条件的记录」（#683 C2）', async (
    { page },
    testInfo,
  ) => {
    // 口径③要求的**可观测形态**：只有「失败且带筛选」才能让「失败排在长度为 0 之前」这个判序
    // 在屏上显形——默认筛选下失败只落「暂无交易记录」，看不出前件位置。
    // 实测结论（react-query 5.102.8，首取/换键失败）：失败时 data 被清空、旧行集**不在屏上**，
    // 故组件里 `trades.length === 0` 前件恒真、原样保留（口径③不顺手重排）；但失败臂写在外层
    // 三元而非塞进该前件之内——同键**后台重取**失败时 data 保留（isRefetchError），嵌套形在那
    // 一态下会让失败块变成不可达分支。
    await page.route(/\/api\/trades(\?|$)/, (route) =>
      route.fulfill({
        status: 500,
        json: { detail: { error: 'INTERNAL', message: '带筛选交易查询服务暂不可用' } },
      }),
    );
    await page.goto(portfolioPath(E2E_ACTIVE, 'trades'));
    await expect(page.getByText('加载失败：带筛选交易查询服务暂不可用')).toBeVisible({ timeout: 10_000 });
    // 先确认无筛选形态，再激活状态筛选（移动端筛选栏默认折叠，桌面 no-op，#383 口径）
    await openFilterPanelIfMobile(page, testInfo);
    const statusTrigger = page.getByRole('combobox').filter({ hasText: '全部状态' });
    const pendingOption = page.getByRole('option', { name: '待确认' });
    await openPopover(page, statusTrigger, pendingOption);
    await pendingOption.click({ timeout: 10_000 });
    await settlePopovers(page);
    // 换筛选键后再次 500：仍是失败块，且**绝不**得到「无符合筛选条件的记录」+「重置筛选」
    await expect(page.getByText('加载失败：带筛选交易查询服务暂不可用')).toBeVisible({ timeout: 10_000 });
    await expect(page.getByText('无符合筛选条件的记录')).toHaveCount(0);
    await expect(page.getByRole('button', { name: /^重置筛选$/ })).toHaveCount(0);
  });
});

test.describe('组合统计卡累计收益率 chip（#904 P0b）', () => {
  test('active 渲染 soft 底 foreground 字；draft 不渲染', async ({ page }, testInfo) => {
    await gotoPortfolioDetail(page, E2E_ACTIVE);
    const chip = page.getByTestId('portfolio-stat-return-chip');
    await expect(chip).toBeVisible();
    await expect(chip).toContainText('+3.00%');
    // soft 轨 foreground（L2 blocker 修复）：主色 text-gain 配 soft 底 light 仅 4.38:1 低于 AA
    await expect(chip).toHaveClass(/text-gain-foreground/);
    // draft 一律自建、不复用 E2E_PORT（#636：会被 trade-buy-amount-linkage 激活，
    // 拿它断 draft 随执行顺序漂移，见本文件「删除入口按形态出现」警告）。
    // 新建 draft 无快照 → returns 不请求（enabled=!isDraft）、cumulative_return null → chip 不渲染
    const headers = await openAppAndAuth(page);
    const draftCode = isolatedPortfolioCode('E904C', testInfo, 'D');
    await createPortfolioViaApi(page, headers, draftCode);
    await page.goto(`/portfolio/${draftCode}`);
    await expect(page.getByTestId('portfolio-stat-return-chip')).toHaveCount(0);
  });
});

/** 组合详情统计区的列数与宽金额边界。 */
const D8 = '-12345678.90';
const PORTFOLIO_STAT_IDS = ['total_value', 'nav', 'profit', 'holding_days'] as const;

type StatPrefix = 'portfolio';

/** 把组合详情统计卡的金额数据源注成指定值（只改响应体，不落库、不碰种子） */
async function mockStatAmount(page: Page, raw: string): Promise<void> {
  const value = Number(raw);
  await page.route(
    (url) => url.pathname === `/api/portfolios/${E2E_ACTIVE}`,
    async (route) => {
      const resp = await route.fetch();
      const json = (await resp.json()) as Record<string, unknown>;
      json.total_value = value;
      json.total_profit = value;
      await route.fulfill({ response: resp, body: JSON.stringify(json) });
    },
  );
}

interface StatGridMeasure {
  columns: number;
  rows: string[][];
  minGap: number;
  gaps: { pair: string; gap: number }[];
  inks: { id: string; text: string; width: number; left: number; right: number; boxLeft: number; boxRight: number }[];
  gridWidth: number;
}

/**
 * 量栅格列数与同排邻卡的主数值墨迹间隙（负值即叠印）。
 * 墨迹取文本节点的 `Range.getBoundingClientRect()`（口径同 cash-flows.spec.ts::statValueInks），
 * 不是盒宽——值 div 是块级、被轨道拉满，盒宽量不出相碰。
 */
function measureStatGrid(
  page: Page,
  prefix: StatPrefix,
  ids: readonly string[],
): Promise<StatGridMeasure> {
  return page.evaluate(
    ({ prefix, ids }: { prefix: string; ids: readonly string[] }) => {
      const grid = document.querySelector(`[data-testid="${prefix}-stat-grid"]`);
      if (!grid) throw new Error(`${prefix}-stat-grid 未渲染`);
      const round = (n: number) => Math.round(n * 100) / 100;
      const cards = ids.map((id) => {
        const value = grid.querySelector(`[data-testid="${prefix}-stat-${id}"]`);
        const node = value?.firstChild;
        if (!value || !node) throw new Error(`${prefix}-stat-${id} 主数值文本节点缺失`);
        const range = document.createRange();
        range.selectNodeContents(node);
        const ink = range.getBoundingClientRect();
        // 值 div → CardContent → Card：同排判定用卡片上缘，不用墨迹上缘
        const card = value.parentElement?.parentElement;
        if (!card) throw new Error(`${prefix}-stat-${id} 卡片祖先缺失`);
        const box = card.getBoundingClientRect();
        return {
          id,
          text: (value.textContent ?? '').trim(),
          left: round(ink.left),
          right: round(ink.right),
          width: round(ink.width),
          top: round(box.top),
          boxLeft: round(box.left),
          boxRight: round(box.right),
        };
      });
      const byRow = new Map<number, typeof cards>();
      for (const c of cards) {
        const key = [...byRow.keys()].find((t) => Math.abs(t - c.top) < 2) ?? c.top;
        byRow.set(key, [...(byRow.get(key) ?? []), c]);
      }
      const rows = [...byRow.values()]
        .sort((a, b) => a[0].top - b[0].top)
        .map((row) => row.sort((a, b) => a.left - b.left));
      const gaps: { pair: string; gap: number }[] = [];
      for (const row of rows) {
        for (let i = 1; i < row.length; i += 1) {
          gaps.push({
            pair: `${row[i - 1].id}→${row[i].id}`,
            gap: round(row[i].left - row[i - 1].right),
          });
        }
      }
      return {
        columns: getComputedStyle(grid).gridTemplateColumns.split(/\s+/).filter(Boolean).length,
        rows: rows.map((row) => row.map((c) => c.id)),
        minGap: Math.min(...gaps.map((g) => g.gap)),
        gaps,
        inks: cards.map(({ id, text, width, left, right, boxLeft, boxRight }) => ({ id, text, width, left, right, boxLeft, boxRight })),
        gridWidth: round(grid.getBoundingClientRect().width),
      };
    },
    { prefix, ids },
  );
}

function fmtStatGrid(prefix: StatPrefix, m: StatGridMeasure): string {
  return (
    `${prefix} 栅格 ${m.gridWidth}px：${m.columns} 列 ${JSON.stringify(m.rows)}` +
    ` 间隙 ${JSON.stringify(m.gaps)} 墨迹 ${JSON.stringify(m.inks)}`
  );
}

/** 注入 8 位带符号金额、进页面、等到注入值上屏，再量组合详情栅格 */
async function measureWithWideAmount(
  page: Page,
  ids: readonly string[],
  mobilePath: boolean,
): Promise<StatGridMeasure> {
  await mockStatAmount(page, D8);
  const prefix = mobilePath ? '/m' : '';
  await page.goto(`${prefix}/portfolio/${E2E_ACTIVE}`);
  await expect(page.getByTestId('portfolio-stat-total_value')).toContainText('12,345,678.90', {
    timeout: 15_000,
  });
  return measureStatGrid(page, 'portfolio', ids);
}

test.describe('组合统计卡栅格宽视口与移动端（#774）', () => {
  test('宽视口桌面：组合详情统计卡为四列单行，8 位带符号金额不与邻卡墨迹相碰', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name === 'mobile', '四列断言针对桌面项目（1280 视口 → 容器 960px）');
    const errors = collectPageErrors(page);
    const portfolio = await measureWithWideAmount(page, PORTFOLIO_STAT_IDS, false);
    expect(portfolio.columns, fmtStatGrid('portfolio', portfolio)).toBe(4);
    expect(portfolio.rows, fmtStatGrid('portfolio', portfolio)).toHaveLength(1);
    expect(portfolio.minGap, fmtStatGrid('portfolio', portfolio)).toBeGreaterThan(0);
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  test('移动端：组合详情统计卡为两列，8 位带符号金额不与邻卡墨迹相碰', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'mobile', '移动 variant 断言针对移动项目（iPhone 13 原生视口）');
    const errors = collectPageErrors(page);
    const portfolio = await measureWithWideAmount(page, PORTFOLIO_STAT_IDS, true);
    expect(portfolio.columns, fmtStatGrid('portfolio', portfolio)).toBe(2);
    expect(portfolio.minGap, fmtStatGrid('portfolio', portfolio)).toBeGreaterThan(0);
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });
});

test.describe('组合统计卡栅格桌面 1024 档（#774/#944）', () => {
  test.use({ viewport: { width: 1024, height: 900 } });

  test('1024 档：组合详情统计卡保持四列，8 位带符号金额不与邻卡墨迹相碰', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'chromium', '桌面 1024 档断言仅针对桌面项目');
    const errors = collectPageErrors(page);

    await measureWithWideAmount(page, PORTFOLIO_STAT_IDS, false);
    await page.evaluate(async () => { await document.fonts.ready; });
    for (const [width, columns] of [[900, 2], [1024, 4]]) {
      await page.setViewportSize({ width, height: 900 });
      await expect.poll(async () => {
        const portfolio = await measureStatGrid(page, 'portfolio', PORTFOLIO_STAT_IDS);
        return portfolio.columns === columns && portfolio.minGap > 0 &&
          portfolio.inks.every((ink) => ink.left >= ink.boxLeft - 1 && ink.right <= ink.boxRight + 1);
      }, { message: `${width}px 摘要金额完整保留在自己的分隔格内` }).toBe(true);
    }
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });
});

const DASHBOARD_WIDE_SUMMARY = {
  total_value: 12345678.9,
  total_profit: -12345678.9,
  aggregate_xirr: {
    value: -12.34,
    reliable: true,
    reason: null,
    cash_flow_count: 2,
    holding_days: 420,
  },
  pending_subscription_count: 0,
  pending_trade_count: 0,
  portfolios: [{
    code: 'ESP_WIDE',
    name: '宽金额组合',
    kind: 'nav',
    total_value: 12345678.9,
    total_profit: -12345678.9,
    cumulative_return: -1,
    mwr: -12.34,
    annualization_reliable: true,
    holding_days: 420,
  }],
};

interface DashboardSummaryMeasure {
  fontSizes: Record<string, string>;
  inks: { id: string; text: string; left: number; right: number; top: number; bottom: number }[];
  overlaps: string[];
  overflow: number;
}

async function measureDashboardSummary(page: Page): Promise<DashboardSummaryMeasure> {
  return page.evaluate(() => {
    const root = document.querySelector('[data-testid="dashboard-summary"]');
    if (!root) throw new Error('dashboard-summary 未渲染');
    const ids = ['total_value', 'total_profit', 'aggregate_xirr'];
    const fontSizes: Record<string, string> = {};
    const inks = ids.map((id) => {
      const element = root.querySelector(`[data-testid="dashboard-summary-${id}"]`);
      const node = element?.firstChild;
      if (!element || !node) throw new Error(`dashboard-summary-${id} 文本节点缺失`);
      const range = document.createRange();
      range.selectNodeContents(node);
      const rect = range.getBoundingClientRect();
      const round = (value: number) => Math.round(value * 100) / 100;
      fontSizes[id] = getComputedStyle(element).fontSize;
      return {
        id,
        text: (element.textContent ?? '').trim(),
        left: round(rect.left),
        right: round(rect.right),
        top: round(rect.top),
        bottom: round(rect.bottom),
      };
    });
    const overlaps: string[] = [];
    for (let i = 0; i < inks.length; i += 1) {
      for (let j = i + 1; j < inks.length; j += 1) {
        const a = inks[i];
        const b = inks[j];
        if (a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom) {
          overlaps.push(`${a.id}↔${b.id}`);
        }
      }
    }
    return {
      fontSizes,
      inks,
      overlaps,
      overflow: root.scrollWidth - root.clientWidth,
    };
  });
}

async function openWideDashboard(page: Page, mobilePath: boolean): Promise<DashboardSummaryMeasure> {
  await page.route(
    (url) => url.pathname === '/api/dashboard/summary',
    (route) => route.fulfill({ json: DASHBOARD_WIDE_SUMMARY }),
  );
  await page.goto(mobilePath ? '/m/dashboard' : '/dashboard');
  await expect(page.getByTestId('dashboard-summary-total_value')).toContainText('12,345,678.90', {
    timeout: 15_000,
  });
  await expect(page.getByTestId('dashboard-summary-total_profit')).toHaveText('-¥12,345,678.90');
  return measureDashboardSummary(page);
}

test.describe('首页汇总宽金额几何（#944 Phase 3.2）', () => {
  test('双端：48/36px hero 与 24/18px 收益指标不叠印、不横溢', async ({ page }, testInfo) => {
    const errors = collectPageErrors(page);
    const mobile = testInfo.project.name === 'mobile';
    const measured = await openWideDashboard(page, mobile);
    expect(measured.fontSizes.total_value).toBe(mobile ? '36px' : '48px');
    expect(measured.fontSizes.total_profit).toBe(mobile ? '18px' : '24px');
    expect(measured.fontSizes.aggregate_xirr).toBe(mobile ? '18px' : '24px');
    expect(measured.overlaps, JSON.stringify(measured.inks)).toHaveLength(0);
    expect(measured.overflow, JSON.stringify(measured.inks)).toBeLessThanOrEqual(0);
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });
});

test.describe('首页汇总窄桌面几何（1024 视口）', () => {
  test.use({ viewport: { width: 1024, height: 900 } });

  test('hero 与右侧指标不叠印、不横溢', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== 'chromium', '窄桌面档断言仅针对桌面项目');
    const errors = collectPageErrors(page);
    const measured = await openWideDashboard(page, false);
    expect(measured.overlaps, JSON.stringify(measured.inks)).toHaveLength(0);
    expect(measured.overflow, JSON.stringify(measured.inks)).toBeLessThanOrEqual(0);
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });
});

// #874 常驻护栏：四处 solid 危险确认按钮的载体/前景分工。防复发缺陷＝
// `bg-destructive text-destructive-foreground`（foreground 本为 soft 底定义，压 solid 底
// light 1.59:1 / dark 1.51:1）。正则收紧到 /bg-destructive-solid/：裸 -destructive 与
// -soft 都能匹配 /bg-destructive/，单独用证明不了 solid 载体。
// 删除组合/删除交易两弹窗的护栏在 portfolio-delete.spec.ts 与 trade-buy-amount-linkage.spec.ts
// 既有用例内；本 describe 补申赎删除与重新激活两弹窗（此前无常驻覆盖）。
test.describe('危险确认按钮 solid 载体护栏（#874）', () => {
  test('申赎删除确认按钮：bg-destructive-solid + 白字（防 foreground 压 solid 底复发）', async ({
    page,
  }, testInfo) => {
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('S874', testInfo, 'S');
    await createPortfolioViaApi(page, headers, code);
    const applyDate = await nearestTradingDay(page, headers);
    const sub = await page.request.post('/api/subscriptions', {
      headers,
      data: {
        portfolio_code: code,
        investor_code: 'ADMIN',
        platform_code: 'HBZQ',
        sub_type: 'subscribe',
        amount: 10000,
        apply_date: applyDate,
      },
    });
    expect(sub.status(), await sub.text()).toBe(200);
    const { id } = (await sub.json()) as { id: number };
    try {
      // 删除入口仅 pending 行存在（后端 CANNOT_DELETE_CONFIRMED），自建 pending 夹具
      await gotoPortfolioSubpage(page, code as PortfolioCode, 'subscriptions');
      await page.locator('button[title="删除"]').first().click();
      const dlg = page.getByRole('alertdialog').filter({ hasText: '删除申请' });
      await expect(dlg).toBeVisible();
      const btn = dlg.getByRole('button', { name: '确认' });
      await expect(btn).toHaveClass(/(?:^|\s)bg-destructive-solid(?:\s|$)/);
      await expect(btn).toHaveClass(/text-white/);
      await dlg.getByRole('button', { name: '取消' }).click();
      await expect(dlg).toHaveCount(0);
    } finally {
      await page.request.delete(`/api/subscriptions/${id}`, { headers });
      await page.request.delete(`/api/portfolios/${code}`, { headers });
    }
  });

  test('重新激活确认按钮：bg-destructive-solid + 白字（防 foreground 压 solid 底复发）', async ({
    page,
  }, testInfo) => {
    const headers = await openAppAndAuth(page);
    const code = isolatedPortfolioCode('S874', testInfo, 'R');
    await createPortfolioViaApi(page, headers, code);
    await activatePortfolioViaApi(page, headers, code);
    await closePortfolioViaApi(page, headers, code);
    await page.goto('/portfolio');
    await page.locator('button[title="重新激活"]').first().click();
    const dlg = page.getByRole('alertdialog').filter({ hasText: '重新激活组合' });
    await expect(dlg).toBeVisible();
    const btn = dlg.getByRole('button', { name: '确认' });
    await expect(btn).toHaveClass(/(?:^|\s)bg-destructive-solid(?:\s|$)/);
    await expect(btn).toHaveClass(/text-white/);
    await dlg.getByRole('button', { name: '取消' }).click();
    await expect(dlg).toHaveCount(0);
  });
});

/**
 * #935 A4 全站普通标题字号归级守卫：共享默认值（CardTitle/DialogTitle）与
 * 非 PageHeader 页标题（dashboard/设置）都不得退回 24/18 旧体系。
 * 金额/品牌专属角色不在此列（24px 金额由 product-detail.spec 的 overview-market-value 钉住，
 * 移动 18px 金额由 cash-flows.spec 既有断言钉住，登录品牌由 theme.spec 颜色断言覆盖）。
 */
test.describe('全站普通标题字号归级（#935 A4）', () => {
  test('首页 h1 20/600/28，「活跃组合」分区标题 16/600/24', async ({ page }) => {
    await page.goto('/dashboard');
    const h1 = page.getByRole('heading', { level: 1, name: '首页' });
    await expect(h1).toBeVisible({ timeout: 15_000 });
    await expect(h1).toHaveCSS('font-size', '20px');
    await expect(h1).toHaveCSS('font-weight', '600');
    await expect(h1).toHaveCSS('line-height', '28px');
    const section = page.getByRole('heading', { name: '活跃组合' });
    await expect(section).toBeVisible();
    await expect(section).toHaveCSS('font-size', '16px');
    await expect(section).toHaveCSS('font-weight', '600');
    await expect(section).toHaveCSS('line-height', '24px');
  });

  test('设置页 h1 20/600/28（桌面 SettingsContent / 移动分组列表同档）', async ({ page }) => {
    await page.goto('/settings');
    const h1 = page.getByRole('heading', { level: 1, name: '设置' });
    await expect(h1).toBeVisible({ timeout: 15_000 });
    await expect(h1).toHaveCSS('font-size', '20px');
    await expect(h1).toHaveCSS('font-weight', '600');
    await expect(h1).toHaveCSS('line-height', '28px');
  });

  test('DialogTitle 归 16/600/24（添加平台弹窗）', async ({ page }) => {
    await page.goto('/platforms');
    await page.getByRole('button', { name: '添加平台' }).click();
    const dlg = page.getByRole('dialog').filter({ hasText: '添加平台' });
    await expect(dlg).toBeVisible({ timeout: 10_000 });
    const title = dlg.getByRole('heading', { name: '添加平台' });
    await expect(title).toHaveCSS('font-size', '16px');
    await expect(title).toHaveCSS('font-weight', '600');
    await expect(title).toHaveCSS('line-height', '24px');
  });
});
