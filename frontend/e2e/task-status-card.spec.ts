/**
 * 前端 E2E：首页任务状态卡（issue #998）
 *
 * 数据说明：卡片首版只读「最近一次执行」（每任务 page_size=1）与 active 组合列表，
 * 两者都是历史/配置态、无法经 API 造出可控形态（任务执行记录只能由真实任务跑出来），
 * 故读侧响应用 page.route mock——与 dashboard-summary.spec.ts 同口径。深链用例在
 * 设置页落到执行历史时不再命中 mock（mock 只拦 page_size=1），走真实后端。
 *
 * 轮询间隔（30s）不在 E2E 断言：等一轮要 30s+，超 chromium 用例预算；本 spec 只钉
 * 「首屏每任务一次请求」，防 dashboard 重渲染导致重复请求（A8）。
 */
import { test, expect, type Page } from '@playwright/test';
import { collectPageErrors, expectMobilePageInsets, openAppAndAuth } from './helpers';
import type { TaskExecution } from '../src/types/log';

const LONG_ERROR = '净值源返回空值'.repeat(20); // 140 字符 > 120，触发截断
const ERROR_MESSAGE = `${LONG_ERROR} | 第二段被丢弃\n第三行被丢弃`;
const FAIL_MESSAGE = '任务执行记录读取失败';

function execution(overrides: Partial<TaskExecution> & { task_code: string }): TaskExecution {
  return {
    id: 1,
    trigger_type: 'scheduled',
    status: 'success',
    started_at: '2026-12-27T07:00:00',
    finished_at: '2026-12-27T07:02:00',
    duration_ms: 12345,
    records_total: 10,
    records_success: 10,
    records_failed: 0,
    created_at: '2026-12-27T07:00:00',
    ...overrides,
  };
}

type ScopeRow = { kind: string; auto_snapshot_enabled: boolean };

async function mockCardExecutions(
  page: Page,
  byTask: Record<string, TaskExecution | null>,
  options: { failTasks?: string[] } = {},
): Promise<void> {
  const failTasks = new Set(options.failTasks ?? []);
  for (const [taskCode, item] of Object.entries(byTask)) {
    await page.route(
      (url) =>
        url.pathname === '/api/system/tasks/executions' &&
        url.searchParams.get('task_code') === taskCode &&
        url.searchParams.get('page_size') === '1',
      (route) =>
        failTasks.has(taskCode)
          ? route.fulfill({
              status: 500,
              json: { detail: { error: 'INTERNAL', message: FAIL_MESSAGE } },
            })
          : route.fulfill({
              json: {
                items: item ? [item] : [],
                total: item ? 1 : 0,
                page: 1,
                page_size: 1,
                total_pages: 1,
              },
            }),
    );
  }
}

async function mockActivePortfolios(page: Page, rows: ScopeRow[]): Promise<void> {
  await page.route(
    (url) =>
      url.pathname === '/api/portfolios' &&
      url.searchParams.get('status') === 'active' &&
      url.searchParams.get('page_size') === '100',
    (route) =>
      route.fulfill({
        json: { items: rows, total: rows.length, page: 1, page_size: 100, total_pages: 1 },
      }),
  );
}

function row(page: Page, taskCode: string) {
  return page.locator(`[data-testid="task-status-row"][data-task-code="${taskCode}"]`);
}

/** 换 viewer 会话（沿用 portfolio-delete.spec.ts #820 的既有形态：清凭证后走真实登录流） */
async function loginAsViewer(page: Page): Promise<void> {
  await page.context().clearCookies();
  // 必须在本站 origin 上清 localStorage：about:blank 上访问会被浏览器拒（SecurityError）
  await page.evaluate(() => window.localStorage.clear());
  await page.goto('/login');
  await page.getByLabel('用户名').fill('VIEWER');
  await page.getByLabel('密码').fill('viewer123');
  await page.getByRole('button', { name: '登录' }).click();
  await page.waitForURL(/\/(m\/)?dashboard/, { waitUntil: 'domcontentloaded' });
}

