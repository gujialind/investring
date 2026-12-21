import { test, expect, type Locator, type Page, type TestInfo } from "@playwright/test";
import { E2E_ACTIVE, collectPageErrors, openPopover, settlePopovers } from "./helpers";

const PRODUCT_PATH = `/portfolio/${E2E_ACTIVE}/product/510300.SH?market=CN_EXCHANGE`;
const CUMULATIVE_HINT = "累计收益含已卖出实现盈亏";
const AUTO_SNAPSHOT_HINT = "开启后每个交易日由定时任务自动补齐快照；关闭不影响手动生成";
const PERFORMANCE_HINT = "区间收益与风险指标，历史不足窗口期的区间收益不展示";

const metricHints = [
  ["近6月", "以 6 个月前当日或之后首个快照净值为基准；组合成立不足 6 个月时不展示"],
  ["近1年", "以 1 年前当日或之后首个快照净值为基准；组合成立不足 1 年时不展示"],
  ["近3年", "以 3 年前当日或之后首个快照净值为基准；组合成立不足 3 年时不展示"],
  ["MWR 年化", "资金加权收益率（XIRR）：把每笔申赎按发生时点计入现金流求解年化回报，衡量实际投入的钱赚了多少；短期大额申购会使其大幅失真。"],
  ["最大回撤", "历史最高净值到之后最低点的最大跌幅"],
  ["年化波动率", "日净值收益率的标准差按 252 交易日年化。数值越大净值波动越剧烈。"],
] as const;

async function expectOverviewMetricAlignment(page: Page, overview: Locator, value: Locator, testInfo: TestInfo) {
  const viewport = page.viewportSize()!;
  const widths = testInfo.project.name === "mobile" ? [360, 390, 430] : [900, 1280, 1440];
  const trigger = overview.getByRole("button", { name: "查看累计收益说明" });

  for (const theme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: theme });
    if (theme === "dark") await expect(page.locator("html")).toHaveClass(/dark/);
    else await expect(page.locator("html")).not.toHaveClass(/dark/);

    for (const width of widths) {
      await page.setViewportSize({ width, height: viewport.height });
      await expect.poll(async () => value.locator("../..").evaluate((grid) => {
        const cells = Array.from(grid.children).map((cell) => ({
          top: cell.getBoundingClientRect().top,
          labelHeight: cell.children[0].getBoundingClientRect().height,
          valueTop: cell.children[1].getBoundingClientRect().top,
        }));
        return Math.max(...cells.flatMap((cell) => cells
          .filter((peer) => Math.abs(peer.top - cell.top) <= 1)
          .flatMap((peer) => [Math.abs(peer.labelHeight - cell.labelHeight), Math.abs(peer.valueTop - cell.valueTop)])));
      }), { message: `${theme}/${width}px：同排指标标题等高、数值齐平` }).toBeLessThanOrEqual(1);
      const triggerBox = await trigger.boundingBox();
      const valueBox = await value.boundingBox();
      expect(triggerBox).not.toBeNull();
      expect(valueBox).not.toBeNull();
      expect(triggerBox!.width).toBe(44);
      expect(triggerBox!.height).toBe(44);
      expect(triggerBox!.y + triggerBox!.height).toBeLessThanOrEqual(valueBox!.y + 1);
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1);
    }
    await page.setViewportSize(viewport);
    await overview.screenshot({ path: testInfo.outputPath(`overview-metrics-${theme}.png`) });
  }
  await page.emulateMedia({ colorScheme: "light" });
}

