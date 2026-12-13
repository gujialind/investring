/**
 * 前端 E2E：页头折叠与滚动稳定性（#1114）
 *
 * 数据说明：只用共享种子 `E2E_ACTIVE`；净值曲线经 `mockPortfolioNavCurve` 前端路由夹具，
 * 不写库、不推进快照、不改种子形态。断言全在浏览器运行时（滚动位置、正文文档坐标、
 * Tooltip 可见性），故只在 production standalone 栈上有意义。
 */
import { test, expect, type Page } from '@playwright/test';
import {
  E2E_ACTIVE,
  collectPageErrors,
  gotoPortfolioDetail,
  mockPortfolioNavCurve,
  navCurveInCard,
  navCurveProbePoints,
  scrollWindowTo,
} from './helpers';

interface Probe {
  scrollY: number;
  collapsed: boolean;
  docTop: number;
  tooltipShown: boolean;
}

/** 一次 evaluate 内连采 n 帧：跨 CDP 往返会把「同一时刻的状态」拆成不同帧。 */
async function sample(page: Page, frames: number): Promise<Probe[]> {
  return page.evaluate(async (n) => {
    const read = (): Probe => {
      const svg = document.querySelector<SVGElement>(
        '[data-testid="portfolio-nav-trend-card"] .nav-curve svg.recharts-surface',
      );
      const wrapper = document.querySelector<HTMLElement>(
        '[data-testid="portfolio-nav-trend-card"] .recharts-tooltip-wrapper',
      );
      const scrollY = window.scrollY;
      return {
        scrollY,
        collapsed: !document.querySelector('[data-testid="page-header"] nav[aria-label="面包屑"]'),
        // 文档坐标 = 视口坐标 + 滚动位置：滚动补偿会改 scrollY，但改不了正文在文档里的位置
        docTop: svg ? svg.getBoundingClientRect().top + scrollY : Number.NaN,
        tooltipShown: !!wrapper && getComputedStyle(wrapper).visibility !== 'hidden',
      };
    };
    const out: Probe[] = [read()];
    for (let i = 0; i < n; i += 1) {
      await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
      out.push(read());
    }
    return out;
  }, frames);
}

const keyOf = (p: Probe) => `${p.scrollY.toFixed(1)}/${p.collapsed ? '折' : '展'}`;
const span = (values: number[]) => Math.max(...values) - Math.min(...values);
const traceOf = (list: Probe[]) =>
  list.map((p) => `${Math.round(p.scrollY)}/${p.collapsed ? '折' : '展'}${p.tooltipShown ? '/tip' : ''}`).join(' → ');
const distinct = (list: Probe[]) => new Set(list.map(keyOf)).size;

/**
 * 等折叠提交与可能发生的滚动补偿落定：连续 4 帧滚动位置与页头状态完全一致。
 * 提交延迟（滚动到位后 1~2 帧才折叠）是正常时序，不算往返；持续振荡会在此处响亮超时。
 */
async function settle(page: Page, label: string): Promise<Probe[]> {
  await expect
    .poll(async () => distinct(await sample(page, 3)), {
      message: `${label}：页头状态与滚动位置未在观察窗内落定（疑似折叠↔滚动锚定往返）`,
      timeout: 8_000,
    })
    .toBe(1);
  return sample(page, 12);
}

async function readyNavCurve(page: Page) {
  await mockPortfolioNavCurve(page);
  await gotoPortfolioDetail(page, E2E_ACTIVE);
  const card = page.getByTestId('portfolio-nav-trend-card');
  const curve = navCurveInCard(card);
  const line = curve.locator('.recharts-line-curve');
  await expect(line).toBeVisible();
  // 入场动画期间 Recharts 会重提交几何，等主线画完再量坐标
  await expect.poll(() => line.getAttribute('stroke-dasharray')).toBeNull();
  return { card, curve };
}

