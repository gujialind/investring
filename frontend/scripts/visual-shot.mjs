/**
 * 目检截图（视觉验证脚手架）
 *
 * 用法：node scripts/visual-shot.mjs [--path P]... [--device desktop|mobile]...
 *                                     [--theme light|dark|both] [--scenario NAME]
 *                                     [--out DIR] [--base URL]
 *   --path    要截的页面路径，可重复；默认三个流水列表（见 DEFAULT_PATHS）
 *   --device  可重复；默认双端都截
 *   --theme   light|dark|both，默认 light（#872 PR2）；dark 经 colorScheme +
 *             addInitScript 写 localStorage.theme 注入偏好，文件名加 -dark 后缀
 *   --scenario  打开态浮层取证（#872 PR2，SPEC §9）：
 *             snapshot-delete-confirm = 快照删除确认 AlertDialog；
 *             trade-date-range = 交易日期区间 Popover（移动端先展开折叠筛选面板）；
 *             investor-reset-password = 投资人管理页重置密码 Dialog（#893，只开不提交，
 *             填短密码截校验 Alert 态）；
 *             snapshot-catchup-alert = 快照停更提示态（#906，API 造隔离组合把最新快照
 *             停在 4 个交易日前，详情页截 trailing 缺口 Alert；非浮层，close 为 no-op；
 *             #998 分流后隔离组合默认关闭自动快照，故截到的是中性分支，destructive
 *             分支形态自 #906 未变）；
 *             portfolio-breadcrumb-long-name = 组合子页长名称面包屑（#943 S1，仅改写
 *             当前页面的组合查询响应，不写库、不生成/重算快照）；
 *             info-tip = 说明浮层取证（#943 S2，未传 --path 时默认组合详情，也可指定
 *             产品/平台产品/快照/绩效说明所在页面）；
 *             portfolio-back-to-top = 移动组合详情页内操作区与三屏回顶（#937，
 *             先截页首，再仅移动端在正文后注入长页空白并滚到阈值截回顶态）；
 *             mobile-filter-draft = 移动流水筛选草稿 sheet 打开态（#944 Phase 8.2）；
 *             cash-flow-status = 现金流水普通已生效/未生效状态（#965，API 造隔离组合）；
 *             task-status-card = 首页任务状态卡（#998，读侧 route mock 造成功/失败长摘要
 *             与混合自动快照范围；统一截 /dashboard）
 *             nav-exception-todo = 取价例外待办（#1198 PR2，读侧 route mock 造三条不同证据
 *             形态；缺省 /dashboard，可用 --path 指定设置页日志：桌面 /settings?tab=logs、
 *             移动 /m/settings/logs——两端设置路径不同，须分两次跑）
 *   --out     输出目录，默认创建独立临时目录
 *   --base    前端地址，默认 http://localhost:3000（调用方须先启动服务）
 * 每个 --path 每张图出两张：整页 fullPage 与 table 元素裁剪（-table.png 后缀）；
 * --scenario 时改出打开态整页图（overlay-<scenario>-<device>[-dark].png）。
 * portfolio-back-to-top 特例：桌面出页首视图，移动出页首 + 三屏阈值两张视口图。
 * /login 特例：无认证 context 截（其余页复用 auth.json）。
 *
 * 与 playwright.config.ts 同口径：desktop = Desktop Chrome(1280x720)，
 * mobile = iPhone 13(webkit)，UA 驱动 src/proxy.ts 的 /m 重定向，
 * 故同一个 --path 双端通用。认证状态仅保存在本次输出目录。
 *
 * 通常由 scripts/visual-verify.sh 调用（那个脚本负责起后端与 standalone 前端）。
 * 直跑要求 Node ≥ 24（动态 import e2e/helpers.ts 依赖原生类型剥离，启动期有版本守卫）。
 * 造数与红线见 frontend/AGENTS.md §5「目检」。
 */
