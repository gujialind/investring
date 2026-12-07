# frontend/AGENTS.md — 前端模块指南

> 前端任务先读本指南；涉及业务语义时按[业务规则](../docs/reference/business-constraints.md)定位对应领域。涉及布局、颜色、数字展示或兜底 UI 时加读[视觉规范](../docs/design/visual-spec.md)；非视觉交互仍遵守本指南的双端、预览与验证约束。改 E2E 或做纯测试重构时读 [E2E 指南](e2e/AGENTS.md)。文档维护遵循 [AI 文档规范](../docs/reference/documentation.md)。
> **持有范围**：本文件持有前端局部架构约束、验证入口与必要例外；**不持有**已由专题持有的完整说明（视觉/交互口径归 [visual-spec](../docs/design/visual-spec.md)，业务规则归[业务规则](../docs/reference/business-constraints.md)，共享组件实现契约归[组件契约](../docs/reference/frontend-component-contracts.md)，日志规范归[前端日志规范](../docs/reference/logging.md#logging-frontend)，E2E 细则归 [E2E 指南](e2e/AGENTS.md)）。

> **小节索引**：§1 架构（§1.1 双端路由 · §1.2 组件复用 · §1.3 日志）
> §2 质量门禁 · §3 单元测试（Vitest）
> §4 E2E（Playwright）· §5 目检（视觉验证）

> **视觉规范按任务取节**（[visual-spec](../docs/design/visual-spec.md) §19 是新页面与大改的自检清单）：表格列 §8，筛选栏 §9，日期区间 §10，分页 §11，字号 §5，间距、圆角、投影 §7，图表色板 §2、图表表达 §15，空、失败、加载态 §14，导航与设置 §20，首页 §21，暗色 §17、§18。新页面与大改从该清单入、按条目跳转，只命中所需节，不整份加载。

## 1. 架构

技术栈版本以 `frontend/package.json` 为准（Next.js + React + Tailwind + shadcn/ui + Zustand + react-query；E2E 用 Playwright）。

### 1.1 双端路由与 Proxy

* 移动端 `/m/` 前缀、PC 端根路径；`src/proxy.ts`（Next 16 起由 `middleware.ts` 更名）按 User-Agent 自动重定向；未登录（无 `token` cookie）重定向到对应登录页。页面清单直接看 `src/app/**/page.tsx`；移动端多为薄壳页，套 `MobileLayout` 后渲染共享内容组件。

### 1.2 组件复用

* 复用三层：完全共享（`hooks/`、`stores/`、`components/ui/`、`types/`）→ 共享业务组件（`components/shared/`，以 `variant: "desktop" | "mobile"` + `basePath` 适配双端）→ 端侧独立（`components/mobile/`、`desktop/`、`layout/`、`charts/`）。

* **主题（#872 PR2）**：主题偏好通道的唯一正文在 [visual-spec](../docs/design/visual-spec.md) §17（偏好只经 `next-themes`，不进 zustand、不与 #68 水合门耦合）；实现参数以 `src/app/providers.tsx::ThemeProvider` 为准，本条不复述。组件取图表色经 `hooks/useChartTheme` → `lib/colors.ts` theme 访问器（默认 light）；浮层/Tooltip 表面走 popover/border token——recharts 默认轴色 `#666` 与白底 Tooltip 是库默认值，grep 抓不到，须显式主题化（[visual-spec](../docs/design/visual-spec.md) §2）。light 33 token 逐字节不变由 `e2e/theme.spec.ts` golden 守卫钉住；改 light 值须先走口径决策。

* **`basePath` 是「前缀不带尾斜杠」，类型为 `"" | "/m"`**（#658）：数据里的路径自带前导 `/`，`${basePath}${href}` 若 `basePath="/" ` 会拼成 `"//dashboard"`——浏览器按**协议相对 URL** 解析成名为 `dashboard` 的 host，链接离开本站、`pathname === href` 的激活判定也恒假。这类错误 lint/tsc/build/E2E 四层都碰不到（chromium project 固定 1280 宽、该导航 `lg:hidden`；mobile project 走 `/m` 拼接恰好正确），故把契约写进**类型**而不是注释，并在 `e2e/regression.spec.ts` 的「桌面窄屏底部导航」用例里以 900px 视口钉住。新增分端前缀时沿用 `"" | "/m"`，不要接受任意字符串。

* API 层 `src/lib/api/` 按域拆分、经 `index.ts` barrel 统一导出（`@/lib/api`）；`next.config.js` 将 `/api/:path*` rewrite 到 `API_BASE_URL`（默认 localhost:8000）。

* **共享组件的实现契约**（读侧失败态 `QueryErrorState`、确认弹窗 `/preview` 五条、分红方式预选、快照停更提示 `SnapshotCatchupAlert`、Dialog 限高与滚动）：入参、判序、缓存键、已知边界与对应 E2E 逐条见 [组件契约](../docs/reference/frontend-component-contracts.md)。新增或改动这些组件时先读该文，本节只留入口；交互与视觉口径仍以 [visual-spec](../docs/design/visual-spec.md) 为准。

* 版本号：设置页「系统信息」显示构建期注入的 `NEXT_PUBLIC_APP_VERSION`（`next.config.js` 读 `package.json` version；该值由发布流程从仓库根 `VERSION` 同步，勿手改，见 `docs/reference/versioning.md`）。

### 1.3 日志（issue #407）

* 业务日志只经 `@/lib/logger`，渲染异常由 Next 约定边界处理；级别、meta、护栏豁免与不做客户端上报的理由统一见[前端日志规范](../docs/reference/logging.md#logging-frontend)。
* 改兜底 UI 同时检查根、移动端、global-error 三个入口及共享 `ErrorFallback`，并加载视觉规范。

***

## 2. 质量门禁

```bash
../scripts/verify-frontend.sh        # 推送前本地门禁（与 CI frontend-check 的本地四步同口径）
../scripts/verify-frontend.sh --quick  # 跳过 build
```

等价于 `npm run lint` + `npx tsc --noEmit` + `npm run test` + `npm run build`；构建期强制 0 error。

依赖安装口径（#577）：**本地前端安装命令 = `npm ci`**，与 `ci.yml` / `e2e-stack.yml` 的 `Install dependencies` 步骤字面一致；防复发守门在 `scripts/tests/test_lock_registry.py`（lock 的 `resolved` 出现外来 host、或 CI 安装步骤变形都会红）。`verify-frontend.sh` 内部的 `npm ci --allow-remote=all` 只是「本机 npm registry 配成镜像」时的兼容（npm ≥12 会把 lock 里的 npmjs tarball 视为 remote 而拒拉），不是标准安装命令，CI 不带该 flag。

## 3. 单元测试（Vitest，issue #253）

```bash
npm run test         # vitest run --coverage（全量，<10s；阈值不达标 exit 1）
npm run test:watch   # watch 模式（不收集覆盖率）
```

- 范围：**lib 层纯逻辑**（utils format 系 / tradePairs 结对 / allocation 聚合 / dimensions 维度 / validation 表单校验），node 环境，不引 jsdom/RTL——组件交互与运行时行为归 Playwright E2E（职责不重叠）。测试与源码 colocated（`src/lib/*.test.ts`），显式 `import { describe, it, expect } from "vitest"`（未开 globals），alias `@` 在 `vitest.config.ts` 手动维护；`src/lib/api/` 是纯类型化 axios 薄封装，不在单测范围；新增 lib 纯函数应同步补测试。
- **覆盖率阈值（#464）**：分母圈定 `src/lib/**`（排除 `src/lib/api/**` 与测试自身），全局阈值（非 perFile）受 `vitest.config.ts` 的 `thresholds` 约束（数值与来源写在该文件注释，此处不复述），**只升不降**：全量实测超阈值 ≥1pp 时当次 PR 顺手上调，上调目标按「实测取低 1pp」下取整（后端 `fail_under` 自 #621 同口径，触发判据见 `backend/AGENTS.md`「跑测试」节）。缺口已由补测三轮收回（#484/#501/#503/#507），**当前残余为空**（#504）。**分母文件数高水位当前 17**；改 `coverage.include` 须同批改 `ci.yml` 的 `LCOV_SF_MIN` 与 `scripts/tests/test_ci_frontend_coverage.py` 的 `SF_MIN_HIGH_WATER`（#509）。
- **分母边界（#505 结论：维持现状、成文接受）**：`src/hooks/**` 与 `src/stores/**` **不在覆盖率分母内**，一行测试都没有也不会让门禁变红——这是记录在案、不当作 TODO 的缺口，靠「E2E 兜底 + 人工评审」而非单测兜底；两条扩张方案已按实测否决，**数据与推理只写在 `vitest.config.ts`「分母边界」注释**（一份正文一个持有者）。**重新评估的触发条件**：① 出现任一「根因在 hooks 内的纯计算逻辑、且 E2E 定位不到具体分支」的线上缺陷；② 决定引入 jsdom/RTL（届时同批修订上方取舍与阈值口径）。`coverage.include` 是全局阈值与增量门禁共用的分母开关，改它必须同批改 `ci.yml` 与 `scripts/tests/test_ci_frontend_coverage.py` 的基准（#509）。
- **增量覆盖率门禁（#485）**：CI `frontend-check` 对 `coverage/lcov.info` 跑 `diff-cover --compare-branch=<base.sha> --fail-under=<阈值>`（阈值以 `ci.yml` 门禁步骤为单一来源），只约束**本 PR 在 `src/lib/**` 的改动行**；**分母 = 改动行 ∩ 有覆盖率数据的行**，`lib/api`、hooks/components 与测试文件不计，main 侧由全局 `thresholds` 兜底。数据源是 `vitest.config.ts` 的 `lcovonly` reporter，其 `projectRoot: ".."` 相对 **cwd** 解析，须在 `frontend/` 下跑 `npm run test`（否则门禁静默空转；CI 有分母棘轮与归因断言兜底）。**本地复现**：`cd frontend && npm run test`，再从仓库根跑 `diff-cover frontend/coverage/lcov.info --compare-branch=origin/main --fail-under=<与 ci.yml 一致>`（无 diff-cover 时用 `uvx --from diff-cover diff-cover ...`）。
- CI 另产 `frontend/junit.xml`（PR 注解）、`frontend/coverage/` 与**仓库根** `diff-cover.md` + `diff-cover.json`（artifact + Step Summary；json 是归因断言的数据源）。**守卫自身的失效面（#509）**：三段守卫各有独立哑火形态——分母棘轮 `LCOV_SF_MIN`（收窄 include 会让覆盖率变好，只有分母数看得见）、`Warn on attribution gap`（用 `src_stats` 与 lcov 记录集比对并点名文件）、`Append summary`（报告缺失时输出「未生成」）；带 `if: always()` 的诊断步骤必须 `continue-on-error: true`，唯一的分母守卫不得被卸成打印。结构断言与反例集在 `scripts/tests/test_ci_frontend_coverage.py`，改判据须连带改那里。
- **vitest 系必须同版一起升**（#486）：`vitest` 与 `@vitest/coverage-v8` 在 `package.json` 里**都精确钉**同一版本（不带 `^`）——peer 互为精确锚，一精一 caret 时任何抬高 vitest 解析的操作（`npm update`、`npm i vitest@latest`、删 lock 重装）会撞 `ERESOLVE` 或 nest 出第二份 vitest，使覆盖率数据与 CLI 版本分叉。升版 = 两包同时改 + 先跑 `npm run test`（#402 同源：工具链升级先跑其单测）；`vite` 是对等依赖而本仓库不声明，升完用 `npm ls vite vitest @vitest/coverage-v8 --depth=0` 复看。

## 4. E2E（Playwright）

E2E 的运行入口与验收命令、本地栈前置检查、种子契约的 E2E 侧消费约束、导航/定位/浮层/日历/超时的反直觉结论，以及纯测试重构的归一化形态对比，全部在 [E2E 指南](e2e/AGENTS.md)。改 `frontend/e2e/**`、`playwright.config.ts`、`backend/tests/seed_base.py`、`backend/scripts/seed_e2e.py`、`scripts/e2e_normalize.py`、`scripts/tests/` 或做纯测试重构时读那份指南。

本文件仍持有前端通用约束：双端路由与 `basePath`（§1.1）、组件复用与确认类弹窗及读侧失败态（§1.2）、日志（§1.3）、质量门禁（§2）、Vitest 单测（§3）与目检（§5）。

## 5. 目检（视觉验证）

运行前置（依赖安装、端口独占、构建锁、产物目录）与 E2E 共用，见 [E2E 指南的运行前置检查](e2e/AGENTS.md#2-运行前置检查)。


```bash
../scripts/visual-verify.sh                                              # 双端截三个流水列表（默认 E2E_ACTIVE，恒有行）
../scripts/visual-verify.sh --device mobile --path /portfolio/E2E_PORT/positions   # 参数原样转给 visual-shot.mjs
../scripts/visual-verify.sh --theme both                                 # 双端 × 浅/暗双主题（#872 PR2；dark 文件名加 -dark）
../scripts/visual-verify.sh --theme dark --scenario snapshot-delete-confirm --path /portfolio/E2E_ACTIVE/snapshots   # 打开态浮层取证
../scripts/visual-verify.sh --device mobile --theme both --scenario mobile-filter-draft --path /portfolio/E2E_ACTIVE/trades   # 移动筛选草稿 sheet 打开态
```

- **第三条验证层**：§2 门禁（lint/tsc/build）看不到运行时，§3 单测只覆盖 lib 纯函数，E2E 断言定位与文本、**不断言像素**——列宽挤压、CJK 竖排换行、双行单元格错位、结对行 `colSpan` 对不齐这类问题只有人眼看图能拦（#355 的「市场」列竖排即人眼发现、e2e 全程绿灯）。改 `components/shared/*Content.tsx` 的表格/图表列结构时按本节目检。
- `scripts/visual-verify.sh` 是 `local_stack.py visual` 的薄壳，负责独占栈与构建；也可从仓库根运行 `.venv/bin/python scripts/verify.py run visual -- <参数>` 取得结构化结果。截图参数见 `frontend/scripts/visual-shot.mjs`；托管入口的 `--out` 是新建运行目录的父目录，`--base` 由所选端口固定、不可覆盖。脚本的直接模式仍支持自选地址，但调用者自行承担资源归属。
- **视口与 E2E 同口径**：桌面 `Desktop Chrome` 1280×720、移动 `iPhone 13`（webkit），故 `--path` 只写桌面路径，靠 `src/proxy.ts` 按 UA 重定向到 `/m`（同 `portfolioPath` 的道理，不必写两条）。1280 是**保守值**——越窄越容易暴露挤压。每个 `--path` 出两张图：`*-<device>.png` 整页（fullPage）与 `*-<device>-table.png` 表格裁剪（放大读列布局）。
- **空表目检等于没目检**：优先使用恒有行的 `E2E_ACTIVE` 交易/申赎页；目检与 E2E 的库按运行隔离，不复用、不清理别的运行数据。份额变动事件在 `E2E_ACTIVE` 无种子行，需在本次独占库先造一条：`ex_date` 取晚于最新快照日的交易日、`entitlement_date` 取其前一交易日（先查 `snapshots` 与 `trading-calendar` 定日期），截图后删。**目检同样禁止对 `E2E_ACTIVE` 跑 recalculate/catch-up/generate-next**（红线正文见 [E2E 指南](e2e/AGENTS.md#1-e2eplaywright)）。