test.describe('页头折叠与滚动锚定（#1114）', () => {
  test('折叠只改外观不改占位：阈值上下落点无往返，正文文档位置不变', async ({ page }, testInfo) => {
    test.setTimeout(120_000);
    const errors = collectPageErrors(page);
    const { curve } = await readyNavCurve(page);

    await scrollWindowTo(page, 0);
    const warm = await sample(page, 15);
    // 前置：晚到内容落定后才能拿 docTop 当基线，否则差异归因不到页头
    expect(span(warm.map((p) => p.docTop)), `布局尚未稳定，docTop 基线不可信：${traceOf(warm)}`).toBeLessThanOrEqual(1);

    await scrollWindowTo(page, 32);
    const expandedFrames = await sample(page, 6);
    const expanded = expandedFrames[expandedFrames.length - 1];
    expect(expanded.collapsed, '32px 应处于展开态（scrollY > 32 契约不变）').toBe(false);

    for (const y of [33, 40, 64, 100, 120]) {
      await scrollWindowTo(page, y);
      const frames = await settle(page, `${y}px 落点`);
      const final = frames[frames.length - 1];
      expect(final.collapsed, `${y}px 页头最终状态应与滚动位置一致（>32 折叠）`).toBe(y > 32);
      expect(
        Math.abs(final.scrollY - y),
        `${y}px 落点被滚动锚定补偿推走：${traceOf(frames)}`,
      ).toBeLessThanOrEqual(1);
      expect(
        Math.abs(final.docTop - expanded.docTop),
        `${y}px 折叠改变了正文文档位置（${final.docTop} vs 展开态 ${expanded.docTop}）`,
      ).toBeLessThanOrEqual(1);
      expect(distinct(frames), `落定后观察窗内仍有往返：${traceOf(frames)}`).toBe(1);
    }

    // 阈值连续步进：逐步 crossing 是最容易触发补偿的时序
    for (let y = 26; y <= 40; y += 2) {
      await scrollWindowTo(page, y);
      const frames = await settle(page, `${y}px 步进`);
      expect(Math.abs(frames[frames.length - 1].scrollY - y), `${y}px 步进落点被推走`).toBeLessThanOrEqual(1);
    }

    if (testInfo.project.name === 'chromium') {
      await scrollWindowTo(page, 40);
      await page.mouse.wheel(0, 24);
      const frames = await settle(page, '真实 wheel 落点');
      const final = frames[frames.length - 1];
      expect(final.scrollY, `真实 wheel 进入临界区后被回跳：${traceOf(frames)}`).toBeGreaterThanOrEqual(62);
      expect(final.collapsed, '真实 wheel 落点页头状态应与滚动位置一致').toBe(true);
      expect(Math.abs(final.docTop - expanded.docTop), `真实 wheel 落点正文位移：${traceOf(frames)}`).toBeLessThanOrEqual(1);
    }

    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
    expect(await curve.count()).toBe(1);
  });

  test('自然落点停在临界区后点击绘图区空白，Tooltip 在观察窗内保持可见', async ({ page }, testInfo) => {
    test.setTimeout(60_000);
    const errors = collectPageErrors(page);
    const { card, curve } = await readyNavCurve(page);
    // 保持 helper 的自然落点（#1114 的失败就发生在这里），不改滚到视口中央绕过临界区
    await curve.scrollIntoViewIfNeeded();
    const parked = await settle(page, '自然落点');
    expect(distinct(parked), `自然落点未落定：${traceOf(parked)}`).toBe(1);
    expect(
      span(parked.map((f) => f.docTop)),
      `自然落点停留期间正文位移：${traceOf(parked)}`,
    ).toBeLessThanOrEqual(1);

    const blank = (await navCurveProbePoints(curve)).find((p) => p.name === 'blank');
    if (!blank) throw new Error('净值图缺少空白探针坐标');
    if (testInfo.project.name === 'mobile') await page.touchscreen.tap(blank.x, blank.y);
    else await page.mouse.click(blank.x, blank.y);
    await expect(card.locator('.recharts-tooltip-wrapper'), '点击绘图区空白应打开 Tooltip').toBeVisible();

    const after = await sample(page, 15);
    expect(after.every((f) => f.tooltipShown), `Tooltip 不得在观察窗内被布局位移隐藏：${traceOf(after)}`).toBe(true);
    expect(span(after.map((f) => f.scrollY)), `Tooltip 打开期间滚动位置不得被推动：${traceOf(after)}`).toBeLessThanOrEqual(1);
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });
});