import { existsSync, mkdirSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { chromium, webkit, devices } from '@playwright/test';

// helpers.ts 为 TypeScript：依赖 Node 原生类型剥离（22.18+/23.6+ 默认开启，本仓
// .nvmrc=24）。守卫必须先于 helpers 加载生效，故用动态 import（静态 import 提升会
// 让旧 Node 在守卫前就抛 ERR_UNKNOWN_FILE_EXTENSION）；提前给可操作诊断（ocr r4）。
if (Number(process.versions.node.split('.')[0]) < 24) {
  console.error('visual-shot 需 Node ≥ 24（原生类型剥离加载 e2e/helpers.ts）；请先 nvm use');
  process.exit(2);
}
// 停更夹具造数与认证头与 E2E 共用 helpers 单点（ocr r3/r4 防漂移）
const { authHeaders, BREADCRUMB_LONG_NAME, E2E_ACTIVE, nearestTradingDay, portfolioPath, staleBaselineDates, seedStaleBaseline, toISODate } = await import('../e2e/helpers.ts');
const { BACK_TO_TOP_VISIBILITY_MULTIPLIER } = await import('../src/components/mobile/backToTopConfig.ts');

const DEVICES = {
  desktop: { descriptor: devices['Desktop Chrome'], launch: () => chromium.launch() },
  mobile: { descriptor: devices['iPhone 13'], launch: () => webkit.launch() },
};
// 种子契约组合（见 frontend/e2e/AGENTS.md §1）：E2E_ACTIVE 有已确认交易/申赎，表格里有行
const BREADCRUMB_SCENARIO_PATH = portfolioPath(E2E_ACTIVE, 'trades');
const BREADCRUMB_FIXTURE_CODE = E2E_ACTIVE;
const DEFAULT_PATHS = [
  portfolioPath(E2E_ACTIVE, 'trades'),
  portfolioPath(E2E_ACTIVE, 'subscriptions'),
  portfolioPath(E2E_ACTIVE, 'share-change-events'),
];
const SCENARIOS = ['snapshot-delete-confirm', 'trade-date-range', 'investor-reset-password', 'snapshot-catchup-alert', 'portfolio-breadcrumb-long-name', 'info-tip', 'portfolio-back-to-top', 'mobile-filter-draft', 'cash-flow-status', 'ledger-portfolio', 'task-status-card', 'nav-exception-todo', 'carry-forward-mark'];
// 停更态目检夹具组合 code（scenario 造数与默认路径单点持有，防漂移，L2 r2）
const CATCHUP_FIXTURE_CODE = 'VIS906STALE';
const INFO_TIP_DEFAULT_PATH = portfolioPath(E2E_ACTIVE);
const BACK_TO_TOP_DEFAULT_PATH = portfolioPath(E2E_ACTIVE);
const FILTER_DRAFT_DEFAULT_PATH = portfolioPath(E2E_ACTIVE, 'trades');
const CASH_FLOW_STATUS_FIXTURE_CODE = 'VIS965CASH';
const CASH_FLOW_STATUS_PATH = portfolioPath(CASH_FLOW_STATUS_FIXTURE_CODE, 'cash-flows');
const LEDGER_FIXTURE_CODE = 'VIS1086';
// 台账目检夹具契约（与 ledger-portfolio 场景造数一致）：3 个估值日 × 2 平台 = 6 行市值、本金 3 笔。
const LEDGER_FIXTURE_ENTRIES = 6;
const LEDGER_FIXTURE_FLOWS = 3;

/** --path 可带查询串，故一律按 URL 解析；相对路径以占位 base 补全 */
function parseUrl(path) {
  return new URL(path, 'http://localhost');
}

function isProductDetailPath(pathname) {
  return pathname.includes('/product/') || (pathname.includes('/platforms/') && pathname.includes('/products/'));
}

function infoTipLabelForPath(path) {
  const url = parseUrl(path);
  if (url.hash) return null;
  const { pathname } = url;
  const isProductDetail = isProductDetailPath(pathname);
  if (url.search) {
    const keys = [...url.searchParams.keys()];
    if (!isProductDetail || keys.length !== 1 || keys[0] !== 'market') return null;
  }
  if (pathname.endsWith('/snapshots')) return '查看自动生成快照说明';
  if (isProductDetail) return '查看累计收益说明';
  if (pathname === INFO_TIP_DEFAULT_PATH || pathname === `/m${INFO_TIP_DEFAULT_PATH}`) {
    // 与 PerformanceMetrics 的 label="MWR 年化" + `查看${label}说明` 组合保持一致。
    return '查看MWR 年化说明';
  }
  return null;
}

const opts = {
  base: 'http://localhost:3000',
  out: null,
  paths: [],
  devices: [],
  theme: 'light',
  scenario: null,
};
const argv = process.argv.slice(2);
let pathsExplicit = false;
for (let i = 0; i < argv.length; i++) {
  const a = argv[i];
  const next = () => {
    const v = argv[++i];
    if (!v) {
      console.error(`${a} 缺少取值`);
      process.exit(2);
    }
    return v;
  };
  if (a === '--base') opts.base = next();
  else if (a === '--out') opts.out = next();
  else if (a === '--path') { opts.paths.push(next()); pathsExplicit = true; }
  else if (a === '--device') opts.devices.push(next());
  else if (a === '--theme') opts.theme = next();
  else if (a === '--scenario') opts.scenario = next();
  else {
    console.error(`未知参数：${a}\n可用：--path（可重复） --device desktop|mobile（可重复） --theme light|dark|both --scenario ${SCENARIOS.join('|')} --out --base`);
    process.exit(2);
  }
}
if (!['light', 'dark', 'both'].includes(opts.theme)) {
  console.error(`未知 theme：${opts.theme}（可用 light|dark|both）`);
  process.exit(2);
}
if (opts.scenario && !SCENARIOS.includes(opts.scenario)) {
  console.error(`未知 scenario：${opts.scenario}（可用 ${SCENARIOS.join('|')}）`);
  process.exit(2);
}
if (opts.paths.length === 0) opts.paths = DEFAULT_PATHS;
// 页面态 scenario 自行导航到夹具组合、忽略调用方 path：无条件收敛为单一路径，
// 避免多 path 产出同名异slug 的重复截图（L2 r1/r2）；显式 --path 给警告不静默
if (opts.scenario === 'snapshot-catchup-alert') {
  if (pathsExplicit) {
    console.warn(`⚠ scenario snapshot-catchup-alert 忽略 --path，统一截 /portfolio/${CATCHUP_FIXTURE_CODE}`);
  }
  opts.paths = [`/portfolio/${CATCHUP_FIXTURE_CODE}`];
}
if (opts.scenario === 'task-status-card') {
  if (pathsExplicit) console.warn('⚠ scenario task-status-card 忽略 --path，统一截 /dashboard');
  opts.paths = ['/dashboard'];
}
if (opts.scenario === 'nav-exception-todo' && !pathsExplicit) {
  opts.paths = ['/dashboard'];
}
if (opts.scenario === 'carry-forward-mark' && !pathsExplicit) {
  opts.paths = [portfolioPath(E2E_ACTIVE, 'positions')];
}
if (opts.scenario === 'ledger-portfolio') {
  if (pathsExplicit) console.warn(`scenario ledger-portfolio 忽略 --path，统一截 ${portfolioPath(LEDGER_FIXTURE_CODE)}`);
  opts.paths = [portfolioPath(LEDGER_FIXTURE_CODE)];
}
if (opts.scenario === 'cash-flow-status') {
  if (pathsExplicit) {
    console.warn(`scenario cash-flow-status 忽略 --path，统一截 ${CASH_FLOW_STATUS_PATH}`);
  }
  opts.paths = [CASH_FLOW_STATUS_PATH];
}
if (opts.scenario === 'portfolio-breadcrumb-long-name') {
  if (pathsExplicit) {
    console.warn(`⚠ scenario portfolio-breadcrumb-long-name 忽略 --path，统一截 ${BREADCRUMB_SCENARIO_PATH}`);
  }
  opts.paths = [BREADCRUMB_SCENARIO_PATH];
}
if (opts.scenario === 'info-tip') {
  if (!pathsExplicit) opts.paths = [INFO_TIP_DEFAULT_PATH];
  for (const path of opts.paths) {
    if (!infoTipLabelForPath(path)) {
      console.error(`info-tip 场景不支持路径: ${path}；可用：种子组合详情（${INFO_TIP_DEFAULT_PATH}）、产品/平台产品详情（仅允许 ?market= 查询参数）、快照页；不支持 hash 及其他查询参数`);
      process.exit(2);
    }
  }
}
if (opts.scenario === 'portfolio-back-to-top' && !pathsExplicit) {
  opts.paths = [BACK_TO_TOP_DEFAULT_PATH];
}
if (opts.scenario === 'portfolio-back-to-top') {
  const invalidPath = opts.paths.find((path) =>
    !/^\/(?:m\/)?portfolio\/[^/]+\/?$/.test(parseUrl(path).pathname),
  );
  if (invalidPath) {
    console.error(`portfolio-back-to-top 仅支持组合详情路径: ${invalidPath}`);
    process.exit(2);
  }
}
if (opts.scenario === 'mobile-filter-draft' && !pathsExplicit) {
  opts.paths = [FILTER_DRAFT_DEFAULT_PATH];
}
if (opts.scenario === 'mobile-filter-draft') {
  const invalidPath = opts.paths.find((path) =>
    !/^\/(?:m\/)?portfolio\/[^/]+\/(?:trades|subscriptions|share-change-events|snapshots|cash-flows)\/?$/.test(parseUrl(path).pathname),
  );
  if (invalidPath) {
    console.error(`mobile-filter-draft 仅支持流水筛选路径: ${invalidPath}`);
    process.exit(2);
  }
}
const shotSlugs = new Set();
for (const path of opts.paths) {
  const slug = shotSlug(path);
  if (shotSlugs.has(slug)) {
    console.error(`截图文件名冲突: ${path}（slug ${slug}）；请改用可区分的路径`);
    process.exit(2);
  }
  shotSlugs.add(slug);
}
if (opts.devices.length === 0) opts.devices = Object.keys(DEVICES);
for (const d of opts.devices) {
  if (!(d in DEVICES)) {
    console.error(`未知 device：${d}（可用 ${Object.keys(DEVICES).join(' | ')}）`);
    process.exit(2);
  }
}
if (opts.scenario === 'mobile-filter-draft') {
  if (!opts.devices.includes('mobile')) {
    console.error('mobile-filter-draft 仅支持 mobile device');
    process.exit(2);
  }
  if (opts.devices.includes('desktop')) {
    console.warn('⚠ mobile-filter-draft 忽略 desktop，仅生成移动端截图');
  }
  opts.devices = ['mobile'];
}
const THEMES = opts.theme === 'both' ? ['light', 'dark'] : [opts.theme];
opts.out ??= mkdtempSync(join(tmpdir(), 'investring-visual-'));
mkdirSync(opts.out, { recursive: true });
const AUTH_FILE = resolve(opts.out, 'auth.json');

async function ensureLoggedIn(page, context) {
  await page.goto('/dashboard', { waitUntil: 'domcontentloaded' });
  if (!new URL(page.url()).pathname.includes('login')) return;

  // hydration 前 fill 的值会被 controlled input 重渲染清空，导致静默登录失败
  await page.waitForFunction(() => {
    const form = document.querySelector('form');
    return form && Object.keys(form).some((k) => k.startsWith('__reactProps'));
  });
  await page.getByLabel('用户名').fill('ADMIN');
  await page.getByLabel('密码').fill('admin@2026');
  await page.getByRole('button', { name: '登录' }).click();
  await page.waitForURL(/\/(m\/)?dashboard/, { timeout: 15_000, waitUntil: 'domcontentloaded' });
  await context.storageState({ path: AUTH_FILE });
  console.log(`✔ 登录态已失效，重新登录并写入 ${AUTH_FILE}`);
}

function shotSlug(path) {
  const url = parseUrl(path);
  const base = url.pathname.split('/').filter(Boolean).slice(-2).join('-') || 'root';
  const market = url.searchParams.get('market');
  const safeMarket = market ? market.replace(/[^A-Za-z0-9_-]/g, '_') : '';
  return safeMarket ? `${base}-${safeMarket}` : base;
}

function shotName(path, device, theme) {
  const slug = shotSlug(path);
  const suffix = theme === 'dark' ? '-dark' : '';
  return `${slug}-${device}${suffix}.png`;
}

async function openMobileFilterTrigger(page) {
  const trigger = page.getByRole('button', { name: /^筛选/ });
  await trigger.waitFor({ state: 'visible', timeout: 15_000 });
  await trigger.click();
}

/** 打开态浮层取证：交互同步点沿用 e2e/helpers 的 popper 挂载/卸载语义（不裸 waitFor） */
async function runScenario(page, scenario, device) {
  if (scenario === 'ledger-portfolio') {
    const headers = await authHeaders(page);
    const code = LEDGER_FIXTURE_CODE;
    const create = await page.request.post('/api/portfolios', {
      headers, data: { code, name: '台账收益目检示例', kind: 'ledger', owner_investor_code: 'ADMIN' },
    });
    if (create.ok()) {
      const activate = await page.request.post(`/api/portfolios/${code}/activate`, { headers });
      if (!activate.ok()) throw new Error(`台账目检激活失败: ${activate.status()} ${await activate.text()}`);
      const isoDate = (daysAgo) => {
        const value = new Date();
        value.setDate(value.getDate() - daysAgo);
        return toISODate(value);
      };
      for (const [daysAgo, marketValue, amount] of [[28, 10000, 10000], [14, 10500, 200], [0, 10800, 0]]) {
        const entries = [
          { platform_code: 'HBZQ', market_value: marketValue, asset_kind: 'non_cash' },
          { platform_code: 'TTJJ', market_value: 1000, asset_kind: 'cash' },
        ];
        const flows = amount ? [{ platform_code: 'HBZQ', direction: 'inflow', amount }] : [];
        if (daysAgo === 28) flows.push({ platform_code: 'TTJJ', direction: 'inflow', amount: 1000 });
        const update = await page.request.post(`/api/portfolios/${code}/ledger/updates`, {
          headers, data: { value_date: isoDate(daysAgo), entries, flows },
        });
        if (!update.ok()) throw new Error(`台账目检批量更新失败: ${update.status()} ${await update.text()}`);
      }
    } else {
      const body = await create.text();
      let errCode = null;
      try { errCode = JSON.parse(body)?.detail?.error ?? null; } catch { /* 非 JSON 一律响亮失败 */ }
      if (!(create.status() === 400 && errCode === 'ALREADY_EXISTS')) {
        throw new Error(`台账目检建组合失败: ${create.status()} ${body}`);
      }
      // 复用旧夹具前复核落库完整性：前一次半途失败的运行会退化成 locator 超时，掩盖真实后端错误。
      const detail = await page.request.get(`/api/portfolios/${code}`, { headers });
      const seededEntries = await page.request.get(`/api/portfolios/${code}/ledger/entries`, { headers });
      const seededFlows = await page.request.get(`/api/portfolios/${code}/ledger/flows`, { headers });
      const status = detail.ok() ? (await detail.json())?.status : `HTTP ${detail.status()}`;
      const entryCount = seededEntries.ok() ? (await seededEntries.json()).length : -1;
      const flowCount = seededFlows.ok() ? (await seededFlows.json()).length : -1;
      if (status !== 'active' || entryCount !== LEDGER_FIXTURE_ENTRIES || flowCount !== LEDGER_FIXTURE_FLOWS) {
        throw new Error(
          `台账目检夹具 ${code} 不完整（status=${status}，市值 ${entryCount}/${LEDGER_FIXTURE_ENTRIES} 行，`
          + `本金 ${flowCount}/${LEDGER_FIXTURE_FLOWS} 笔）：请删除该组合或换独占库后重跑`,
        );
      }
    }
    await page.goto(portfolioPath(code), { waitUntil: 'domcontentloaded' });
    await page.locator('[data-testid^="ledger-entry-row-"]').first().waitFor({ state: 'visible', timeout: 15_000 });
    await page.getByText('MWR 年化', { exact: true }).waitFor({ state: 'visible', timeout: 15_000 });
    return { close: async () => {} };
  }
  if (scenario === 'mobile-filter-draft') {
    await openMobileFilterTrigger(page);
    const sheet = page.getByRole('dialog', { name: '筛选' });
    await sheet.waitFor({ state: 'visible', timeout: 15_000 });
    return { close: async () => {
      await page.keyboard.press('Escape');
      await sheet.waitFor({ state: 'hidden', timeout: 15_000 });
    } };
  }
  if (scenario === 'cash-flow-status') {
    const headers = await authHeaders(page);
    const code = CASH_FLOW_STATUS_FIXTURE_CODE;
    const create = await page.request.post('/api/portfolios', {
      headers, data: { code, name: '目检现金流水状态夹具' },
    });
    if (!create.ok()) {
      const body = await create.text();
      let errCode = null;
      try { errCode = JSON.parse(body)?.detail?.error ?? null; } catch { /* 非 JSON 一律响亮失败 */ }
      if (!(create.status() === 400 && errCode === 'ALREADY_EXISTS')) {
        throw new Error(`目检夹具建组合失败: ${create.status()} ${body}`);
      }
    } else {
      const { applyDate, latest } = await staleBaselineDates(page, headers);
      await seedStaleBaseline(page, headers, code, applyDate, latest);
      const transferDate = await nearestTradingDay(page, headers);
      const transfer = await page.request.post(`/api/portfolios/${code}/cash-transfer`, {
        headers,
        data: {
          from_platform: 'HBZQ',
          to_platform: 'TTJJ',
          amount: 5000,
          transfer_date: transferDate,
          cross_day: true,
        },
      });
      if (!transfer.ok()) {
        throw new Error(`目检夹具造跨天转移失败: ${transfer.status()} ${await transfer.text()}`);
      }
    }
    await page.goto(CASH_FLOW_STATUS_PATH, { waitUntil: 'domcontentloaded' });
    await page.getByTestId('cash-flow-row')
      .filter({ hasText: '申购 · 注资入账' })
      .filter({ hasText: '已入账' })
      .waitFor({ state: 'visible', timeout: 15_000 });
    await page.getByTestId('cash-flow-row')
      .filter({ hasText: '平台间转移' })
      .filter({ hasText: '待到账' })
      .waitFor({ state: 'visible', timeout: 15_000 });
    return { close: async () => {} };
  }
  if (scenario === 'info-tip') {
    const label = infoTipLabelForPath(page.url());
    if (!label) throw new Error(`info-tip 场景不支持路径: ${page.url()}`);
    const trigger = page.getByRole('button', { name: label });
    if (device === 'desktop') await trigger.hover();
    else await trigger.tap();
    const content = page.getByTestId('info-tip-content');
    await content.waitFor({ state: 'visible', timeout: 15_000 });
    return { close: async () => {
      await page.keyboard.press('Escape');
      await content.waitFor({ state: 'hidden', timeout: 15_000 });
    } };
  }
  if (scenario === 'portfolio-breadcrumb-long-name') {
    const portfolioApi = new RegExp(`/api/portfolios/${BREADCRUMB_FIXTURE_CODE}$`);
    const headers = await authHeaders(page);
    const response = await page.request.get(`/api/portfolios/${BREADCRUMB_FIXTURE_CODE}`, { headers });
    if (!response.ok()) {
      throw new Error(`目检夹具组合读取失败: ${response.status()} ${await response.text()}`);
    }
    const body = await response.json();
    await page.route(portfolioApi, async (route) => {
      if (route.request().method() !== 'GET') return route.fallback();
      await route.fulfill({ json: { ...body, name: BREADCRUMB_LONG_NAME } });
    });
    await page.goto(BREADCRUMB_SCENARIO_PATH, { waitUntil: 'domcontentloaded' });
    const crumb = page.getByRole('link', { name: '返回组合详情' });
    await crumb.waitFor({ state: 'visible', timeout: 15_000 });
    const text = await crumb.textContent();
    if (text !== BREADCRUMB_LONG_NAME) {
      throw new Error(`目检夹具面包屑名称不完整: ${text}`);
    }
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    if (overflow > 1) throw new Error(`目检夹具长名称横向溢出: ${overflow}px`);
    return { close: async () => {} };
  }
  if (scenario === 'snapshot-catchup-alert') {
    // #906：API 造隔离组合（申购+确认+generate，纯 CASH 无需行情），最新快照停在
    // today 前第 4 个开市日 → trailing 缺口确定性非空（与 E2E setupStalePortfolio 同形）。
    // 目检库按运行独占新建，固定 code 不撞；同一运行内第二端/第二主题复用已造组合，
    // 复用与否都以 status 的 trailing 缺口非空为准（L2 r1：任何非 OK create 都当
    // 「已存在」会把真实后端错误掩成 15s 定位超时）。
    const headers = await authHeaders(page);
    const code = CATCHUP_FIXTURE_CODE;
    const okJson = async (resp, what) => {
      if (!resp.ok()) throw new Error(`目检夹具${what}失败: ${resp.status()} ${await resp.text()}`);
      return resp.json();
    };
    const create = await page.request.post('/api/portfolios', {
      headers, data: { code, name: '目检停更夹具' },
    });
    if (!create.ok()) {
      // 仅容忍结构化「已存在」（400 + detail.error=ALREADY_EXISTS，同运行第二端/
      // 第二主题复用）；其余带响应体响亮失败，不掩真实后端错误（L2 r2/r3）
      const body = await create.text();
      let errCode = null;
      try { errCode = JSON.parse(body)?.detail?.error ?? null; } catch { /* 非 JSON 一律响亮失败 */ }
      if (!(create.status() === 400 && errCode === 'ALREADY_EXISTS')) {
        throw new Error(`目检夹具建组合失败: ${create.status()} ${body}`);
      }
    } else {
      const { applyDate, latest } = await staleBaselineDates(page, headers);
      await seedStaleBaseline(page, headers, code, applyDate, latest);
    }
    const status = await okJson(
      await page.request.get(`/api/snapshots/portfolios/${code}/status`, { headers }),
      'status 查询',
    );
    if (!(status.catchup_pending_dates ?? []).length) {
      throw new Error(`目检夹具 ${code} trailing 缺口为空（create=${create.status()}），不可取证停更态`);
    }
    await page.goto(`/portfolio/${code}`, { waitUntil: 'domcontentloaded' });
    await page.getByRole('heading', { level: 1 }).first().waitFor({ state: 'visible', timeout: 15_000 });
    await page.getByTestId('snapshot-catchup-alert').waitFor({ state: 'visible', timeout: 15_000 });
    return { close: async () => {} }; // 页面态而非浮层，无需收口
  }
  if (scenario === 'task-status-card') {
    // #998：任务执行记录只能由真实任务跑出来，读侧用 route mock 造「成功 + 失败长摘要」
    // 与混合自动快照范围，供双端/双主题目检卡片排版（徽章配色、截断、换行、展开入口）。
    const longError = '净值源返回空值'.repeat(20);
    const executions = {
      nav_sync: {
        id: 1, task_code: 'nav_sync', trigger_type: 'scheduled', status: 'success',
        started_at: '2026-12-27T07:00:00', finished_at: '2026-12-27T07:02:00',
        duration_ms: 12345, records_total: 128, records_success: 128, records_failed: 0,
        created_at: '2026-12-27T07:00:00',
      },
      snapshot_generate: {
        id: 2, task_code: 'snapshot_generate', trigger_type: 'scheduled', status: 'failed',
        started_at: '2026-12-27T07:30:00', finished_at: '2026-12-27T07:31:00',
        duration_ms: 61200, records_total: 12, records_success: 9, records_failed: 3,
        error_message: `${longError} | 第二段不展示\n第三行不展示`,
        error_stack: 'Traceback (most recent call last): 不该上屏',
        created_at: '2026-12-27T07:30:00',
      },
    };
    await page.route(
      (url) => url.pathname === '/api/system/tasks/executions' && url.searchParams.get('page_size') === '1',
      (route) => {
        const item = executions[new URL(route.request().url()).searchParams.get('task_code')];
        return route.fulfill({
          json: { items: item ? [item] : [], total: item ? 1 : 0, page: 1, page_size: 1, total_pages: 1 },
        });
      },
    );
    await page.route(
      (url) => url.pathname === '/api/portfolios' && url.searchParams.get('status') === 'active',
      (route) => route.fulfill({
        json: {
          items: [
            { code: 'VIS998A', name: '目检组合 A', status: 'active', kind: 'nav', auto_snapshot_enabled: true },
            { code: 'VIS998B', name: '目检组合 B', status: 'active', kind: 'nav', auto_snapshot_enabled: false },
          ],
          total: 2, page: 1, page_size: 100, total_pages: 1,
        },
      }),
    );
    // 主循环已先按 --path 导航过 /dashboard（此时还没装 mock），装好后重进一次
    await page.goto('/dashboard', { waitUntil: 'domcontentloaded' });
    await page.getByTestId('task-status-card').waitFor({ state: 'visible', timeout: 15_000 });
    await page.getByTestId('task-status-error').first().waitFor({ state: 'visible', timeout: 15_000 });
    return { close: async () => {} }; // 页面态而非浮层，无需收口
  }
  if (scenario === 'nav-exception-todo') {
    // #1198 PR2：候选只能由快照任务编排层与显式 discover 产生，读侧用 route mock 造三条
    // 证据形态——完整证据 / 无前置净值且回看窗未覆盖 / 上游复查失败——供双端目检排版、
    // 换行与长产品码挤压（面板只在有候选时渲染，故必须 mock 才有东西可看）。
    const candidates = [
      {
        id: 1, product_code: '007204.OF', market: 'CN_OTC', price_date: '2026-12-25',
        treatment: 'carry_forward', status: 'candidate', source: 'auto',
        reason: null, source_ref: null, created_by: 'SYSTEM',
        evidence: {
          portfolio_code: 'PORT005', target_date: '2026-12-28', nav_rule: 'T-1',
          reason: 'no_exception',
          prior_price_date: '2026-12-24', prior_unit_price: 1.063,
          next_price_date: '2026-12-28', next_unit_price: 1.0632, has_later_nav: true,
          sync_window_start: '2026-12-10', sync_lookback_covered: true, upstream_recheck: null,
        },
      },
      {
        id: 2, product_code: '004419.OF', market: 'CN_OTC', price_date: '2026-12-25',
        treatment: 'carry_forward', status: 'candidate', source: 'auto',
        reason: null, source_ref: null, created_by: 'SYSTEM',
        evidence: {
          portfolio_code: 'PORT005', target_date: '2026-12-28', nav_rule: 'T-1',
          reason: 'no_exception',
          prior_price_date: null, prior_unit_price: null,
          next_price_date: null, next_unit_price: null, has_later_nav: false,
          sync_window_start: '2026-12-29', sync_lookback_covered: false, upstream_recheck: null,
        },
      },
      {
        id: 3, product_code: 'LONGCODE_0123456789.OF', market: 'HK_MUTUAL', price_date: '2026-12-25',
        treatment: 'carry_forward', status: 'candidate', source: 'auto',
        reason: null, source_ref: null, created_by: 'SYSTEM',
        evidence: {
          portfolio_code: 'PORT005', target_date: '2026-12-28', nav_rule: 'T-1',
          reason: 'no_exception',
          prior_price_date: '2026-12-23', prior_unit_price: 1.1535,
          next_price_date: '2026-12-29', next_unit_price: 1.1540, has_later_nav: true,
          sync_window_start: '2026-12-08', sync_lookback_covered: true,
          upstream_recheck: {
            checked: false, has_nav: null, data_source: 'tushare', error: 'auth_error',
          },
        },
      },
    ];
    await page.route(
      (url) => url.pathname === '/api/nav-exceptions',
      (route) => route.fulfill({
        json: { items: candidates, total: candidates.length, page: 1, page_size: 100 },
      }),
    );
    // 主循环已先按 --path 导航过（此时还没装 mock），装好后重进一次
    await page.goto(page.url(), { waitUntil: 'domcontentloaded' });
    await page.getByTestId('nav-exception-todo').waitFor({ state: 'visible', timeout: 15_000 });
    await page.getByTestId('nav-exception-candidate').first().waitFor({ state: 'visible', timeout: 15_000 });
    return { close: async () => {} }; // 页面态而非浮层，无需收口
  }
  if (scenario === 'carry-forward-mark') {
    // #1198 PR3：沿用标记只在 carried_forward 为真的持仓行渲染，种子组合没有这类行，
    // 故用 route mock 造两行——一行沿用、一行正常——供双端目检标记排版与窄列挤压。
    const rows = [
      {
        id: 1, portfolio_code: E2E_ACTIVE, product_code: '007204.OF', display_code: '007204',
        product_name: '银华美元债精选债券(QDII)A', market: 'CN_OTC', platform_code: 'PLAT_A',
        shares: 10000, cost_price: 1.05, unit_price: 1.063, market_value: 10630,
        profit_loss: 130, profit_loss_percent: 1.24, snapshot_date: '2026-12-28',
        carried_forward: true, actual_price_date: '2026-12-24',
      },
      {
        id: 2, portfolio_code: E2E_ACTIVE, product_code: '004419.OF', display_code: '004419',
        product_name: '汇添富美元债', market: 'CN_OTC', platform_code: 'PLAT_A',
        shares: 8000, cost_price: 1.0, unit_price: 1.0151, market_value: 8120.8,
        profit_loss: 120.8, profit_loss_percent: 1.51, snapshot_date: '2026-12-28',
        carried_forward: false, actual_price_date: null,
      },
    ];
    await page.route(
      (url) => url.pathname === '/api/positions',
      (route) => route.fulfill({
        json: { items: rows, total: rows.length, page: 1, page_size: 20 },
      }),
    );
    // 主循环已先按 --path 导航过（此时还没装 mock），装好后重进一次
    await page.goto(page.url(), { waitUntil: 'domcontentloaded' });
    await page.getByTestId('carry-forward-mark').first().waitFor({ state: 'visible', timeout: 15_000 });
    return { close: async () => {} }; // 页面态而非浮层，无需收口
  }
  if (scenario === 'investor-reset-password') {
    // 本人（ADMIN）行无此按钮，first() 命中的是首个他人行；只开不提交，取消收口。
    // 填短密码触发校验 Alert 取证（#893 L2 S1：inline Alert 形态；校验拦截不发请求）
    await page.locator('button[title="重置密码"]').first().click();
    const dlg = page.getByRole('dialog').filter({ hasText: '重置密码' });
    await dlg.waitFor();
    await dlg.getByLabel('新密码', { exact: true }).fill('abc');
    await dlg.getByLabel('确认新密码').fill('abc');
    await dlg.getByRole('button', { name: '重置密码' }).click();
    await dlg.getByTestId('reset-password-validation-alert').waitFor();
    return { close: async () => {
      await dlg.getByRole('button', { name: '取消' }).click();
      await dlg.waitFor({ state: 'hidden' });
    } };
  }
  if (scenario === 'snapshot-delete-confirm') {
    await page.locator('button[title="删除"]').first().click();
    const dlg = page.getByRole('alertdialog').filter({ hasText: '删除快照' });
    await dlg.waitFor();
    return { close: async () => {
      await dlg.getByRole('button', { name: '取消' }).click();
      await dlg.waitFor({ state: 'hidden' });
    } };
  }
  // trade-date-range：移动端先展开折叠筛选面板（helpers.openFilterPanelIfMobile 同形态：
  // waitFor visible 再 click，避免 count() 竞态跳过展开）
  if (device === 'mobile') {
    await openMobileFilterTrigger(page);
  }
  await page.locator('button[title="确认日期"]').click();
  const popper = page.locator('[data-radix-popper-content-wrapper]');
  await popper.waitFor();
  return { close: async () => {
    await page.keyboard.press('Escape');
    await popper.waitFor({ state: 'hidden' });
  } };
}

/** 回顶场景仅移动端：在正文后注入视口相关空白并滚到三屏阈值，交给调用方截图（桌面只截页首） */
async function scrollToBackToTopThreshold(page) {
  // 空白放在正文后，保持页头真实吸顶状态；阈值与组件共用同一契约。
  const spacerHeight = await page.evaluate(
    (multiplier) => (multiplier + 1) * window.innerHeight,
    BACK_TO_TOP_VISIBILITY_MULTIPLIER,
  );
  await page.addStyleTag({ content: `main::after { content: ""; display: block; height: ${spacerHeight}px; }` });
  const targetScroll = await page.evaluate(
    (multiplier) => multiplier * window.innerHeight + 1,
    BACK_TO_TOP_VISIBILITY_MULTIPLIER,
  );
  await page.evaluate((target) => window.scrollTo(0, target), targetScroll);
  await page.getByTestId('page-header').getByRole('navigation', { name: '面包屑' }).waitFor({ state: 'hidden' });
  // 页头折叠改变文档高度；等提交后重新定位，抵消浏览器滚动锚点补偿。
  await page.evaluate((target) => window.scrollTo(0, target), targetScroll);
  const button = page.getByRole('button', { name: '回到顶部', exact: true });
  await button.waitFor({ state: 'visible', timeout: 15_000 });
  const thresholdGeometry = await page.evaluate((target) => ({
    actual: window.scrollY,
    target,
    max: document.documentElement.scrollHeight - window.innerHeight,
  }), targetScroll);
  if (Math.abs(thresholdGeometry.actual - thresholdGeometry.target) > 1) {
    throw new Error(`回顶目检未落在 ${BACK_TO_TOP_VISIBILITY_MULTIPLIER} 屏阈值：实际 ${thresholdGeometry.actual}px，目标 ${thresholdGeometry.target}px，最大滚动 ${thresholdGeometry.max}px`);
  }
}

const written = [];
for (const device of opts.devices) {
  const { descriptor, launch } = DEVICES[device];
  const browser = await launch();
  for (const theme of THEMES) {
    const context = await browser.newContext({
      ...descriptor,
      baseURL: opts.base,
      colorScheme: theme,
      storageState: existsSync(AUTH_FILE) ? AUTH_FILE : undefined,
    });
    // next-themes 存裸字符串；addInitScript 每次导航前注入，覆盖 storageState 携带的偏好
    await context.addInitScript((t) => localStorage.setItem('theme', t), theme);
    const probe = await context.newPage();
    await ensureLoggedIn(probe, context);
    await probe.close();

    for (const path of opts.paths) {
      // /login 特例：无认证 context（登录页本身不需要登录态）
      const loginOnly = path === '/login' || path === '/m/login';
      const ctx = loginOnly
        ? await browser.newContext({ ...descriptor, baseURL: opts.base, colorScheme: theme })
        : context;
      if (loginOnly) await ctx.addInitScript((t) => localStorage.setItem('theme', t), theme);
      const page = await ctx.newPage();
      await page.goto(path, { waitUntil: 'domcontentloaded' });
      if (opts.scenario === 'portfolio-back-to-top') {
        await page.getByTestId('page-header').waitFor({ state: 'visible', timeout: 15_000 });
        const allocationHeading = page.getByRole('heading', { name: '资产分布', exact: true });
        if (await allocationHeading.count()) {
          const sectors = page.locator('path.recharts-sector').first();
          // ResponsiveContainer 挂载晚于页头；空持仓与有数据都视为就绪，避免截到空图容器。
          await sectors.or(page.getByText('暂无持仓数据', { exact: true }))
            .waitFor({ state: 'visible', timeout: 15_000 });
          if (await sectors.count()) {
            // Recharts 默认饼图入场约 1.5s，sector 出现不代表动画完成。
            await page.waitForTimeout(1600);
          }
        }
        const top = resolve(opts.out, `portfolio-back-to-top-top-${shotName(path, device, theme)}`);
        await page.screenshot({ path: top, fullPage: false });
        written.push(top);
        if (device === 'mobile') {
          await scrollToBackToTopThreshold(page);
          const overlay = resolve(opts.out, `overlay-portfolio-back-to-top-${shotName(path, device, theme)}`);
          await page.screenshot({ path: overlay, fullPage: false });
          written.push(overlay);
          console.log(`✔ [${device}/${theme}] portfolio-back-to-top top + threshold`);
        } else {
          console.log(`✔ [${device}/${theme}] portfolio-back-to-top desktop unchanged`);
        }
      } else if (opts.scenario && !loginOnly) {
        const handle = await runScenario(page, opts.scenario, device);
        await page.waitForTimeout(300); // 浮层入场收尾
        // 复用 shotName 带 path slug，避免多 --path 时场景图静默互相覆盖（#876 L2 S2）
        const overlay = resolve(opts.out, `overlay-${opts.scenario}-${shotName(path, device, theme)}`);
        await page.screenshot({ path: overlay, fullPage: true });
        written.push(overlay);
        await handle.close();
        console.log(`✔ [${device}/${theme}] overlay ${opts.scenario} ${path}`);
      } else {
        const table = page.locator('table').first();
        const hasTable = await table
          .waitFor({ state: 'visible', timeout: 15_000 })
          .then(() => true, () => false);
        if (!hasTable) console.log(`⚠ ${path} 未出现表格（页面无 table 或数据未加载），仅出整页图`);
        await page.waitForTimeout(500); // 流式渲染 / 过渡动画收尾

        const full = resolve(opts.out, shotName(path, device, theme));
        await page.screenshot({ path: full, fullPage: true });
        written.push(full);
        if (hasTable) {
          const clipped = resolve(opts.out, shotName(path, device, theme).replace(/\.png$/, '-table.png'));
          await table.screenshot({ path: clipped });
          written.push(clipped);
        }
        console.log(`✔ [${device}/${theme}] ${path}`);
      }
      await page.close();
      if (loginOnly) await ctx.close();
    }
    await context.close();
  }
  await browser.close();
}

console.log(`\n共 ${written.length} 张截图：`);
for (const f of written) console.log(`  ${f}`);