test.describe('首页任务状态卡（#998）', () => {
  test('admin：状态文案与颜色、失败摘要截断/展开、自动快照范围', async ({ page }, testInfo) => {
    const errors = collectPageErrors(page);
    await mockCardExecutions(page, {
      nav_sync: execution({ task_code: 'nav_sync', status: 'success' }),
      snapshot_generate: execution({
        task_code: 'snapshot_generate',
        status: 'failed',
        records_success: 7,
        records_failed: 3,
        error_message: ERROR_MESSAGE,
        error_stack: 'Traceback (most recent call last): 不该上屏',
      }),
    });
    // 台账型不计入范围（A4：只统计 active kind='nav'）
    await mockActivePortfolios(page, [
      { kind: 'nav', auto_snapshot_enabled: true },
      { kind: 'nav', auto_snapshot_enabled: false },
      { kind: 'ledger', auto_snapshot_enabled: true },
    ]);

    await page.goto('/dashboard');
    const card = page.getByTestId('task-status-card');
    await expect(card).toBeVisible();

    const navRow = row(page, 'nav_sync');
    const snapshotRow = row(page, 'snapshot_generate');
    await expect(navRow.getByText('成功', { exact: true })).toHaveClass(/bg-muted/);
    await expect(snapshotRow.getByText('失败', { exact: true })).toHaveClass(/bg-destructive-soft/);
    await expect(navRow).toContainText('开始 2026-12-27 07:00');
    await expect(navRow).toContainText('结束 2026-12-27 07:02');
    await expect(navRow).toContainText('耗时 12.3s');
    await expect(snapshotRow.getByTestId('task-status-records-failed')).toHaveText('失败 3 条');

    // A3：首行、首个 " | " 段，截断 120 字符；完整原文放 title；不展示 error_stack
    const summary = snapshotRow.getByTestId('task-status-error');
    await expect(summary).toHaveText(`${LONG_ERROR.slice(0, 120)}…`);
    await expect(summary).toHaveAttribute('title', LONG_ERROR);
    await expect(card).not.toContainText('Traceback');
    await expect(card).not.toContainText('第三行被丢弃');

    const toggle = snapshotRow.getByRole('button', { name: '展开' });
    await toggle.click();
    await expect(summary).toHaveText(LONG_ERROR);
    await snapshotRow.getByRole('button', { name: '收起' }).click();
    await expect(summary).toHaveText(`${LONG_ERROR.slice(0, 120)}…`);

    await expect(page.getByTestId('task-status-scope')).toHaveText('自动快照：1 个开启 / 1 个关闭');

    if (testInfo.project.name === 'mobile') {
      await expectMobilePageInsets(page, [card]);
    }
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  test('partial_success 黄色；自动快照全关时中性提示且失败附注来源', async ({ page }) => {
    const errors = collectPageErrors(page);
    await mockCardExecutions(page, {
      nav_sync: execution({ task_code: 'nav_sync', status: 'partial_success', records_failed: 2 }),
      snapshot_generate: execution({
        task_code: 'snapshot_generate',
        status: 'failed',
        error_message: 'MISSING_NAV',
      }),
    });
    await mockActivePortfolios(page, [
      { kind: 'nav', auto_snapshot_enabled: false },
      { kind: 'nav', auto_snapshot_enabled: false },
    ]);

    await page.goto('/dashboard');
    const card = page.getByTestId('task-status-card');
    await expect(card).toBeVisible();

    await expect(row(page, 'nav_sync').getByText('部分成功', { exact: true })).toHaveClass(
      /bg-warning-soft/,
    );
    await expect(page.getByTestId('task-status-scope')).toHaveText('自动快照未启用（手动维护）');
    // 真实 failed 仍标红，但附注不把「手动维护」写成故障
    await expect(row(page, 'snapshot_generate').getByText('失败', { exact: true })).toHaveClass(
      /bg-destructive-soft/,
    );
    await expect(row(page, 'snapshot_generate')).toContainText(
      '自动快照未启用，此失败可能来自手动/定时空跑',
    );
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  test('无执行记录与空字段：暂无记录 + 占位符，不落成红色', async ({ page }) => {
    const errors = collectPageErrors(page);
    await mockCardExecutions(page, {
      nav_sync: null,
      snapshot_generate: execution({
        task_code: 'snapshot_generate',
        status: 'running',
        finished_at: undefined,
        duration_ms: undefined,
        records_total: undefined,
        records_success: undefined,
        records_failed: undefined,
      }),
    });
    await mockActivePortfolios(page, [{ kind: 'nav', auto_snapshot_enabled: true }]);

    await page.goto('/dashboard');
    const card = page.getByTestId('task-status-card');
    await expect(card).toBeVisible();

    const navRow = row(page, 'nav_sync');
    await expect(navRow.getByText('暂无记录', { exact: true })).toHaveClass(/bg-muted/);
    await expect(navRow).not.toContainText('开始');
    const snapshotRow = row(page, 'snapshot_generate');
    await expect(snapshotRow.getByText('执行中', { exact: true })).toHaveClass(/bg-success-soft/);
    await expect(snapshotRow).toContainText('结束 --');
    await expect(snapshotRow).toContainText('耗时 --');
    await expect(snapshotRow).toContainText('处理 -- 条');
    await expect(page.getByTestId('task-status-scope')).toHaveText('自动快照：1 个开启 / 0 个关闭');
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  test('读侧失败态：单个查询失败 → 整卡 QueryErrorState，不伪装成「暂无记录」', async ({ page }) => {
    const errors = collectPageErrors(page);
    await mockCardExecutions(
      page,
      {
        nav_sync: execution({ task_code: 'nav_sync' }),
        snapshot_generate: execution({ task_code: 'snapshot_generate' }),
      },
      { failTasks: ['nav_sync'] },
    );
    await mockActivePortfolios(page, [{ kind: 'nav', auto_snapshot_enabled: true }]);

    await page.goto('/dashboard');
    const card = page.getByTestId('task-status-card');
    await expect(card).toBeVisible();

    // 判序守卫（组件契约 §3 ①）：失败臂必须先于空态臂——把 error 分支改成
    // 「items[0] 为空 → 暂无记录」时，本用例的「加载失败」与「无任务行」两条断言变红。
    await expect(card.getByText(`加载失败：${FAIL_MESSAGE}`)).toBeVisible({ timeout: 10_000 });
    await expect(card.getByRole('button', { name: '重试' })).toBeVisible();
    await expect(page.getByTestId('task-status-row')).toHaveCount(0);
    await expect(card).not.toContainText('暂无记录');
    await expect(page.getByTestId('task-status-scope')).toHaveCount(0);

    // 重试入口真的重发失败的那个查询（onRetry 覆盖三个查询，不只成功的那两个）
    const refetched = page.waitForRequest(
      (req) =>
        req.method() === 'GET' &&
        new URL(req.url()).pathname === '/api/system/tasks/executions' &&
        new URL(req.url()).searchParams.get('task_code') === 'nav_sync',
      { timeout: 10_000 },
    );
    await card.getByRole('button', { name: '重试' }).click();
    await refetched;
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  test('pending 与 interrupted 的文案与颜色（A2 六态补全）', async ({ page }) => {
    const errors = collectPageErrors(page);
    await mockCardExecutions(page, {
      nav_sync: execution({ task_code: 'nav_sync', status: 'pending' }),
      snapshot_generate: execution({
        task_code: 'snapshot_generate',
        status: 'interrupted',
        finished_at: undefined,
        duration_ms: undefined,
      }),
    });
    await mockActivePortfolios(page, [{ kind: 'nav', auto_snapshot_enabled: true }]);

    await page.goto('/dashboard');
    await expect(page.getByTestId('task-status-card')).toBeVisible();
    await expect(row(page, 'nav_sync').getByText('排队中', { exact: true })).toHaveClass(
      /bg-success-soft/,
    );
    await expect(row(page, 'snapshot_generate').getByText('已中断', { exact: true })).toHaveClass(
      /bg-warning-soft/,
    );
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  test('自动快照全关 + snapshot_generate 无新增：不标红（A4）', async ({ page }) => {
    const errors = collectPageErrors(page);
    await mockCardExecutions(page, {
      nav_sync: execution({ task_code: 'nav_sync' }),
      snapshot_generate: execution({
        task_code: 'snapshot_generate',
        records_total: 0,
        records_success: 0,
        records_failed: 0,
      }),
    });
    await mockActivePortfolios(page, [{ kind: 'nav', auto_snapshot_enabled: false }]);

    await page.goto('/dashboard');
    await expect(page.getByTestId('task-status-card')).toBeVisible();
    const snapshotRow = row(page, 'snapshot_generate');
    await expect(snapshotRow.getByText('成功', { exact: true })).toHaveClass(/bg-muted/);
    await expect(snapshotRow).not.toContainText('自动快照未启用，此失败可能来自手动/定时空跑');
    await expect(page.getByTestId('task-status-scope')).toHaveText('自动快照未启用（手动维护）');
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  test('「查看日志」深链：双端 URL 正确并落在执行历史按任务过滤', async ({ page }, testInfo) => {
    const errors = collectPageErrors(page);
    await mockCardExecutions(page, {
      nav_sync: execution({ task_code: 'nav_sync' }),
      snapshot_generate: execution({ task_code: 'snapshot_generate' }),
    });
    await mockActivePortfolios(page, [{ kind: 'nav', auto_snapshot_enabled: true }]);

    await page.goto('/dashboard');
    await expect(page.getByTestId('task-status-card')).toBeVisible();
    await row(page, 'nav_sync').getByRole('link', { name: '查看日志' }).click();

    const expectedPath = testInfo.project.name === 'mobile' ? '/m/settings/logs' : '/settings';
    await page.waitForURL((url) => url.pathname === expectedPath);
    expect(new URL(page.url()).searchParams.get('view')).toBe('executions');
    expect(new URL(page.url()).searchParams.get('task')).toBe('nav_sync');
    if (testInfo.project.name !== 'mobile') {
      expect(new URL(page.url()).searchParams.get('tab')).toBe('logs');
    }

    await expect(page.getByTestId('executions-card')).toBeVisible();
    await expect(page.getByTestId('executions-task-filter')).toContainText('净值同步');
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  test('proxy 映射：桌面 UA 访问移动设置子页保留 view/task（A7）', async ({ page }, testInfo) => {
    const errors = collectPageErrors(page);
    await page.goto('/m/settings/logs?view=executions&task=nav_sync');

    // 桌面 UA 经 proxy 映射到 /settings?tab=logs 并保留 query；移动 UA 直接渲染子页
    const expectedPath = testInfo.project.name === 'mobile' ? '/m/settings/logs' : '/settings';
    await page.waitForURL((url) => url.pathname === expectedPath);
    const params = new URL(page.url()).searchParams;
    expect(params.get('view')).toBe('executions');
    expect(params.get('task')).toBe('nav_sync');
    if (testInfo.project.name !== 'mobile') {
      expect(params.get('tab')).toBe('logs');
    }

    await expect(page.getByTestId('executions-card')).toBeVisible();
    await expect(page.getByTestId('executions-task-filter')).toContainText('净值同步');
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });

  test('首屏每任务只发一次 executions 请求（不因 dashboard 重渲染重复请求）', async ({ page }) => {
    const hits: string[] = [];
    page.on('request', (req) => {
      const url = new URL(req.url());
      if (url.pathname === '/api/system/tasks/executions') {
        hits.push(url.searchParams.get('task_code') ?? '');
      }
    });
    await mockCardExecutions(page, {
      nav_sync: execution({ task_code: 'nav_sync' }),
      snapshot_generate: execution({ task_code: 'snapshot_generate' }),
    });
    await mockActivePortfolios(page, [{ kind: 'nav', auto_snapshot_enabled: true }]);

    await page.goto('/dashboard');
    await expect(page.getByTestId('task-status-card')).toBeVisible();
    await expect(page.getByTestId('task-status-row')).toHaveCount(2);
    // 留出重渲染窗口（轮询 30s 不会在此窗口内触发）
    await page.waitForTimeout(1500);
    expect(hits.sort()).toEqual(['nav_sync', 'snapshot_generate']);
  });

  test('viewer：卡片不渲染且不发起 executions / 组合列表请求', async ({ page }, testInfo) => {
    // UI 登录后紧跟硬导航：webkit 在该窗口期会丢弃同源 /api/ XHR（helpers 注释 #789）
    const errors = collectPageErrors(page, { tolerateLoginRaceNoise: true });
    // 先落到本站 origin（admin 会话），localStorage 才可清
    await openAppAndAuth(page);
    await loginAsViewer(page);

    const hits: string[] = [];
    page.on('request', (req) => {
      const url = new URL(req.url());
      if (url.pathname === '/api/system/tasks/executions' || url.pathname === '/api/portfolios') {
        hits.push(`${url.pathname}?${url.search}`);
      }
    });

    await page.goto('/dashboard');
    await expect(page.getByTestId('dashboard-summary')).toBeVisible();
    await expect(page.getByTestId('task-status-card')).toHaveCount(0);
    await page.waitForTimeout(1000);
    expect(hits, 'viewer 不应发起 executions / 组合列表请求').toEqual([]);

    // A7：viewer 深链仍被设置页 guard 拦截（移动弹回设置首页，桌面呈无权限态）
    await page.goto('/m/settings/logs?view=executions&task=nav_sync');
    const expectedPath = testInfo.project.name === 'mobile' ? '/m/settings' : '/settings';
    await page.waitForURL((url) => url.pathname === expectedPath);
    await expect(page.getByTestId('executions-card')).toHaveCount(0);
    expect(errors, `页面抛出未捕获异常: ${errors.join(' | ')}`).toHaveLength(0);
  });
});
