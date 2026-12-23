# frontend/e2e/AGENTS.md — 前端 E2E 指南

> Playwright E2E 的运行入口、本地栈前置、数据约束与归一化对比；触发集合见 §3。前端通用约定（质量门禁、Vitest、目检、双端与弹窗约定）见[前端模块指南](../AGENTS.md)，业务语义见[业务规则](../../docs/reference/business-constraints.md)，种子形态归[后端指南种子节](../../backend/AGENTS.md#3-种子数据单一事实来源)，文档维护见 [AI 文档规范](../../docs/reference/documentation.md)。路径口径：`e2e/…` 相对 `frontend/`，`scripts/…` 相对仓库根。

## 1. E2E（Playwright）

### 1.1 快速路径

#### 运行与验收

- 从仓库根运行（依赖装在项目 Python 环境）：

```bash
.venv/bin/python scripts/verify.py run e2e -- \
  --backend-port 18000 --frontend-port 13000 \
  e2e/auth.spec.ts e2e/regression.spec.ts --workers 2 --retries 0
```

- 入口转调 `scripts/local_stack.py`：独占新建 SQLite、种子、认证与产物，构建并持有前后端，结束只清理自有进程；`local_stack.py e2e` 可直接用。
- **通过判据**：JSON 报告须有实际执行的非 setup 用例；只有收集、全 skip 或仅 setup 不算通过。交互调试/自定义 reporter 直接用 Playwright。
- **改一测一**：命中哪个 spec/helper 就本地跑对应 spec（`npx playwright test e2e/x.spec.ts`、`--grep`），拿不准跑目录；`verify-frontend.sh` 必过，不以 CI 替代本地验证。默认只跑影响面，全量由 CI `frontend-e2e` 兜底；lint/tsc/build 不拦水合与交互，动交互至少跑对应 spec。
- projects：setup / chromium（桌面）/ mobile（iPhone 13 webkit）。`auth.spec.ts` 必须通过（登录硬依赖）；platform-select-search 部分用例需 ≥2 平台、≥2 投资人与产品。

#### 种子、日期与隔离 code

- 登录 ADMIN/admin@2026，setup 在 `frontend/e2e/fixtures/auth.setup.ts`；storageState 按运行隔离，直跑/CI 默认 `e2e/.auth/admin.json`。
- 两个种子组合是契约：draft `E2E_PORT`（零交易，承载表单与首购激活）与 active `E2E_ACTIVE`（含首购确认、场内交易、连续快照与 1 笔 pending 交易，承载快照/持仓/编辑类）；另有 4 平台与 161017 LOF 双市场产品。
- 种子逐日编排与数值的唯一来源是[后端指南种子节](../../backend/AGENTS.md#3-种子数据单一事实来源)、`backend/tests/seed_base.py` 与 [`test_seed_contract.py`](../../backend/tests/integration/test_seed_contract.py)；改种子形态先改契约测试，本文件不复述数值。
- 日期锚定：交易日经 `/api/trading-calendar` 取「today 起最近一个交易日」，不写死年份、不假设周末、不把 `new Date()` 直接当交易日。
- 净值夹具：`seed_e2e_active` 为 `000300.OF`/`CN_OTC` 铺 D..D+4 净值，供 `trade-in-transit.spec.ts` 等自建隔离组合逐日生成快照；spec 的 `NAV` 常量与夹具一一对应，改一侧必须改另一侧，由 `test_seed_contract.py::TestE2EActiveContract` 锁定。
- spec 不得直连 E2E 库注入夹具：本地是独占 SQLite（`--database`/`E2E_DB_PATH`，已有文件拒绝），CI 跑 MySQL 且不设 `E2E_DB_PATH`；直连写法本地绿、CI 红。
- 自建组合/投资人 code 统一走 `helpers.isolatedCode`/`isolatedPortfolioCode`：按 project、`workerIndex`、retry 确定性分段，`repeatEachIndex>0` 追加裸 repeat 段；suffix 只接受纯字母入参；超 `String(20)` 直接 fail-loud。`workerIndex` 每个 project 重新计数，不能单独用。
- 不设随机 per-run nonce：`DELETE /api/portfolios/{code}` 只删 draft/closed 且零依赖行的空壳，已激活或有快照/流水/申赎的组合删不掉；残留由每次全新独占库吸收，不批量加 `afterAll` 删除（删除契约只归 `portfolio-delete.spec.ts`）。
- 每次 E2E 用全新种子库，runner 自动独占建库、不 drop 旧库；复用同一后端二跑撞 `ALREADY_EXISTS` 时重跑隔离入口，不改 code 绕开。

#### 导航、定位与 helpers 单点

- 业务 spec 一律经 `helpers.ts` 的 `gotoPortfolioDetail`/`gotoPortfolioSubpage`/`portfolioPath` 按 code 直达，不用列表 `.first()`（`list_portfolios` 无 ORDER BY，首项不确定）。
- 种子缺组合或形态退化时 helper 硬失败、不做优雅 skip；`portfolioPath` 恒为桌面路径，mobile 由 `src/proxy.ts` 按 UA 重定向 `/m`，勿写只在桌面成立的 `href^="/portfolio/"` 定位。
- 平台/产品选择框的触发器、弹层、选项行与「无数据 skip」的等待和文案统一由 helpers 持有，spec 禁止复制 `xpath=ancestor::div[@role="dialog"][1]` 与无数据文案；「首行 waitFor 失败即 skip」与「读全量后按条数 skip」是两种触发条件，不要互改。
- 浮层开合走 `openPopover`/`settlePopovers`；日历选日与本地日期走 `pickCalendarDay`/`toISODate`（按 `data-day="yyyy-MM-dd"` 选完整 ISO 日），机制见 [1.2 失败模式](#12-失败模式)。
- 日历 helper 例外：`share-change-cash-pay-date.spec.ts` 的同名 `pickDay` 刻意不并（点击前多 `toBeEnabled` 断言，合并会改语义）；`datepicker-in-dialog.spec.ts` 按月内日定位（`data-day$="-18"`）不属此规则。Radix PopoverContent 自带 `role="dialog"`，作用域一律用 `dialogByTitle`，勿再嵌套 `getByRole("dialog")`。
- Dialog 内 DatePicker 必须传 `id` 并配 `<Label htmlFor>`，E2E 用 `dlg.locator("button#<id>")` 定位（既有 `#trade_date`/`#cash_confirm_date`/`#cash-update-date`）；缺 id 只能落文案正则加 `.first()`，多改日用例会取错按钮，缺 `htmlFor` 时 `getByLabel` 不可用。
- `eslint.config.mjs` 的 `locatorContractSelectors` 只作用于 `e2e/**/*.ts`，禁三类定位：lucide 图标类名、xpath 内按 class 匹配祖先/后代、Tailwind 工具类；要锚点就在组件补 `data-testid`。日历 `rdp-day_button` 是库公开类名、不在拦截面，真锚点是 `data-day`。
- 主题测试 `theme.spec.ts` 断 computed style：用 `addInitScript` 写 `localStorage.theme`（next-themes 存裸字符串）、`emulateMedia({ colorScheme })` 切系统档；light golden 表（33+1 token）与 `globals.css :root` 同源，改 light 值同批改 golden；危险载体类名正则锚定独立 token `/(?:^|\s)bg-destructive-solid(?:\s|$)/`（裸子串会误命中 hover 变体）。

#### skip 纪律与共享种子红线

- `test.skip` 只允许两类条件：① 条件性数据缺失（平台数 <2、无平台/产品数据、LOF 双市场种子缺失）；② 合法端专属——功能确实缺、或输入设备语义缺（如移动端无物理键盘）。双端镜像用例应去重而非 skip，文案须点名镜像用例；「桌面断言仅针对桌面项目」这句文案禁用。
- 「移动端无此页/路由」是待证前提：桌面/移动共用 `components/shared/*Content.tsx` 与同一 Dialog，`variant` 多只改布局；移动路由以 `src/app/m/portfolio/[code]/` 为准，筛选栏先经 `openFilterPanelIfMobile` 展开再做同断言。
- 禁止对共享 `E2E_ACTIVE` 跑 recalculate/catch-up/generate-next：固定快照与可编辑窗口是契约；`auto_confirm` 不确认调仓，到期 pending 调仓会阻断推进，此类场景自建隔离组合。改种子对照各 `e2e/*.spec.ts` 头部「数据说明」与 `test_seed_contract.py`。

### 1.2 失败模式

#### 服务、端口与压测

- 被测前端是 production standalone（`node .next/standalone/server.js`），不是 `npm run dev`：dev 按需编译竞态是历史 flaky 根因。runner 设 `E2E_SERVER_MANAGED=true` 时 Playwright 不另起服务；否则 `webServer` 从 `use.baseURL` 派生端口，`reuseExistingServer:false`，禁止复用已监听服务；二跑撞 `ALREADY_EXISTS` 按 §1.1 处理。
- 压力复现：

```bash
.venv/bin/python scripts/verify.py run e2e -- --repeat-each 10 --workers 2 --retries 0 e2e/platform-detail.spec.ts
```

- 完整 spec ×10 会超过 `scripts/local_stack.py` 写死的 900s 上限，按 `--shard=<N>/4` 拆四段（每段全新栈/库，N=1..4）：

```bash
.venv/bin/python scripts/verify.py run e2e -- --shard=<N>/4 --repeat-each 10 --workers 2 --retries 0 e2e/platform-detail.spec.ts
```

- 推荐码长最坏 20 位（`E693INV` 7 + tag 1 + 固定段 11 + repeat 1）；`--repeat-each ≥ 11` 时 repeat 段两位、最坏 21，由 helper fail-loud。撞码之外的失败是真实信号：不得 skip、删断言、放宽超时或加固定 sleep 掩盖，留证开 issue。

#### 浮层、日期、toast 与超时

- **浮层点击被吞**：Radix `DismissableLayer` 关闭中仍监听 document pointerdown，会吞掉紧接着打开下一浮层的点击；仓内无退出动画（未装 `tailwindcss-animate`），同步点是 popper 容器卸载，不要归因动画或裸 `waitFor()`（白烧 actionTimeout 10s），走 `openPopover`/`settlePopovers`。
- **弹窗输入随 loading 换树**：确认弹窗 loading 取 `isLoading || isFetching`，`ConfirmInfoDialog` 内容区是定长两槽（状态分支 + `inputSlot`）；会进 preview query key 的新输入挂 `inputSlot`、不挂 `children`；勿再引入 `settlePreview` 类等文案消失的文本谓词（不可见字符串谓词永不满足时会静默烧满超时）。
- **时区错位（本地红、CI 绿）**：测试算日期禁用 `toISOString().slice(0,10)`（UTC 切日），用 `toISODate`（与组件 `toDateOnly()` 同时钟）；UTC+8 机器 00:00–07:59 会少算一天，CI 容器为 UTC 故恒绿。
- **modal 内 toast 定位 0 命中**：modal 打开时 Radix 把外部子树置 `aria-hidden`，`getByRole` 走无障碍树，`toastByTitle` 故找不到 app root 的 `toast-card`；此时用 `page.getByTestId('toast-card').filter({ hasText: 标题 })`，`toastByTitle` 只在无 modal 时用。识别特征：not found 且失败快照 a11y dump 只剩 dialog。
- **超时三层**：`actionTimeout` 兜 locator 动作、`locator.waitFor()`、`waitForRequest/Function`；`navigationTimeout` 兜 `goto`/`waitForURL`；断言轮询归 `expect.timeout`。数值以 `frontend/playwright.config.ts` 注释为唯一正文；三层互不覆盖且须小于用例总预算（fixture 缺省 0 会先短路）；`page.request.*` 独立恒 30s 不在覆盖内；新增上界同步 config 注释台账。
- spec/helper 显式 `{ timeout: N }` 保持不动：skip 点 10s 是语义，`openPopover` 的 `3_000` 探针必须小于 project 动作上界；spec 级 `test.setTimeout(90_000/120_000)` 同理保留，project 放宽不改写它们。
- **mobile webkit stable 抖动**：点击前可动性检查要求连续两帧 bounding box 不变，webkit 在页面 settle 后却不主动产帧；低核数下 `--workers=2` 抢 CPU 使帧间隔达秒级，长链路耗尽在某次点击的 stable 等待（停在 `waiting for ... stable`），`--workers=1` 全绿且失败集合漂移；chromium 无此问题。处置：等待条件没错，不重试、不删断言、不改等待，只在 playwright.config 的 mobile project 单点放宽三层预算（chromium 保持全局值）。
- 排查先看 trace 的 screencast 帧间隔与 stable 耗时，勿先怀疑浮层吞点击；capture 以 `--trace retain-on-failure` 采集，`trace.zip` 随 `Upload failure evidence` 上传（缺省 `on-first-retry` 在 `--retries 0` 不产 trace）。mobile 降并发尚未落地，`scripts/tests/test_ci_e2e_compare.py` 仍钉 `--workers=2` 与 trace；残余抖动不得用 retries、删断言或 sleep 掩盖。

### 1.3 归一化

纯测试重构（helper 收敛、skip 复核等）须验证 pass/skip 形态未变；触发路径、TSV 判据、本地比对与 CI compare 重跑语义统一见本文 §3，本小节不复制。

## 2. 运行前置检查

E2E 与[目检](../AGENTS.md#5-目检视觉验证)共用 `scripts/local_stack.py` 的独占栈前提。

- 平台：`local_stack.py` 依赖 `fcntl`/`os.killpg`，仅支持 POSIX（Linux/macOS/WSL），Windows 原生用 WSL 或 CI；`verify.py plan`/`run env` 懒加载 local_stack，跨平台可用；Windows 未实跑不写通过。
- 预装当前 worktree 的后端依赖、前端 lockfile 依赖与 Playwright 浏览器，runner 不自动安装。
- 端口被占用即拒绝：不因 cwd 相同或 HTTP 200 复用服务，不杀未知进程；并行 worktree 显式换 `--backend-port`/`--frontend-port`。
- `verify-frontend.sh` 与 runner 共用构建锁至服务退出；构建失败不启动旧 `.next`；构建期 `API_BASE_URL` 固定本次后端、`NEXT_PUBLIC_API_URL` 置空。日志/DB/认证/截图留在本次产物目录（默认 `.cache/verification/`），不作下次缓存。

## 3. 归一化对比（纯测试重构验证）

纯测试重构 PR 由 CI `e2e-compare` 系 job 验证 pass/skip 形态未变；判定本体 `scripts/e2e_morph_compare.py`，单测 `scripts/tests/test_e2e_morph_compare.py`。

- **触发**：改动命中 `frontend/e2e/**`、`frontend/playwright.config.ts`、`backend/tests/seed_base.py`、`backend/scripts/seed_e2e.py`、`scripts/e2e_normalize.py`、`scripts/e2e_morph_compare.py`、`scripts/tests/`（检测在 `ci.yml` changes job；workflow 文件不在路径触发内，但 CI 策略要求改 workflow 时跑 `scripts/tests`）。
- **两侧同源**：baseline/candidate 各跑全量 E2E；baseline 侧删 `frontend/e2e` 后按 base 与 head 的分叉点检出，唯一变量是 e2e 目录，src 改动两侧同等可见。compare 出现 baseline-only 整份缺失先查分支是否落后 base（`git merge-base`），落后时 capture 打 notice。
- **判定列**：形态列（`spec`/`project`/用例标题/skip 文案/是否 skip）必须零差异，差异硬 fail；预期形态变化（增删用例、调 skip）给 PR 打 `e2e-morph-expected` 标签，labeled 重跑后转 warning 放行，标签用完即摘（长期挂载被 `.github/workflows/label-hygiene.yml` 巡检点名）。裸 `test.skip()` 翻转计入形态列；结果列差异与两侧 unexpected 清单只进 Step Summary 与 `::warning::`，不阻断。
- **CI 耦合守门**：compare 与 CI 的全部耦合（标签豁免与 rc 分档、`ci-ok.needs`、artifact 前缀、capture 参数、分叉点 SHA 引号等）由 `scripts/tests/test_ci_e2e_compare.py` 钉住；改 `ci.yml`/`e2e-stack.yml`/对比脚本必须同步它。
- **栈与账号**：`frontend-e2e` 与 capture 共用 reusable workflow `.github/workflows/e2e-stack.yml`（`workflow_call`，差异仅入参）；caller 的 `uses:` job 上禁写 `services`/`timeout-minutes`/`env`（GitHub 硬约束，见该 workflow 头注释）。栈内 MySQL 用与库同名的最小权限账号，口径见 [`scripts/tests/test_ci_mysql_account.py`](../../scripts/tests/test_ci_mysql_account.py)；本地 `run_e2e_backend.py` 用独占 SQLite，不受此约束。
- **flaky 可见性**：主 job 保留 `retries:2` 并追加 JSON reporter，`scripts/e2e_flaky_summary.py` 把 flaky 清单写进 Summary 并发 warning（单测 `scripts/tests/test_e2e_flaky_summary.py`）；成功但缺 JSON 以 `--require-input` 判红，E2E 已红时缺产物只 warning。
- **采集与 TSV**：capture 固定 `--retries=0 --workers=2 --trace retain-on-failure`（retry 会把 flaky 洗成 passed、扭曲形态对比）；归一化用 `scripts/e2e_normalize.py`，JSON reporter 形态由 `scripts/tests/test_e2e_normalize.py` 锁定，Playwright 升级后先跑该单测。TSV 六列 `[spec, project, 用例标题, status, 结果, skip 文案]` 按行排序、滤除 setup；第 4 列 `tests[].status` ∈ `expected|unexpected|flaky|skipped`（无 `passed`），第 5 列 `results[-1].status` ∈ `passed|failed|skipped|timedOut`。
- **已知噪音**：两个 capture 跨 0 点起跑会因 `seed_e2e_active` 的 `date.today()` 锚点不同产假 diff，重跑即愈。
- **本地比对**：两份 worktree 用相同应用代码、仅 e2e 目录不同，各按 §1.1 起隔离栈（第二份换端口，归一化传 `--side candidate`），再归一化并比对；测试失败仍看本次 JSON，缺报告不当空结果：

```bash
python3 scripts/e2e_normalize.py --input <产物目录>/playwright.json \
  --output <产物目录>/rows.tsv --projects chromium,mobile --side baseline
python3 scripts/e2e_morph_compare.py --base <baseline>/rows.tsv \
  --candidate <candidate>/rows.tsv   # 形态差异 rc=1，结果差异仅 warning
```

- **重跑语义**：capture 失败导致 compare 被 skip 时不能单独 rerun compare（GitHub 返回 cannot be rerun），须重跑失败的 capture job（级联带起 compare 与 CI OK）或整 run 重跑。
