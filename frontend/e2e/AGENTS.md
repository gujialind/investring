# frontend/e2e/AGENTS.md — 前端 E2E 指南

> 本文件持有 Playwright E2E 的运行入口、本地栈前置检查、E2E 侧的数据消费约束与归一化形态对比。**触发条件**：改 `frontend/e2e/**`、`frontend/playwright.config.ts`、`backend/tests/seed_base.py`、`backend/scripts/seed_e2e.py`、`scripts/e2e_normalize.py`、`scripts/e2e_morph_compare.py`、`scripts/tests/`，或做纯测试重构。前端通用约束（双端 `basePath`、确认类弹窗走 preview、读侧失败态单点、质量门禁、Vitest 单测、目检）仍在[前端模块指南](../AGENTS.md)，本文件不复述；业务语义链接[业务规则](../../docs/reference/business-constraints.md)对应领域，不在此另写一份；种子形态的正文归[后端指南的种子数据节](../../backend/AGENTS.md#3-种子数据单一事实来源)。文档维护遵循 [AI 文档规范](../../docs/reference/documentation.md)。路径口径与迁出前一致：`e2e/…` 相对 `frontend/`，`scripts/…` 相对仓库根。

## 1. E2E（Playwright）

> 本节按查阅场景分三个小节：[1.1 快速路径](#11-快速路径)（正常跑 E2E 的最短步骤、前置与编写约定）、[1.2 失败模式](#12-失败模式)（已知易失败点、平台差异与排查入口）、[1.3 归一化](#13-归一化)（纯测试重构的 pass/skip 形态对比，正文在 §3）。

### 1.1 快速路径

#### 最短运行步骤与通过判据

从仓库根使用已安装项目依赖的 Python 环境运行（#619）：

```bash
.venv/bin/python scripts/verify.py run e2e -- \
  --backend-port 18000 --frontend-port 13000 \
  e2e/auth.spec.ts e2e/regression.spec.ts --workers 2 --retries 0
```

- 统一入口调用 `scripts/local_stack.py`：每次新建 SQLite、种子、认证与产物，构建并持有前后端，结束时只清理自己启动的进程；不需另开后端终端。直接调用 `local_stack.py e2e` 仍可用。
- **通过判据**：JSON 报告须有实际执行的非 setup 用例；只有收集、全部跳过或仅 setup 不算通过。交互调试、自定义配置与 reporter 请直接用 Playwright，不作为该入口的验证结果。
- **本地默认只跑影响面 spec，全量由 CI 兜底**（`frontend-e2e` job 合入前强制跑全套）：可用 `npx playwright test e2e/regression.spec.ts` 或 `--grep "关键词"` 圈定；质量门禁（`verify-frontend.sh`）仍必须本地过，影响面拿不准就宁宽勿窄。
- 门禁只是静态层（lint/tsc/build），**运行时行为（水合、API 联调、交互流程）只有 E2E 能拦**（历史 P0 均如此）。CI 种子含 draft `E2E_PORT` 与 active `E2E_ACTIVE` 两个组合，快照/持仓/编辑交易类用例在 CI 真跑（#354 前因只有 draft 组合而恒 skip）——动交互流程的改动至少要本地跑对应 spec。
- **projects**：setup / chromium（桌面）/ mobile（iPhone 13 webkit）。`auth.spec.ts` 三用例必须通过（登录是硬依赖）；platform-select-search 部分用例还需 ≥2 平台/≥2 投资人/产品。端专属用例只剩上述两类合法理由与「镜像去重」（platform-select-search 用例 7 / 13 互为镜像），另一端 skip 属预期。

#### 种子数据、日期锚定与隔离 code

- **登录与 storageState**：ADMIN/admin@2026（`auth.setup.ts`，本地 runner 的 storageState 按运行隔离，直接运行/CI 默认 `e2e/.auth/admin.json`）。
- **两个种子组合是契约**：draft `E2E_PORT`（零交易/申赎/快照，承载表单交互与首购激活类用例）+ active `E2E_ACTIVE`（#354：首购确认 + 已确认场内交易 + 连续 2 日快照 + 1 笔 pending 场内交易，承载快照/持仓/编辑交易类用例）；另有 4 平台 + 产品（含 161017 LOF 双市场种子）。
- **种子正文的唯一归属**：逐日编排与完整形态归[后端指南的种子数据节](../../backend/AGENTS.md#3-种子数据单一事实来源)，净值夹具数值归 [`seed_base.py`](../../backend/tests/seed_base.py) 与 [`test_seed_contract.py`](../../backend/tests/integration/test_seed_contract.py)；实现与契约断言同在这两个文件——改形态先改契约测试，本文件不复述数值。
- **日期锚定**（#468）：交易日经 `/api/trading-calendar` 取「today 起最近一个交易日」，不写死年份、不假设周末、不以 `new Date()` 直接当交易日（日历终点随 today 滚动，固定日期会随时间失效）。
- **净值夹具的 E2E 侧执行约束**（#493）：快照严格取价，故 `seed_e2e_active` 为 `000300.OF`/`CN_OTC` 铺 D..D+4 一段净值，供自建隔离组合的 spec（`trade-in-transit.spec.ts`）逐日生成快照；**净值口径与 spec 的 `NAV` 常量一一对应，改一侧必须改另一侧**，种子侧由 `test_seed_contract.py::TestE2EActiveContract` 锁定。
- **spec 不得直连 E2E 数据库注入夹具**：本地是独占 SQLite（路径见本次产物目录；直接启动可传 `--database` / `E2E_DB_PATH`，已有文件拒绝），CI 的栈跑 **MySQL**（`e2e-stack.yml`）且从不设 `E2E_DB_PATH`，直连写法本地绿、CI 红。
- **隔离 code 单点生成**：自建组合/投资人 code 统一经 `helpers.isolatedCode` / `isolatedPortfolioCode` 生成，确定性区分 project（`testInfo.project.name`）、`workerIndex`、`retry`，`repeatEachIndex > 0` 时在末尾追加裸数字 repeat 段。
  - `workerIndex`/`parallelIndex` 每个 project 内重新计数，只用它会与另一端/重试撞主键；`--retries 0` 时同 worker 的 project/worker/retry 不变，只有 repeat 段能区分 `--repeat-each` 迭代。
  - suffix 只允许纯字母标记（空串允许）且必须经入参传入；最终 code 超过 `Portfolio.code` / `Investor.code` 的 `String(20)` 时 helper 直接 fail-loud。
- **不设随机 per-run nonce**（#551 的定案仍有效，与确定性 repeat 段不同类）：#820 起 `DELETE /api/portfolios/{code}` 可删除「draft/closed 且零依赖行」的空壳，但已激活、产生快照/流水/申赎行的组合仍删不掉；残留继续由「每次 verify 全新独占库」吸收，不给写账夹具批量加 `afterAll` 删除（删除契约只归 `portfolio-delete.spec.ts`）。
- **每次 E2E 必须使用全新种子库**：本地 runner 自动独占创建新库，不 drop 或删除旧库；直接复用同一后端二跑会撞 `ALREADY_EXISTS`，处置见 [1.2 失败模式](#12-失败模式)。

#### 导航、定位与 helpers 单点

- **按 code 直达，不再 `.first()`**（#354）：所有业务 spec 经 `e2e/helpers.ts` 按组合 code 导航（`gotoPortfolioDetail` / `gotoPortfolioSubpage` / `portfolioPath`），不再经组合列表 `.first()`——`list_portfolios` 无 ORDER BY，新增组合后「首个」不确定。
- **两个组合是种子契约：缺组合或形态退化即硬失败，helper 不做优雅 skip**（旧惯例下种子退化会让用例在 CI 静默全 skip、覆盖无声蒸发，正是 #354 要消除的）。
- `portfolioPath` 恒返回桌面路径，mobile project 靠 `src/proxy.ts` 按 UA 重定向到 `/m`，结构性消除 `href^="/portfolio/"` 类只在桌面成立的定位。
- **选择框弹层交互一律走 `e2e/helpers.ts`**（#372）：平台/产品选择框的触发器、弹层、选项行与「无数据优雅 skip」的等待+文案由 helpers 单点持有，spec 内禁止再复制 `xpath=ancestor::div[@role="dialog"][1]` 与「环境中没有平台/产品数据」文案——三份拷贝曾各自漂移（同一批产品选项行，一处按 Tailwind `div.cursor-pointer`、两处按 `data-testid="product-option"` 定位）。
- **注意两种 skip 触发条件不要互相改写**：「首行 waitFor 失败即 skip」与「读全量后按条数 skip」不同（platform-select-search 用例 6/10 属后者）。
- **浮层（Radix Popover / 日历弹层）的开合一律经 `openPopover` / `settlePopovers`**（#524），禁止裸 `trigger.click()` + 裸 `waitFor()`；机制与吞点击症状见 [1.2 失败模式](#12-失败模式)。
- **日历选日与本地日期一律走 `helpers.ts` 的 `pickCalendarDay` / `toISODate`**（#640 U-2/U-4/S-2）：按完整 ISO 日选日的实现（`data-day="${yyyy-MM-dd}"`）曾有 4 份同形拷贝，本批收敛为 helpers 单点——消掉 platform-detail 的 `pickDialogDay`、trade-in-transit 的 `pickDay`、trade-buy-amount-linkage 的 `selectTradeDate`。
- **日历 helper 的例外台账（规则成立但仍有例外，勿据「一律」推定全仓无拷贝）**：
  - ① `share-change-cash-pay-date.spec.ts` 的 `pickDay` 同为 ISO 口径而**刻意未并**，两处仅剩「点击前额外断言 `toBeEnabled`」的差别（翻页基准已在 2026-11-02 CI 红后统一为控件当前值），合并会改测试语义。
  - ② `datepicker-in-dialog.spec.ts` 按「当月某日」定位（`data-day$="-18"`），不属本规则面。
  - 漂移出来的那份正是多套一层 `getByRole("dialog")` 的——**Radix `PopoverContent` 自带 `role="dialog"`**，故①在已取得的 dialog 上再套 `getByRole("dialog")` 恒为 0 命中（弹层内没有第二个 dialog），②日历开着时 `page.getByRole("dialog")` 命中 2 个。作用域一律取 `dialogByTitle`。
- **Dialog 内的 DatePicker 必须传 `id` 并配 `<Label htmlFor>`，E2E 按 `dlg.locator("button#<id>")` 定位**（#640 N-2）：`DatePicker` 的 `id` 透传到触发按钮（`ui/date-picker.tsx`），仓内既有形态是 `#trade_date` / `#cash_confirm_date` / `#cash-update-date`。缺 id 时测试只能落到文案正则 `/选择日期|\d{4}-\d{2}-\d{2}/` + `.first()`——「已存在覆盖」状态下新增改日用例会一次命中多个 button 而静默取错；无 `htmlFor` 的 `<Label>` 还是无主标签，`getByLabel` 直接不可用。
- **定位器契约由 eslint 结构性拦截**（#382）：`e2e/**/*.ts` 作用域的 `no-restricted-syntax`（`eslint.config.mjs` 的 `locatorContractSelectors`）禁止三类写法——按 lucide 图标类名定位、在 xpath 里按 class 匹配祖先/后代、按 Tailwind 工具类定位；需要锚点就在组件侧补 `data-testid`。
  - 此前所有 `no-restricted-syntax` 块都是 `src/**` 作用域，结构上覆盖不到 e2e/，而 #217 是以「grep 零残留」验收的、从无机器保障，故残留长期存在。库公开类名 API 不在拦截面内（datepicker 的 `rdp-day_button` 真正锚点是 `data-day` 属性，勿改）。
- **主题守卫（#872 PR2）**：`e2e/theme.spec.ts` 断 computed style 而非像素；偏好注入用 `page.addInitScript` 写 `localStorage.theme`（next-themes 存裸字符串），系统档用 `page.emulateMedia({ colorScheme })` 中途切换断即时生效；light golden 表（33+1 token 声明字符串）与 `globals.css :root` 同源，改 light 值必须同批改 golden 并走口径决策。危险载体断言正则锚定独立 token `/(?:^|\s)bg-destructive-solid(?:\s|$)/`（未锚定会命中 hover 变体子串，#874 复审定案）。

#### skip 纪律与共享种子红线

- **`test.skip` 只留给真正条件性数据与两类合法端专属**：平台数 < 2、无平台/产品数据、LOF 双市场种子缺失；端专属仅「功能确实缺」「输入设备语义缺」两类（见下条 #371）。「同一控件两端各测一次、互为镜像」属去重、不是端专属理由，skip 文案须点名镜像用例。
- **「移动端无此页/无此路由」不是端专属理由，是待证前提**（#371）：`components/shared/*Content.tsx` 桌面/移动共用同一组件与同一 Dialog，`variant` 一般只改栅格列数、筛选栏折叠与控件宽度，故桌面断言多能 1:1 移植；移动路由是否存在以 `src/app/m/portfolio/[code]/` 为准，不靠印象。
- 曾有两处据此丢弃移动端覆盖（`datepicker-in-dialog` 用例 6 的 `if (!isMobile)`、`platform-select-search` 用例 11 的 `test.skip`），实测路由存在、放开后双端直接通过——覆盖无声蒸发了很久，而两端都是绿的。
- 合法的端专属 skip 只有两类：**功能确实缺**（移动端 positions 子页无现金转移入口——经共享组件获得的现金转移 Dialog 双端可用、不在此类）、**输入设备语义缺**（移动端无物理键盘）。
- #383 已把剩余 9 处「桌面断言仅针对桌面项目」skip 逐条复核完毕，**前提全为假**：5 处表单类（platform-select-search 用例 2/3/4/5/10）双端共用同一 Dialog，直接删 skip；4 处筛选栏类（用例 1/8/9/12）经 `helpers.openFilterPanelIfMobile` 展开移动端折叠面板后双端同断言；该 spec 端专属 skip 只剩用例 6/7/13。**「桌面断言仅针对桌面项目」这句文案自此不得再出现**——要 skip 就点名是哪一类合法理由，否则等于把未证前提写进代码。
- **禁止对共享 `E2E_ACTIVE` 跑 recalculate/catch-up/generate-next**：固定快照与可编辑窗口是种子契约，不用于推进/重算测试；auto_confirm 不确认调仓，到期 pending 调仓会阻断推进，相关场景须自建隔离组合。改种子时对照 `e2e/*.spec.ts` 头部「数据说明」注释与 `backend/tests/integration/test_seed_contract.py`。

### 1.2 失败模式

#### 被测服务形态、端口与数据库归属

- **被测前端是 production standalone**（`node .next/standalone/server.js`），**不是 `npm run dev`**——dev 按需编译竞态是历史 flaky 根因（issue #171）。本地 runner 持有服务并设置 `E2E_SERVER_MANAGED=true`，Playwright 不另起服务；直接运行与 CI 未设置该标记时仍由 Playwright `webServer` 启动，端口从 `use.baseURL` 派生，禁止复用已监听服务。
- **复用同一后端二跑撞 `ALREADY_EXISTS`**：每次 E2E 必须使用全新种子库；本地 runner 自动独占创建新库，不 drop 或删除旧库。撞码后应重新运行隔离入口，不改 code 绕开。
- **spec 直连数据库注入夹具会本地绿、CI 红**：本地是独占 SQLite（`--database` / `E2E_DB_PATH`，已有文件拒绝），CI 栈跑 MySQL 且从不设 `E2E_DB_PATH`；规则全文见 [1.1 种子数据与隔离 code](#种子数据日期锚定与隔离-code)。

#### `--repeat-each` 压力复现、900s 上限与码长守门

- **压力复现命令**（可复制）：

```bash
.venv/bin/python scripts/verify.py run e2e -- --repeat-each 10 --workers 2 --retries 0 e2e/platform-detail.spec.ts
```

- 完整 `platform-detail.spec.ts` ×10 本地会超过 `scripts/local_stack.py` 写死的 900s 上限（单次只能跑完一部分），完整 spec 须拆 4 段（每段全新栈与新库），`N=1..4`：

```bash
.venv/bin/python scripts/verify.py run e2e -- --shard=<N>/4 --repeat-each 10 --workers 2 --retries 0 e2e/platform-detail.spec.ts
```

- 推荐值下最坏码 `E693INV` 7 位 + tag 1 位 + 固定段 11 位 + repeat 1 位 = 20；`--repeat-each ≥ 11` 会使 repeat 段变 2 位、最坏 21 位并由内置守门 fail-loud（本单不启用日期压缩腾位）。
- **repeat 撞码之外的失败是真实信号，不得 skip、删断言、放宽超时或加固定 sleep 掩盖**，保留证据另开 issue。

#### 浮层点击被吞与预览同步点

- **浮层开合禁止裸 `trigger.click()` + 裸 `waitFor()`**（#524）：Radix `DismissableLayer` 在关闭过程中仍监听 document pointerdown，会把紧接着「打开下一个浮层」的那次点击整口吞掉（CI 形态对比 `--retries=0` 连红 5 次的根因）。
- 本仓未装 `tailwindcss-animate`，弹层没有退出动画可等，同步点就是 popper 容器整棵卸载——**别把归因写成动画**。裸 `waitFor()` 现只受全局 `use.actionTimeout`（#551 设为 10s）兜住——被吞一次仍白烧 10s 预算，故浮层开合仍须走 `openPopover` / `settlePopovers`。
- **弹窗内的用户输入不得随预览 loading 分支换树路径**（#551 方案 A）：确认类弹窗的 loading 取 `isLoading || isFetching`（预览值即确认值，后台 refetch 也算加载中），`ConfirmInfoDialog` 因此把内容区做成**定长两槽**（状态分支 + `inputSlot`），三态下输入块同父同索引、跨态复用实例。
- 曾经的拐棍 `settlePreview`（测试侧等文案消失）已随之退役——**不要**再引入同类文本谓词同步点：它是 page 外不可见的字符串契约，谓词一旦永不满足就每次静默烧满超时。新增会进 preview query key 的输入时，一律挂 `inputSlot`，不要挂回 `children`。

#### 日期的时区错位（本地显形、CI 恒绿）

- 测试侧算日期**禁用 `toISOString().slice(0,10)`**（按 UTC 切日），必须用 `toISODate`（本地口径，与组件侧 `toDateOnly()` 同一时钟）。
- 混用会在 TZ=UTC+8 的机器上于 00:00–07:59 让「算出的写入日」比页面少一天，工作日早晨必红；CI 容器是 UTC，**这类错开在 CI 恒绿、只在本地显形**（#640 第四轮把剩余 2 份逐字拷贝改为导入、并消掉 `portfolio-holdings-view` 的 UTC 切片，e2e 侧现无残留）。

#### modal Dialog 内 toast 的 role 0 命中

- **modal Dialog 开着时，按 `role` 定位 toast 必然 0 命中**（#640 实测）：Radix modal Dialog 把 portal 之外的其余子树置 `aria-hidden`，而 `getByRole` 走**无障碍树**——挂在 app root 的 `toast-card` 此刻对 `toastByTitle` 完全不可见，DOM 口径的 `getByTestId('toast-card')` 却照常命中。
- 所以在 Dialog 内提交/撤销后断 toast，写 `page.getByTestId('toast-card').filter({ hasText: 标题 })`；`toastByTitle` 只用于**没有 modal Dialog 开着**的时机（如 `generateSnapshot` 弹窗已关闭后）。
- 误用表现为「element(s) not found」红在一个其实正确的产品行为上，且失败快照的 a11y dump 里只剩 dialog 本身——这是识别该根因的特征。

#### 超时三层与 mobile webkit stable 抖动

- **超时上界分三层，覆盖面别记混**（#551、#665、#958）：`playwright.config.ts` 的 `use.actionTimeout` 兜住 **locator 动作、`locator.waitFor()`、`page.waitForRequest()` 与 `page.waitForFunction()`**（mobile project 单点放宽，理由见下条 #763）；`use.navigationTimeout` 兜住**导航（`goto`/`waitForURL`）**；断言轮询（`expect(...)`/`toHaveAttribute` 等）归 `expect.timeout`（mobile 单独放宽）。
- **具体数值与完整理由于 `playwright.config.ts` 注释持有**（#1060：数值以该注释为唯一正文，本条只留三层结构与判据，两处不一致时以 config 注释为准）。
- 三者**互相不覆盖**，动作/导航上界必须保持小于所属 project 的用例总预算，否则又退化成「撞总超时、报错指不到卡在哪一步」（#665 的成因正是该 fixture 缺省 **0 = 无上界**，且它会在回落到 actionTimeout 之前先短路，放宽动作上界救不了卡住的导航）。
- **不在上述覆盖面内**：① `page.request.*`（自带独立的 `TimeoutSettings`，恒 30s，数据准备不受影响）；② 新增上界时更新 `playwright.config.ts` 注释里的台账（正文归该注释，本条不复述数值），否则注释会变成反向误导。
- helpers 与 spec 里的显式 `{ timeout: N }` **保持不动**：skip 触发点的 10s 是语义而非兜底，`openPopover` 的 `3_000` 探针必须严格小于该 project 的动作上界——两者的关系要在代码里看得见。新写用例时不要再靠「记得传 timeout」，但也不要把显式值删成依赖全局。
- **mobile webkit 的点击「stable」等待按帧率计费，长链路须按 project 放宽预算**（#763）：Playwright 点击前的可动性检查要求连续两帧 bounding box 不变，而 webkit 在页面 settle 后**不再主动产帧**（trace 里 screencast 帧在最后一次渲染后归零）；低核数机器上 `--workers=2` 让 chromium worker 与 mobile worker 抢 CPU，单帧间隔被拉到秒级（实测 1.76s / 1.88s，空闲时约 32ms），动作多的长链路累计把用例预算耗尽在**某一次点击中途**——报错停在「waiting for element to be visible, enabled and stable」一行、点击自身 timeout 没机会触发，单跑 `--workers=1` 则全绿、失败集合还会漂移。chromium 的帧调度不依赖页面有无视觉变化，故同条件不抖。
- **处置口径**：等待条件本身是对的、慢的是帧，所以不重试、不删断言、不改等待条件，只按 project 放宽预算；chromium 仍受原预算约束，桌面端慢回归照样红。
- **#958 起改为单点放宽**：`playwright.config.ts` 的 mobile project 三层均按 project 放宽（三个现值见该文件注释，此处不复述；chromium 三层全保持全局值），不再逐 spec 复制 `mobileTimeout` 助手——#763 当时只覆盖 `trade-in-transit`，且只放宽用例总预算，同族其余 spec 的内层等待从未放宽，正是 #958 在 PR #951 连红 6 轮的遗留缺口。
- **判据（PR #951 第 6 轮采集 run `45869732853`）**：失败点是 `locator.click` / `page.waitForRequest: Timeout 10000ms exceeded` 与 `toHaveAttribute ... Timeout: 5000ms`，即被动作/断言上界卡住——只放宽总预算在这类失败上没有机会生效，故必须放宽内层，三层同时放宽才自洽。
- spec 内显式 `test.setTimeout(90_000/120_000)` 仍覆盖 project 值、保持不动（`trade-in-transit` / `display-config-dialog` / `portfolio-subset-switch` 的 `mobileTimeout` 助手因此保留）；同理 spec 内显式 `{ timeout: N }`（如 `cash-flows.spec.ts` 中弹窗与断言的 `10_000`）保持原值，project 放宽不会改写它们；引用具体等待时写所在 test/动作，不写易漂移的绝对行号。
- **排查此类抖动先看 trace 的 screencast 帧间隔与 stable 等待耗时**，别先怀疑 #524 吞点击回来了——capture 侧已显式加 `--trace retain-on-failure`（`e2e-stack.yml` 的采集步；配置缺省 `on-first-retry` 在 `--retries 0` 下不产 trace，这是 #958 的证据缺口），失败样本的 `trace.zip` 随既有 `Upload failure evidence` 上传。
- **尚未落地**：capture 侧 mobile 降并发/串行（#958 方向 3）须先读到 trace 结论再定，`test_ci_e2e_compare.py` 仍钉 `--workers=2` 与 `--trace retain-on-failure`；残余抖动未归零时不得用 retries、删断言或固定 sleep 掩盖。

### 1.3 归一化

纯测试重构（如 #372 helper 收敛、#371/#383 skip 复核）须验证 pass/skip 形态未变；触发路径、形态列零差异/结果列只披露的判据、本地 `e2e_normalize.py` / `e2e_morph_compare.py` 比对步骤与 CI compare 重跑语义，统一见下文 [§3 归一化对比（纯测试重构验证）](#3-归一化对比纯测试重构验证)，本小节不复制。

## 2. 运行前置检查

本节是 E2E 与[目检](../AGENTS.md#5-目检视觉验证)共用的本地栈前提——两者都经 `scripts/local_stack.py` 起独占栈。

**平台口径（#861）**：`local_stack.py` 依赖 `fcntl` 与 `os.killpg`（POSIX-only），故 `contract`/`e2e`/`visual` 以 **POSIX（Linux/macOS/WSL）** 为准；Windows 原生不支持这三项，改用 WSL 或 CI。`verify.py plan`/`run env` 经懒加载（#861，`owned_process` 推迟到调用时才导入 `local_stack`）不依赖 fcntl，跨平台可用。Windows 本地实跑（`plan` 与 `run env` 退出码）按 #861 的定案为**显式豁免**——Windows 非主力开发平台，验证入口以 Linux/POSIX 与 CI 为准，未实跑不写通过。

先安装当前 worktree 的后端依赖与前端 lockfile 依赖、Playwright 浏览器；runner 不自动安装。端口被占用即拒绝，不因 cwd 相同或 HTTP 200 就复用，也不杀未知进程；并行 worktree 显式选择不同 `--backend-port` / `--frontend-port`。

同 worktree 的 `verify-frontend.sh` 与本地 runner 共用构建锁，持有至服务退出；构建失败不启动旧 `.next`。构建期 `API_BASE_URL` 固定到本次后端，`NEXT_PUBLIC_API_URL` 显式置空，避免绕过同源代理。日志、数据库、认证和截图留在输出的本次产物目录（默认 `.cache/verification/` 下），按运行保留供排查，不作为下一次验证的缓存。

## 3. 归一化对比（纯测试重构验证）

纯测试重构 PR（如 #372 helper 收敛、#371/#383 skip 复核）需验证 pass/skip 形态未变——由 CI 的 `e2e-compare` 系 job 兜底（issue #410；原本地脚本 `verify-e2e-pr.sh` 已随其隔离层整删，演进决策见该 issue）。

- **触发**：PR 改动命中 `frontend/e2e/**`、`frontend/playwright.config.ts`、`backend/tests/seed_base.py`、`backend/scripts/seed_e2e.py`、`scripts/e2e_normalize.py`、`scripts/e2e_morph_compare.py`、`scripts/tests/` 时自动跑——baseline/candidate 两 job 各跑一遍**全量** E2E，归一化成 TSV 后比对（触发检测在 `ci.yml` 的 `changes` job；**不含 `.github/workflows/**`**，#467 起移除：改 CI 配置本身就要求四栈全跑，且此前任何 ci.yml 改动都会多触发两轮全量 E2E）。**两侧构建源同为 PR head，唯一变量是 `frontend/e2e/` 目录**（baseline 侧 `rm -rf frontend/e2e` 后 checkout **base 与 head 的分叉点**版本（#827：落后分支的 base 侧会含 head 没有的用例）；src 侧改动被两侧同等看到，故 #401 那种「重构 + 补 data-testid」的 PR diff 依然可读）。
- **形态列必须零差异（硬 fail）；结果列差异只披露**（#957）。比对按列拆分，判定本体在 `scripts/e2e_morph_compare.py`（stdlib-only，单测 `scripts/tests/test_e2e_morph_compare.py`）：**形态列**（`spec`/`project`/用例标题/`skip 文案`/是否 skip）差异拦合入——形态变化属预期时（增删用例/调整 skip）给 PR 打 `e2e-morph-expected` 标签，labeled 事件自动重跑 CI，compare 转为 warning 放行；**结果列**（`status`/`结果`）差异与两侧各自 unexpected 的清单/计数只进 Step Summary 并发 `::warning::`，**不阻断**（运行期 pass/fail 抖动不再算形态变化。采集步刻意不因用例失败变红，两侧**共同** unexpected 的用例从不进 diff，只能靠这份披露看见——#957 顺带消掉的盲区）。`expected → skipped` 计入形态列：裸 `test.skip()`（无文案）时状态翻转只落第 4 列，不能把它降级成 warning。豁免是 PR 期的临时动作，**标签长期挂载会被定时巡检（`.github/workflows/label-hygiene.yml`，见 #483）点名：该 run 变红、注解带 PR 号**，用完即摘。清单与计数在 compare job 的 Summary，raw JSON 与失败证据在 `e2e-raw-*` artifact。**判定体（脚本调用与三处入参、`EXEMPT` 必须由标签派生且只放行 rc=1、rc≠1 的致命分支、`ci-ok.needs` 含 compare、artifact 前缀的六处耦合、capture 步的 `--workers=2`、对照基线取分叉点与 SHA 引号），由 `scripts/tests/test_ci_e2e_compare.py` 守门（#490）**——这些位置改错不会让任何用例变红，只会让门禁静默失效，所以改 `ci.yml` / `e2e-stack.yml` / 对比脚本必须同步那两个守门文件（只改 workflow 的 PR 因 `.github/workflows/**` 强制位必然跑 `scripts/tests`，漏改在同一个 PR 就红）。
- **栈步骤是 reusable workflow**（`e2e-stack.yml`，`workflow_call`，#467）：`frontend-e2e` 与 compare 采集共用同一份栈（MySQL/迁移/种子/uvicorn/构建/浏览器），差异只剩入参（`mode`/`side`/`retries`/`log_file`/artifact 名前缀）。改栈只改那一处；注意 caller 的 `uses:` job 上不能写 `services`/`timeout-minutes`/`env`（GitHub 硬约束，详见该文件头部注释）。栈里的 MySQL 一律以**与库同名的最小权限账号**连接（root 只出现在建库建号与服务健康检查），账号口径、`REQUIRED_PRIVILEGES` 逐权限理由与「归属闸门判库归属、DBACL 才是 E2E 侧唯一结构防线」的论证，单一事实来源是 [`scripts/tests/test_ci_mysql_account.py`](../../scripts/tests/test_ci_mysql_account.py)（#539/#548）；本地 `run_e2e_backend.py` 走每次独占创建的 SQLite，不受此 MySQL 账号约束。
- **主 E2E job 的 flaky 可见性**（#466）：`retries: 2` 保留（偶发抖动不阻断 PR），但 `PLAYWRIGHT_JSON_OUTPUT_FILE` 触发配置追加 json reporter，`scripts/e2e_flaky_summary.py` 把 flaky 清单写进 Step Summary 并发 `::warning::`（经 stderr，stdout 已被重定向到 Summary）——重试转绿不再等于无事发生。**产物缺失分两档（#491）**：E2E 本次成功却没有 JSON，只可能是 json reporter 的 wiring 断了（`playwright.config.ts` 的 append 分支被删 / `PLAYWRIGHT_JSON_OUTPUT_FILE` 改名），汇总步骤此时以 `--require-input` 判红（fail-closed，口径同 `ci.yml` 的 Assert lcov data source）；E2E 已经红了则缺产物是它自己的症状，只发 `::warning::` 不叠加红。该脚本与 normalizer 共用同一套 JSON reporter 形态假设，`scripts/tests/test_e2e_flaky_summary.py` 是形态登记处；stats 与实际条目数不一致即响亮失败（假绿灯比崩掉更坏）。「连续 N 次 flaky 自动开 issue / quarantine」评估后未实现（只做可见性）。
- **采集口径**：`--retries=0 --workers=2 --trace retain-on-failure`（retry 会把 flaky 洗成 passed、形态对比失真；trace 只在失败时保留，供 #958 的帧间隔取证，随 `Upload failure evidence` 上传）；归一化逻辑在 `scripts/e2e_normalize.py`（stdlib-only），`scripts/tests/test_e2e_normalize.py` 锁定 JSON reporter 形态假设——**Playwright 升级后先跑这个单测**（#402 教训：1.62 把 title 挪到 spec 节点自身）。TSV 列：`[spec, project, 用例标题, status, 结果, skip 文案]`，按行排序；第 4 列 `tests[].status` ∈ `expected|unexpected|flaky|skipped`（`passed` 永不出现），第 5 列 `results[-1].status` ∈ `passed|failed|skipped|timedOut`；`setup` project 的行已滤除。
- **已知噪音**：两 capture 若跨 0 点起跑，`seed_e2e_active` 的 `date.today()` 锚点不同会产假 diff——重跑即愈。
- **baseline-only ≠ flaky**（#827）：compare diff 里若某 spec 只有 baseline 侧的行、candidate 侧整份缺失，先查 PR 分支是否落后 base（`git merge-base base.sha head.sha`）。落后分支的 base 侧含 head 没有的用例，拿它撞 head 的旧 src 只会得到「head 缺实现」的假回归；因此 baseline 侧 e2e 按**分叉点**检出，落后时 capture 步打 `::notice::`。它与「已知噪音」条的日期锚是两种信号：前者是分支落后，后者是夹具/快照窗口错位。

本地排查 compare 红时，两份 worktree 使用相同应用代码、仅 `frontend/e2e/` 内容不同，各从仓库根运行隔离入口：

```bash
.venv/bin/python scripts/verify.py run e2e -- \
  --backend-port 18000 --frontend-port 13000 --retries 0 --workers 2
python3 scripts/e2e_normalize.py --input <本次产物目录>/playwright.json \
  --output <本次产物目录>/rows.tsv --projects chromium,mobile --side baseline
```

另一份 worktree 使用不同端口、`--side candidate`，再用 `python3 scripts/e2e_morph_compare.py --base <baseline 目录>/rows.tsv --candidate <candidate 目录>/rows.tsv` 比对（形态列差异 rc=1，结果列差异只 warning；`--summary <文件>` 可落本地摘要）。测试失败时仍查看本次 JSON，不把未产出报告当空结果。可比性来自相同应用与种子，不来自复用服务；日期跨日噪音和 CI 采集规则保持不变。

CI compare 红的重跑语义（#414 实踩）：因 capture 失败而被 skip 的 compare **无法单独重跑**——`gh run rerun --job <compare>` 返回 `cannot be rerun`，且新 attempt 产生后旧 attempt 的失败 job 也不可再重跑；须重跑失败的 capture job（会级联带起 compare + CI OK）或 `gh run rerun <run-id>` 整 run 重跑。