test.describe("共享说明触发器（#943 S2）", () => {
  test("产品累计收益说明支持桌面悬停/聚焦与移动点按，触控区至少 44px", async ({ page }, testInfo) => {
    test.setTimeout(testInfo.project.name === "mobile" ? 90_000 : 60_000);
    const errors = collectPageErrors(page);
    await page.goto(PRODUCT_PATH);
    await expect(page.getByTestId("product-cumulative-profit")).toBeVisible();
    await expectOverviewMetricAlignment(page, page.getByTestId("product-overview-card"), page.getByTestId("product-cumulative-profit"), testInfo);

    const trigger = page.getByRole("button", { name: "查看累计收益说明" });
    const content = page.getByTestId("info-tip-content");
    await expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(await trigger.getAttribute("aria-controls")).toBeNull();
    await expect(page.getByText(CUMULATIVE_HINT, { exact: true })).toHaveCount(0);

    const box = await trigger.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.width).toBeGreaterThanOrEqual(44);
    expect(box!.height).toBeGreaterThanOrEqual(44);
    const valueBox = await page.getByTestId("product-cumulative-profit").boundingBox();
    expect(valueBox).not.toBeNull();
    expect(box!.y + box!.height).toBeLessThanOrEqual(valueBox!.y + 1);

    if (testInfo.project.name === "chromium") {
      await page.evaluate(() => {
        const input = document.createElement("input");
        input.id = "info-tip-focus-probe";
        input.style.position = "fixed";
        input.style.left = "-10000px";
        document.body.append(input);
      });
      const focusProbe = page.locator("#info-tip-focus-probe");
      await focusProbe.focus();
      await trigger.hover();
      await expect(content).toBeVisible();
      await trigger.click();
      await expect(content).toBeVisible();
      const contentId = await trigger.getAttribute("aria-controls");
      expect(contentId).not.toBeNull();
      await expect(content).toHaveAttribute("id", contentId!);
      await expect(content).toHaveAttribute("aria-label", "查看累计收益说明");
      await expect(content).toHaveText(CUMULATIVE_HINT);
      await content.hover();
      await expect(content).toBeVisible();

      await page.getByRole("heading", { name: "产品详情", exact: true }).hover();
      await expect(content).toHaveCount(0);

      await trigger.hover();
      await expect(content).toBeVisible();
      await content.click();
      await trigger.hover();
      await page.getByRole("heading", { name: "产品详情", exact: true }).hover();
      await expect(content).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(content).toHaveCount(0);
      await settlePopovers(page);
      // #1154：上方 content.click() 使焦点进入过浮层内容；Escape 关闭时 Radix
      // FocusScope 在卸载 cleanup 的 setTimeout(0) 中派发 autoFocusOnUnmount，
      // InfoTip 的 onCloseAutoFocus 对「焦点曾进入内容」刻意放行，把焦点归还 trigger。
      // settlePopovers 只等 popper 容器卸载、不等这个 0ms 定时器；先等归还落地，
      // 避免随后 focusProbe.focus() 被迟到的归还抢回。这是确定性同步点，不是放宽断言。
      await expect(trigger).toBeFocused();

      await focusProbe.focus();
      await expect(focusProbe).toBeFocused();
      await trigger.hover();
      await expect(content).toBeVisible();
      await expect(focusProbe).toBeFocused();
      await page.getByRole("heading", { name: "产品详情", exact: true }).hover();
      await expect(content).toHaveCount(0);
      await expect(focusProbe).toBeFocused();

      await page.keyboard.press("Tab");
      await trigger.focus();
      await expect(content).toBeVisible();
      const shadow = await trigger.evaluate((element) => getComputedStyle(element).boxShadow);
      expect(shadow).not.toBe("none");
      await page.keyboard.press("Enter");
      await expect(content).toHaveCount(0);
      await page.keyboard.press("Tab");
      await trigger.focus();
      await expect(content).toBeVisible();
      await trigger.hover();
      await content.hover();
      await page.getByRole("heading", { name: "产品详情", exact: true }).hover();
      await expect(content).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(content).toHaveCount(0);
      await page.keyboard.press("Tab");
      await trigger.focus();
      await expect(content).toBeVisible();
      await page.keyboard.press("Tab");
      await expect(content).toHaveCount(0);
      await expect(trigger).not.toBeFocused();

      await trigger.focus();
      await expect(content).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(content).toHaveCount(0);
    } else {
      await openPopover(page, trigger, content);
      await expect(content).toHaveText(CUMULATIVE_HINT);
      await content.click();
      await expect(content).toBeVisible();
      await trigger.click();
      await expect(content).toHaveCount(0);

      await openPopover(page, trigger, content);
      await page.getByRole("heading", { name: "产品详情", exact: true }).click();
      await expect(content).toHaveCount(0);
    }

    expect(errors, `页面抛出未捕获异常: ${errors.join(" | ")}`).toHaveLength(0);
  });

  test("平台内产品累计收益触控区不覆盖下方数值", async ({ page }, testInfo) => {
    await page.goto(
      `/portfolio/${E2E_ACTIVE}/platforms/HBZQ/products/510300.SH?market=CN_EXCHANGE`,
    );
    const trigger = page.getByRole("button", { name: "查看累计收益说明" });
    const value = page.getByTestId("platform-product-cumulative-profit");
    await expect(value).toBeVisible();
    await expectOverviewMetricAlignment(page, page.getByTestId("platform-product-overview-card"), value, testInfo);
    const triggerBox = await trigger.boundingBox();
    const valueBox = await value.boundingBox();
    expect(triggerBox).not.toBeNull();
    expect(valueBox).not.toBeNull();
    expect(triggerBox!.width).toBeGreaterThanOrEqual(44);
    expect(triggerBox!.height).toBeGreaterThanOrEqual(44);
    expect(triggerBox!.y + triggerBox!.height).toBeLessThanOrEqual(valueBox!.y + 1);
  });

  test("触控设备即使报告支持悬停，再次点按仍可关闭说明", async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== "mobile", "需要触控输入语义；键盘 Tab/Enter/Escape 镜像由 chromium 分支覆盖");
    await page.goto(PRODUCT_PATH);
    // 与 InfoTip.canHover 的媒体查询保持同步，确保本用例确实进入 hover-capable 分支。
    await page.evaluate((hoverQuery) => {
      const originalMatchMedia = window.matchMedia.bind(window);
      window.matchMedia = ((query: string) => {
        if (query !== hoverQuery) return originalMatchMedia(query);
        return {
          matches: true,
          media: query,
          onchange: null,
          addListener() {},
          removeListener() {},
          addEventListener() {},
          removeEventListener() {},
          dispatchEvent: () => false,
        } as MediaQueryList;
      }) as typeof window.matchMedia;
    }, "(hover: hover) and (pointer: fine)");
    const trigger = page.getByRole("button", { name: "查看累计收益说明" });
    const content = page.getByTestId("info-tip-content");

    await trigger.tap();
    await expect(content).toBeVisible();
    await trigger.tap();
    await expect(content).toHaveCount(0);
  });

  test("窗口失去焦点时释放说明浮层的焦点锁定", async ({ page }, testInfo) => {
    test.skip(testInfo.project.name !== "chromium", "需要键盘焦点与鼠标悬停语义");
    await page.goto(PRODUCT_PATH);
    const trigger = page.getByRole("button", { name: "查看累计收益说明" });
    const content = page.getByTestId("info-tip-content");

    await trigger.focus();
    await expect(content).toBeVisible();
    await page.evaluate(() => window.dispatchEvent(new Event("blur")));
    await expect(content).toHaveCount(0);
    await trigger.hover();
    await expect(content).toBeVisible();
    await page.getByRole("heading", { name: "产品详情", exact: true }).hover();
    await expect(content).toHaveCount(0);
  });

  test("自动快照说明默认收起，点说明文字不误关且不触发开关写入", async ({ page }, testInfo) => {
    test.setTimeout(testInfo.project.name === "mobile" ? 90_000 : 60_000);
    await page.goto(`/portfolio/${E2E_ACTIVE}/snapshots`);

    const toggle = page.getByRole("switch", { name: "自动生成快照" });
    const trigger = page.getByRole("button", { name: "查看自动生成快照说明" });
    const content = page.getByTestId("info-tip-content");
    const label = page.locator('label[for="auto-snapshot-switch"]');
    const labelBox = await label.boundingBox();
    const triggerBox = await trigger.boundingBox();
    expect(labelBox).not.toBeNull();
    expect(triggerBox).not.toBeNull();
    expect(triggerBox!.x).toBeGreaterThanOrEqual(labelBox!.x + labelBox!.width - 1);
    const checked = await toggle.isChecked();
    const updates: string[] = [];
    page.on("request", (request) => {
      if (request.method() === "PUT" && request.url().includes("/api/portfolios/E2E_ACTIVE")) {
        updates.push(request.url());
      }
    });

    await expect(page.getByText(AUTO_SNAPSHOT_HINT, { exact: true })).toHaveCount(0);
    if (testInfo.project.name === "chromium") {
      await trigger.hover();
    } else {
      await openPopover(page, trigger, content);
    }
    await expect(content).toHaveText(AUTO_SNAPSHOT_HINT);
    await content.click();
    await expect(content).toBeVisible();
    await expect(toggle).toHaveAttribute("aria-checked", checked ? "true" : "false");
    expect(updates).toHaveLength(0);

    if (testInfo.project.name === "chromium") {
      await page.keyboard.press("Escape");
    } else {
      await trigger.click();
    }
    await expect(content).toHaveCount(0);
    await settlePopovers(page);
  });

  test("绩效说明与六项指标同交互，持有期和风险提示常显且 320px 不溢出", async ({ page }, testInfo) => {
    test.setTimeout(testInfo.project.name === "mobile" ? 120_000 : 90_000);
    await page.setViewportSize({ width: 320, height: 720 });
    await page.goto(`/portfolio/${E2E_ACTIVE}`);

    await expect(page.getByText(PERFORMANCE_HINT, { exact: true })).toHaveCount(0);
    await expect(page.getByText(/^持有 \d+ 天$/).first()).toBeVisible();
    await expect(page.getByText(/持有期仅 \d+ 天/).first()).toBeVisible();
    const baselineOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );

    const overviewTrigger = page.getByRole("button", { name: "查看绩效指标说明" });
    const content = page.getByTestId("info-tip-content");
    const centerTrigger = async (trigger: Locator) => {
      // 滚动会把旧触发器移到固定指针下；先移出图表，避免重新悬停打开两个说明。
      await page.mouse.move(0, 0);
      await settlePopovers(page);
      await trigger.evaluate((element) => element.scrollIntoView({ block: "center" }));
      // 滚动超过 32px 会收起页头面包屑、改变文档高度；等折叠提交后再按页头与底栏之间的
      // 安全区重新居中。两个项目在本用例都固定为 320px，不能按项目名推断视口。
      await expect(page.getByTestId("page-header").getByRole("navigation", { name: "面包屑" })).toHaveCount(0);
      await trigger.evaluate((element) => {
        const box = element.getBoundingClientRect();
        const headerBottom = document.querySelector('[data-testid="page-header"]')?.getBoundingClientRect().bottom ?? 0;
        const bottomNavTop = document.querySelector('[data-testid="bottom-nav"]')?.getBoundingClientRect().top ?? window.innerHeight;
        window.scrollBy(0, (box.top + box.height / 2) - (headerBottom + bottomNavTop) / 2);
      });
      await expect.poll(
        () => trigger.evaluate((element) => {
          const box = element.getBoundingClientRect();
          const top = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
          return element.contains(top);
        }),
        { message: "说明触发器中心应真实命中按钮，不能被吸顶页头、底栏或相邻卡片遮挡" },
      ).toBe(true);
    };
    await centerTrigger(overviewTrigger);
    if (testInfo.project.name === "chromium") {
      await overviewTrigger.hover();
    } else {
      await openPopover(page, overviewTrigger, content);
    }
    await expect(content).toHaveCount(1);
    await expect(content).toHaveText(PERFORMANCE_HINT);
    const box = await content.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.x).toBeGreaterThanOrEqual(0);
    expect(box!.x + box!.width).toBeLessThanOrEqual(321);
    await page.keyboard.press("Escape");
    await expect(content).toHaveCount(0);
    await settlePopovers(page);

    for (const [label, hint] of metricHints) {
      const trigger = page.getByRole("button", { name: `查看${label}说明` });
      await centerTrigger(trigger);
      if (testInfo.project.name === "chromium") {
        await trigger.hover();
      } else {
        await openPopover(page, trigger, content);
      }
      await expect(content).toHaveCount(1);
      await expect(content).toContainText(hint);
      await page.keyboard.press("Escape");
      await expect(content).toHaveCount(0);
      await settlePopovers(page);
    }

    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(
      overflow,
      `说明浮层不应新增横向溢出（基线 ${baselineOverflow}px，操作后 ${overflow}px）`,
    ).toBeLessThanOrEqual(baselineOverflow + 1);
  });
});
