# `frontend/e2e/AGENTS.md` 诊断与 ≤10,000 非空白字符压缩方案

> 只读分析产物（未修改任何受管文件、未建分支/PR）。分析基线：分支 `trae/agent-43d80d376aeebced`，HEAD `4e3611c`（Merge #1172）。
> 计量口径与仓库一致：`len(''.join(text.split()))`。现状 **16,322** 非空白字符、6 条 >800 非空白字符长行（L20=1635、L29=1506、L24=1008、L50=983、L25=917、L28=857），全文 68 行。
> 本文件自身是方案，不是对 `frontend/e2e/AGENTS.md` 的改写；所有行号均指现状文件。

---

## 一、长度构成诊断

### 1.1 按小节

| 区块 | 行 | 非空白字符 | 占比 | >800 长行 |
| --- | --- | ---: | ---: | --- |
| 头部（标题+触发/边界引语） | L1–3 | 610 | 3.7% | 0 |
| §1 E2E（Playwright） | L5–33 | **10,549** | **64.6%** | 5（L20/L24/L25/L28/L29） |
| §2 运行前置检查 | L35–43 | 761 | 4.7% | 0 |
| §3 归一化对比 | L45–68 | **4,402** | **27.0%** | 1（L50） |
| 合计 | 68 | 16,322 | 100% | 6 |

结论：**§1+§3 占 91.6%**，是压缩主战场；§2 短且是目检共用前提（被 `frontend/AGENTS.md#2-运行前置检查` 锚点引用），不宜大删。

### 1.2 §1 逐行（非空白字符，只列 ≥120 的行）

| 行 | 字符 | 内容 | 体量性质 |
| --- | ---: | --- | --- |
| L19 | 617 | 数据依赖：凭据、两种子组合、日期锚 | 现行规则 + 与 `backend/AGENTS.md#3` 重复的形态枚举 |
| L20 | **1,635** | 净值夹具、禁直连 DB、isolatedCode、nonce 定案、全新库、repeat/shard 菜谱 | 规则 + 代码注释已持有的论证 + 可复制命令，三段不同性质挤成一行 |
| L21 | 371 | 按 code 直达、禁 `.first()` | 规则 + #354 历史 |
| L22 | 364 | skip 条件/两类端专属、E2E_ACTIVE 红线 | 规则（与 L23 重复定义） |
| L23 | 670 | #371/#383 移动端 skip 复核史 | **约 70% 是事故/复核举证**，现状已由 spec 头注释持有 |
| L24 | 1,008 | 选择框 helper、浮层开合、inputSlot | 规则 + #372/#524/#551 三段史；机制已在 helpers/组件注释 |
| L25 | 917 | 日历 helper、UTC 禁令、例外台账 | 规则 + #640 收敛史；例外台账是独有信息 |
| L26 | 335 | DatePicker id+htmlFor | 规则，后果描写偏长 |
| L27 | 423 | modal 内 toast 定位 | 规则 + 误用特征描写 |
| L28 | 857 | 超时三层 | 规则 + #665 成因史；数值已归 config 注释 |
| L29 | **1,506** | mobile webkit stable/帧预算 | **约 60% 是 run/毫秒/轮次举证**；config 注释已含同一 run id 与实测值 |
| L30 | 350 | eslint 定位器契约 | 规则 + #382/#217 史 |
| L31 | 329 | 主题守卫 | 规则 + #872/#874 编号；治理口径与 visual-spec 重复 |
| L32 | 73 | auth 三用例、平台/投资人前提 | 易腐计数 |
| L33 | 120 | projects、镜像 skip | 规则 |

§3 大头：L50=983（形态列判定+标签+六处耦合枚举）、L52=608（flaky/产物两档）、L51=536（reusable stack+MySQL 账号）、L49=533（触发+分叉点史）、L53=492（采集口径+TSV 枚举）；本地复现块 L57–66 合计 555（含代码 238）。

### 1.3 重复内容（同一约束多处出现，按重复组）

1. **E2E_ACTIVE 禁跑 recalculate/catch-up/generate-next**：本文件 L22；`backend/AGENTS.md` §3（种子 owner，更完整，含 `seed_base.py:216` 注释）；`frontend/AGENTS.md` L88（目检，反向链接本文件）；`docs/reference/code-review.md` L115。本文件保留一行操作规则 + 指向 backend §3 即可。
2. **日期锚 #468**：L19；`backend/AGENTS.md` §3 末条；`trade-in-transit.spec.ts:30-31` 头注释。三处同义。
3. **两个种子组合形态**：L19；`backend/AGENTS.md` §3（L199–221）；`.github/workflows/ci.yml:657-661` 注释；`seed_base.py` docstring。四处。
4. **合法 skip 分类**：L22 与 L23 各定义一遍「两类端专属」；L33 又出现「两类+镜像」；`platform-select-search.spec.ts:31-34` 头注释持有当前用例编号现状。
5. **mobile 超时放宽/#958**：L28 一段 + L29 整条（1,506 字）大面积重叠；权威数值与理由在 `playwright.config.ts:33-69,111-135` 注释。
6. **`--trace retain-on-failure`**：L29 与 L53；`e2e-stack.yml:330-333` 注释；`scripts/tests/test_ci_e2e_compare.py:250` 守门。
7. **`--workers=2`**：L20 命令、L29、L50、L53、L61 代码块；`e2e-stack.yml:342`；守门测试 L243。
8. **全新独占库/禁复用服务**：L15（每次新建）、L20（「每次 E2E 必须使用全新种子库」整段）、§2 L41（端口拒复用）、L43（产物非缓存）、L57/L66（可比性来自种子不复用服务）；另见 `backend/AGENTS.md` §7。
9. **compare 采集口径/TSV**：L49–53 与 L57–66 本地代码块参数重复；`e2e_normalize.py` docstring 持有参数。
10. **baseline 分叉点 #827**：L49 中段与 L55 整条重复；`test_ci_e2e_compare.py:53-56,267-273` 注释/断言持有。
11. **标签豁免与巡检**：L50；`code-review.md` L128；`ci.yml:946,1002-1014`；`.github/workflows/label-hygiene.yml`。
12. **「不得 skip/删断言/放宽超时/固定 sleep 掩盖」**：L20 末与 L29 末近乎同义两现。
13. **浮层 #524 机制**：L24 与 `helpers.ts:400-446` 大段注释（含同一归因订正）重复；**UTC 切片禁令**：L25 与 `portfolio-holdings-view.spec.ts:49`、`portfolio-investors.spec.ts:40` 注释重复。

### 1.4 事故叙述 / 举证 / 历史沿革（可移到 issue、PR 或源码注释的内容）

- L17「#354 前恒 skip」「历史 P0 均如此」；L18 #171 dev 竞态史（`playwright.config.ts:75-80` 已持有）。
- L20 #551 nonce 定案论证、#820 删除史、码长算术（`helpers.ts:780-802` 注释已完整持有）。
- L23 #371 两处被丢弃覆盖（含 spec/用例名）、#383 九处 skip 逐条分类与用例编号。
- L24 #372 三份拷贝漂移细节、#524「连红 5 次」、#551 `settlePreview` 退役过程。
- L25 #640 四份同形拷贝名单、「第四轮」、2026-11-02 CI 红、TZ=UTC+8 早晨必红描写。
- L27 #640 误用表现与 a11y dump 特征。
- L29 #763 帧间隔实测 1.76s/1.88s/32ms、PR #951 第 6 轮、run `45869732853`、#958「连红 6 轮」、#524 嫌疑排除（config 注释 L117-121 已含 run id 与 1.7–1.9s）。
- L30 #382/#217「从无机器保障」史；L47 `verify-e2e-pr.sh` 删除史。
- L49 #401/#467/#827 沿革；L50 #957 盲区、#490「静默失效」叙事；L52 #466/#491 过程与「自动开 issue 评估后未实现」。
- L55 #827 假回归机制（与 L49 重复）；L68 #414 重跑实踩；L39 #861 Windows 豁免决策过程。

> 依据：`docs/reference/code-review.md` L138–148（§4.6 文档 slop 分诊）明确「应归 issue/PR 的过程叙述按文档规范移出或删除」，且禁止按词表批量删除——所以迁移前必须确认承接处仍在。

### 1.5 可直接指向现有文件、不必内联的细节

| 内联细节 | 已有单一持有者 |
| --- | --- |
| 三层超时数值、mobile 现值、#665/#958 理由与 run 证据 | `frontend/playwright.config.ts:33-69,111-135` 注释（文档 L28 自己已声明「以 config 注释为准」） |
| 种子逐日编排、形态、日期窗口、E2E_ACTIVE 红线 | `backend/AGENTS.md#3-种子数据单一事实来源`、`backend/tests/seed_base.py:192-320` |
| 净值 5 行数值与联动 | `seed_base.py:261-275`、`trade-in-transit.spec.ts:80-85`、`test_seed_contract.py::TestE2EActiveContract` |
| code 长度算术、nonce 不设定案、删除契约 | `frontend/e2e/helpers.ts:780-802,846-853`、`portfolio-delete.spec.ts`、`backend/app/routers/portfolios.py:151-160` |
| 900s 上限 | `scripts/local_stack.py:196`（`check.wait(timeout=900)`） |
| eslint 三类选择器 | `frontend/eslint.config.mjs:105,232-238`（`locatorContractSelectors`） |
| 主题 33+1 golden 与改值决策 | `frontend/e2e/theme.spec.ts:28-47,162`；治理口径 `docs/design/visual-spec.md:285` |
| 日历两个例外台账 | `helpers.ts:241` 注释、`share-change-cash-pay-date.spec.ts:99-108`、`datepicker-in-dialog.spec.ts:26-31` |
| #524 吞点击机制与同步点 | `helpers.ts:400-446` |
| inputSlot 两槽实现理由 | `frontend/src/components/shared/ConfirmInfoDialog.tsx:21-22,47,101-107` |
| MySQL 最小权限账号/权限理由 | `scripts/tests/test_ci_mysql_account.py`（文档 L51 已链接） |
| compare 六处耦合与 SHA 引号 | `scripts/tests/test_ci_e2e_compare.py:53-56,236-273` |
| TSV 列、状态枚举、JSON reporter 形态 | `scripts/e2e_normalize.py`、`scripts/tests/test_e2e_normalize.py` |
| flaky 产物两档 | `scripts/e2e_flaky_summary.py:22-24,66-73` |
| CI 触发路径集合 | `scripts/ci_policy.json:15-17`（`e2e_morph` 作用域） |
| 平台 POSIX 口径的懒加载实现 | `scripts/verify.py:18-25`、`local_stack.py:3,57-73` |

---

## 二、仍生效的可执行约束清单（已与源码/脚本/测试交叉核对）

核对图例：✅ 与实现一致；⚠️ 一致但有措辞/路径瑕疵（见 2.2）；🔵 流程约定无机器强制。

### 2.1 约束逐条

**A. 入口、验收与本地栈**

- R1 ✅ 从仓库根用 `.venv/bin/python scripts/verify.py run e2e -- <透传参数>` 运行；`verify.py` 的 `CHECKS` 含 `e2e`（`scripts/verify.py:30`），`local_stack.py` 位置参数 `mode` 为 `e2e|visual`（L210），`--backend-port/--frontend-port` 与尾部 Playwright 参数透传成立（L171、L224）。
- R2 ✅ 统一入口调 `scripts/local_stack.py`：每次新建独占 SQLite（`<产物目录>/e2e.db`，L171）、种子、认证（`E2E_AUTH_FILE=<目录>/auth.json`，L34）、JSON 产物（L38），构建并持有前后端，退出只清理自己启动的进程（`owned_process` L57-73）；直接 `local_stack.py e2e` 仍可用。
- R3 ✅ **JSON 必须有实际执行的非 setup 用例**：`require_executed_tests`（L136-149）只认 `passed/failed/timedOut/interrupted` 且 project≠setup，全收集/全 skip/仅 setup 直接 StackError；L202 成功后打印计数。
- R4 🔵 交互调试、自定义配置/reporter 直接用 Playwright，其结果不作为隔离入口验证结果。
- R5 ✅ 本地默认跑影响面 spec（`npx playwright test e2e/<spec>` 或 `--grep`），`verify-frontend.sh` 静态门禁仍须过，影响面宁宽勿窄；CI `frontend-e2e` job 合入前跑全套且 `retries: "2"`（`ci.yml:663-672`）。运行时行为（水合/API/交互）只有 E2E 能拦——属评审经验结论。
- R6 ✅ 被测前端是 production standalone（`node .next/standalone/server.js`），不是 dev：`playwright.config.ts:81-86` webServer 命令与 `reuseExistingServer:false`；`local_stack.py:36` 设 `E2E_SERVER_MANAGED="true"` 时 config 的 webServer 为 `undefined`；CI（`e2e-stack.yml`）不设该变量，由 Playwright webServer 自起。

**B. 凭据、种子与数据隔离**

- R7 ⚠️ 登录 `ADMIN/admin@2026`（`fixtures/auth.setup.ts:22-23`，注意文档写的 `auth.setup.ts` 路径已过期，见 E1）；storageState 取 `E2E_AUTH_FILE`，缺省 `e2e/.auth/admin.json`（`playwright.config.ts:16`、`fixtures/auth.setup.ts:7`）；本地 runner 按运行目录隔离。
- R8 ✅ 两个种子组合是契约：draft `E2E_PORT`（零交易/申赎/快照）+ active `E2E_ACTIVE`（首购确认、已确认场内交易、连续 2 日快照、1 笔 pending 场内交易），另有 4 平台、10 产品含 `161017.SZ/161017.OF` 双市场 LOF（`seed_base.py:109-118,162-164,192-320`）；契约测试 `TestE2EPortContract`/`TestE2EActiveContract`（`test_seed_contract.py:40,55`）；缺组合/形态退化 helper 硬失败、不优雅 skip。
- R9 ✅ 日期经 `/api/trading-calendar` 取「today 起最近一个交易日」，不写死年份、不假设周末、不以 `new Date()` 当交易日（`backend/AGENTS.md` §3 末条、`trade-in-transit.spec.ts:30-31`）。
- R10 ⚠️ 净值夹具：`seed_e2e_active` 为 `000300.OF`/`CN_OTC` 按交易日铺 D..D+4 共 5 行（1.5000/1.5500/1.6000/1.6000/1.6000，`seed_base.py:261-275`），前三值与 `trade-in-transit.spec.ts:85` 的 `NAV`（仅 D/D1/D2 三键）对应，后两行为窗口填充；种子侧由 `TestE2EActiveContract` 锁定。「一一对应」的范围易误读，见 E3。
- R11 ✅ **spec 不得直连 E2E 数据库注入夹具**：本地独占 SQLite，直接启动 backend 可传 `--database`/`E2E_DB_PATH`，已有文件/符号链接拒绝（`run_e2e_backend.py:36`、`backend/AGENTS.md` §7）；CI 栈跑 MySQL 且全仓 workflow 不设 `E2E_DB_PATH`（已 grep 核实）。
- R12 ✅ 自建 code 一律经 `helpers.isolatedCode`/`isolatedPortfolioCode`（`helpers.ts:803-844`）：确定性拼 `prefix+yyyyMMdd+D/M+worker+retry+suffix+repeat`；`repeatEachIndex>0` 才追加裸数字 repeat 段；suffix 仅允许纯字母（空串允许）且显式入参；超 `String(20)` 直接 fail-loud；不设随机 per-run nonce（定案注释 L788-801）。
- R13 ✅ 每次 E2E 用全新种子库：runner 自动独占新建，不 drop/删旧库；同后端二跑会在 `POST /api/portfolios` 撞 `ALREADY_EXISTS`（`helpers.ts:789-793`），应重跑隔离入口而非改 code 绕开。
- R14 ✅ `--repeat-each` 压力复现命令与 `--shard=<N>/4` 拆段菜谱仍成立（参数透传 Playwright）；完整 `platform-detail.spec.ts ×10` 受 `local_stack.py:196` 的 900s 等待上限约束；推荐参数最坏码长 20，`--repeat-each≥11` repeat 段变 2 位到 21 由 helper 守门（`helpers.ts:783-786,823-828`）。**注：本次只读分析未实际执行该压力命令。**
- R15 ✅ 不批量加 `afterAll` 删除写账夹具；`DELETE /api/portfolios/{code}`（#820）仅允许 draft/closed 且零依赖行的空壳（`routers/portfolios.py:151-160`、`portfolio-delete.spec.ts`、`helpers.ts:846-853`），删除契约只归该 spec。
- R16 ✅ **禁止对共享 `E2E_ACTIVE` 跑 recalculate/catch-up/generate-next**：固定快照与可编辑窗口是契约；auto_confirm 不确认调仓，到期 pending 调仓阻断推进，推进/重算场景自建隔离组合（`seed_base.py:216` 注释、`backend/AGENTS.md` §3、`code-review.md:115`）。
- R17 ✅ 改种子须对照 `e2e/*.spec.ts` 头部「数据说明」注释与 `test_seed_contract.py`；改形态先改契约测试。

**C. 导航、skip 与定位器契约**

- R18 ✅ 按 code 直达：`gotoPortfolioDetail`/`gotoPortfolioSubpage`/`portfolioPath`（`helpers.ts:44,66,75`），禁列表 `.first()`（`list_portfolios` 无 ORDER BY 的机理说明可删，规则保留）；`portfolioPath` 恒返回桌面路径，mobile 由 `src/proxy.ts` 按 UA 重定向 `/m`。
- R19 ✅ `test.skip` 只允许：条件性数据（平台数<2、无平台/产品数据、LOF 双市场种子缺失、投资人<2——`platform-select-search.spec.ts:210-211` 确有该 skip）；两类端专属（**功能确实缺**、**输入设备语义缺**）；以及「同一控件两端各测一次」的镜像去重，文案须点名镜像用例（现状用例 7/13，spec 头注释 L31-34）。
- R20 🔵 「移动端无此页/无此路由」是待证前提：以 `src/app/m/portfolio/[code]/` 实际路由与共享 `components/shared/*Content.tsx` 为准；禁用「桌面断言仅针对桌面项目」文案，skip 须点名合法类别。无机器强制，靠评审（`regression.spec.ts:486` 注释有同源呼应）。
- R21 ✅ 平台/产品选择框的触发器、弹层、选项行、无数据 skip 文案走 helpers 单点（`platformTrigger/platformOptions/pickPlatformOption/productOption/...`，见 `trade-in-transit.spec.ts:55-58` 导入）；禁止复制 `xpath=ancestor::div[@role="dialog"][1]` 与「环境中没有平台/产品数据」文案；「首行 waitFor 失败即 skip」与「读全量后按条数 skip」是两种触发，不得互改。
- R22 ✅ 浮层（Radix Popover/日历）开合一律 `openPopover`/`settlePopovers`（`helpers.ts:415,451`），禁裸 `trigger.click()`+裸 `waitFor()`；同步点是 popper 容器整棵卸载，不是退出动画（`helpers.ts:400-446` 完整持有 #524 机理）。
- R23 ✅ 确认类弹窗预览输入挂 `inputSlot`，内容区定长两槽、跨态复用实例（`ConfirmInfoDialog.tsx:21-22,101-107`）；禁重新引入等文案消失的 `settlePreview` 类文本谓词（已确认 e2e 无该函数，仅存退役注释：`helpers.ts:339`、`trade-in-transit.spec.ts:604`）。
- R24 ⚠️ 日历选日/本地日期走 `pickCalendarDay`/`toISODate`（`helpers.ts:250,288`）；测试侧算日期禁 `toISOString().slice(0,10)`（UTC 切日，TZ=UTC+8 凌晨错日）。例外台账仍成立：① `share-change-cash-pay-date.spec.ts:99-108` 的 `pickDay` 刻意未并（多 `toBeEnabled` 断言，`helpers.ts:241` 注释）；② `datepicker-in-dialog.spec.ts:30` 用 `data-day$="-18"` 当月定位，不属完整 ISO 规则面；③ `helpers.ts:1174` 另有一处 UTC slice 但属 `Date.UTC` 合成 mock 序列，文档「e2e 侧现无残留」措辞过满（E2）。
- R25 ✅ Dialog 内 DatePicker 必须传 `id` 并配 `<Label htmlFor>`，E2E 按 `dlg.locator("button#<id>")` 定位；`id` 透传触发按钮（`ui/date-picker.tsx:105`）；仓内 `#trade_date`/`#cash_confirm_date`/`#cash-update-date` 等 id 存在（10 个 spec、64 处引用）。
- R26 ✅ modal Dialog 开着时断 toast 用 `page.getByTestId('toast-card').filter({ hasText: 标题 })`（DOM 口径）；`toastByTitle` 仅用于无 modal Dialog 时（Radix modal 对外部子树置 `aria-hidden`，getByRole 走无障碍树）；`cash-flows.spec.ts:1208` 注释同源。
- R27 ✅ eslint 在 `e2e/**/*.ts` 作用域结构性禁止三类定位：lucide 图标类名、xpath 按 class 匹配祖/后代、Tailwind 工具类（`eslint.config.mjs:105,232-238`）；需锚点就在组件补 `data-testid`；库公开类名（`rdp-day_button`）与 `data-day` 不在拦截面。
- R28 ✅ 主题守卫 `theme.spec.ts`：断 computed style 非像素；`addInitScript` 写 `localStorage.theme`（裸字符串）；`emulateMedia({colorScheme})` 切系统档；light golden 为 33+1 token（`theme.spec.ts:28,162`），改 light 值同批改 golden 并走口径决策（治理正文 `visual-spec.md:285`）；危险载体类名用独立 token 正则 `/(?:^|\s)bg-destructive-solid(?:\s|$)/`。
- R29 ✅ `auth.spec.ts` 当前确为 3 个 `test(`（登录硬依赖）；platform-select-search 部分用例需 ≥2 平台/≥2 投资人（L211）/产品数据。

**D. 超时、webkit 稳定性与失败纪律**

- R30 ⚠️ 三层超时互不覆盖：`use.actionTimeout` 兜 locator 动作/`locator.waitFor()`/`page.waitForFunction()`（文档 L28 与 config mobile 注释另列 `page.waitForRequest()`，但 config 全局注释 `playwright.config.ts:48-57` 未列——config 内部两处枚举不一致，归属需按锁定 Playwright 版本裁定，见 E5）；`navigationTimeout` 兜 `goto/waitForURL`；`expect.timeout` 兜断言轮询；动作/导航上界必须小于所属 project 用例总预算；`page.request.*` 独立 TimeoutSettings（恒 30s）；新增上界同步 config 注释台账；spec/helper 显式 `{timeout:N}` 保持不动（skip 点 10s 是语义、`openPopover` 的 3_000 探针必须小于动作上界，`playwright.config.ts:56-57`）。现值：全局 action 10s/nav 15s/expect 5s/总 30s（`playwright.config.ts:32-69`）。
- R31 ✅ mobile webkit 点击 stable 等待按帧率计费；#958 起 mobile project 三层单点放宽为 action 20s、expect 15s、总预算 90s，`navigationTimeout` 不随 project 变（15s），chromium 全保持全局值（`playwright.config.ts:111-135`）；处置口径是不重试、不删断言、不改等待条件，只按 project 放宽预算。
- R32 ✅ spec 内显式 `test.setTimeout(...)` 与 `{timeout:N}` 覆盖 project 值、保持不动：`mobileTimeout` 助手存在于 `trade-in-transit.spec.ts:369`、`display-config-dialog.spec.ts:125`、`portfolio-subset-switch.spec.ts:44`；显式值含 90_000/120_000，且 `trade-in-transit.spec.ts:466` 还有 **180_000**（文档只列 90k/120k，枚举不全，E4）。
- R33 ✅ capture 采集显式 `--trace retain-on-failure`（`e2e-stack.yml:342`；config 缺省 `on-first-retry` 在 `--retries 0` 不产 trace），trace.zip 随 Upload failure evidence 上传；`test_ci_e2e_compare.py:243-252` 钉住 `--workers=2` 与该 trace 参数；mobile 降并发/串行（#958 方向 3）**尚未落地**。
- R34 🔵 repeat 撞码之外的失败是真实信号：不得 skip、删断言、放宽超时或加固定 sleep 掩盖，保留证据另开 issue；残余 mobile 抖动未归零前同纪律。

**E. §2 本地栈前置（E2E 与目检共用）**

- R35 ✅ 平台口径：`local_stack.py` 模块级 `import fcntl`（L3）、用 `os.killpg`（L67/73），`contract/e2e/visual` 以 POSIX（Linux/macOS/WSL）为准；`verify.py plan/run env` 经函数内懒加载 `owned_process`（`verify.py:18-25`，import 在 L25）不依赖 fcntl，跨平台可用；Windows 本地实跑为 #861 显式豁免（未实跑不写通过）。
- R36 ✅ 先装当前 worktree 后端依赖、前端 lockfile 依赖（`npm ci` 口径见 `frontend/AGENTS.md` §2）与 Playwright 浏览器，runner 不自动装（缺前端依赖直接报错，`local_stack.py:95`）；端口被占用即拒绝（socket 租约 L156），不因 cwd 相同或 HTTP 200 复用，不杀未知进程；并行 worktree 显式换 `--backend-port/--frontend-port`。
- R37 ✅ 同 worktree `verify-frontend.sh` 与 runner 共用构建锁 `frontend/.cache/.../frontend-build.lock`（`local_stack.py:45-51`，fcntl 排他锁），持有至服务退出；构建失败不启动旧 `.next`（standalone 组装 L121-125）；构建期 `API_BASE_URL` 固定本次后端、`NEXT_PUBLIC_API_URL=""`（L29-30）；日志/DB/认证/截图留在本次产物目录（默认 `.cache/verification/`），按运行保留、不作下次缓存。

**F. §3 归一化对比（纯测试重构）**

- R38 ✅ 纯测试重构的 pass/skip 形态由 CI `e2e-compare` 系 job 兜底（#410）；本地 `verify-e2e-pr.sh` 已删除（`scripts/` 下不存在）。
- R39 ✅ 触发路径以 `scripts/ci_policy.json:16` 的 `e2e_morph` 作用域为准：`frontend/e2e/`、`frontend/playwright.config.ts`、`backend/tests/seed_base.py`、`backend/scripts/seed_e2e.py`、`scripts/e2e_normalize.py`、`scripts/e2e_morph_compare.py`、`scripts/tests/`；`.github/workflows/**` 只映射四栈强制、**不**触发 compare（`ci_policy.json:17`，#467）。
- R40 ✅ baseline/candidate 两 job 各跑全量 E2E；两侧构建源同为 PR head，唯一变量是 `frontend/e2e/` 目录；baseline 侧删目录后按 base/head 的**分叉点** `git merge-base` 检出（#827，`ci.yml:942-969`、`test_ci_e2e_compare.py:53-56`），落后分支 capture 打 `::notice::`。
- R41 ✅ **形态列**（spec/project/标题/skip 文案/是否 skip）零差异、硬 fail；**结果列**（status/结果）差异与两侧 unexpected 只进 Step Summary + `::warning::`，不阻断（#957，`e2e_morph_compare.py`）；预期形态变化给 PR 打 `e2e-morph-expected`，`labeled` 事件重跑 CI（`ci.yml:61-63,1002-1014`），compare 转 warning；标签是 PR 期临时豁免，长期挂载被 `.github/workflows/label-hygiene.yml` 巡检变红（#483），用完即摘。
- R42 ✅ 裸 `test.skip()` 导致的 `expected→skipped` 计入形态列：由 `test_e2e_morph_compare.py:80-88 test_bare_skip_transition_blocks` 锁定（无文案时状态翻转不能降级为 warning）；skip 文案变化阻断有 L69-77 测试；rc=1 只表示「对比完成且有形态差异」，崩溃一律 rc=2 以防被标签豁免（`e2e_morph_compare.py:28-30,174-185`）。
- R43 ✅ CI 判定体（脚本调用、三处入参、`EXEMPT` 仅由标签派生且只放行 rc=1、`ci-ok.needs` 含 compare、artifact 前缀、capture `--workers=2`、分叉点与 SHA 引号等耦合）由 `scripts/tests/test_ci_e2e_compare.py` 守门（#490）；改 `ci.yml`/`e2e-stack.yml`/对比脚本必须同步该守门文件。
- R44 ✅ 栈步骤是 reusable workflow `.github/workflows/e2e-stack.yml`（`workflow_call`，#467），main 与 compare capture 共用，差异仅入参（mode/side/retries/log_file/artifact_prefix）；caller 的 `uses:` job 上不能写 `services/timeout-minutes/env`（GitHub 约束，workflow 头注释）；CI MySQL 用与库同名最小权限账号，权限论证单一来源 `scripts/tests/test_ci_mysql_account.py`（#539/#548）；本地 `run_e2e_backend.py` 独占 SQLite，不受 MySQL 账号约束。
- R45 ✅ 主 E2E job `retries:2`，`PLAYWRIGHT_JSON_OUTPUT_FILE` 触发追加 json reporter（`playwright.config.ts:18-27`、`e2e-stack.yml:314-324`），`scripts/e2e_flaky_summary.py` 把 flaky 清单写 Step Summary 并发 warning（#466）；产物缺失两档：E2E 成功但无 JSON 用 `--require-input` 判红（wiring 断，fail-closed），E2E 已红则只 warning（#491，`e2e_flaky_summary.py:22-24,66-73`）；形态登记测试 `test_e2e_flaky_summary.py`。「连续 N 次 flaky 自动开 issue/quarantine」评估后未实现，只有可见性。
- R46 ✅ 采集口径 `--retries=0 --workers=2 --trace retain-on-failure`（retry 会洗平 flaky、形态失真）；归一化在 `scripts/e2e_normalize.py`（stdlib-only），`test_e2e_normalize.py` 锁 JSON reporter 形态假设，**Playwright 升级后先跑该单测**（#402）；TSV 六列 `[spec, project, 用例标题, status, 结果, skip 文案]` 按行排序、滤除 setup project，第 4/5 列枚举以脚本与测试为准（`e2e_normalize.py:83-86`）。
- R47 🔵 已知噪音：两 capture 跨 0 点起跑时 `seed_e2e_active` 的 `date.today()` 锚点不同会产假 diff，重跑即愈。
- R48 ✅ baseline-only ≠ flaky：某 spec 仅 baseline 有行、candidate 整份缺失，先查 PR 是否落后 base（merge-base）；分叉点检出与跨日噪音是两种信号（分支落后 vs 夹具/快照窗口错位）。
- R49 ✅ 本地 compare 排查菜谱：两份 worktree 同应用代码、仅 `frontend/e2e/` 不同，各跑隔离入口（不同端口、`--retries 0 --workers 2`），再 `e2e_normalize.py --input ... --output rows.tsv --projects chromium,mobile --side baseline|candidate`（参数为 required，L83-86）与 `e2e_morph_compare.py --base ... --candidate ... [--summary ...]`（L194）；测试失败仍看本次 JSON，不把未产出报告当空结果；可比性来自相同应用与种子，不来自复用服务。
- R50 🔵 CI compare 红的重跑语义（#414）：capture 失败被 skip 的 compare 无法单独 `gh run rerun --job`（返回 cannot be rerun，旧 attempt 也不可再重跑），须重跑失败 capture job（级联 compare + CI OK）或整 run 重跑。

### 2.2 已过期或与实现不符（只标注，本次不改）

- **E1（路径过期，确定）**：L19 的 `auth.setup.ts` 实际在 [`frontend/e2e/fixtures/auth.setup.ts`](file:///workspace/investring-jane0g7b/frontend/e2e/fixtures/auth.setup.ts)；setup project 的 `testMatch: /.*\.setup\.ts/`（`playwright.config.ts:92-95`）递归命中，故功能无误，纯文本路径误导找文件。同一旧裸名还出现在 `playwright.config.ts:110` 与 `auth.spec.ts:13` 注释（裸文件名尚可按名索骥）；另 `scripts/tests/test_e2e_normalize.py:102-104` 的合成 JSON 仍写 `"file": "e2e/auth.setup.ts"`——该夹具只模拟 reporter 输入、过滤按 project 名，当前不影响逻辑，但属同源陈旧字符串，改动时可一并核实。
- **E2（措辞过满）**：L25「e2e 侧现无残留」与 [`helpers.ts:1174`](file:///workspace/investring-jane0g7b/frontend/e2e/helpers.ts#L1174) 的 `d.toISOString().slice(0, 10)` 字面冲突；该处是 `Date.UTC(2024,0,2+i)` 合成 mock 序列（UTC 构造），不是本地日期计算，属合理例外，但文档未写例外，grep 审计会误报。
- **E3（易误读，非事实错误）**：L20「净值口径与 spec 的 `NAV` 常量一一对应」直接化用 `seed_base.py:266` 注释；该注释的「一一对应」范围是 **D/D+1/D+2 三个值**（1.5000/1.5500/1.6000），种子实际铺 D..D+4 共 5 行（`seed_base.py:261-275`，D+3/D+4 为 1.6000 窗口填充），spec `NAV`（`trade-in-transit.spec.ts:85`）也只有三键。压缩时建议写明「前三值对应、后两行填充窗口」，避免按 5 行对 3 键对账。
- **E4（枚举不全，文档与 config 注释同漏）**：L29 称 spec 显式 `test.setTimeout(90_000/120_000)`，实际 `trade-in-transit.spec.ts:466` 还有 `mobileTimeout(testInfo, 180_000)`；`playwright.config.ts:123` 的注释也只枚举 90_000/120_000。压缩时不必枚举具体值（改为「显式值以各 spec 为准、保持不动」）；若保留枚举，文档与 config 注释两处都要补。
- **E5（config 两处注释枚举不一致，需按版本裁定）**：AGENTS L28 称 `actionTimeout` 覆盖 `page.waitForRequest()`，与 `playwright.config.ts:114` mobile 注释一致，且 `:118` 记录了 `page.waitForRequest: Timeout 10000ms exceeded` 实测；但全局 `actionTimeout` 注释（`playwright.config.ts:48-57`）的覆盖面只列「交互动作与 `locator.waitFor()`/`page.waitForFunction()`」，未列 `waitForRequest`。本沙箱未安装 `frontend/node_modules`，无法直接核对锁定 Playwright 版本的 timeoutSettings 归属；建议维护者按版本查类型定义/实测后统一 config 两处注释，再让压缩文档与权威注释对齐。
- **E6（轻微跨文档口径差，非本文件错误）**：L31 与 `theme.spec.ts:28,162` 均为「33+1」，而 `docs/design/visual-spec.md:285` 仍写「light 33 个色彩 token 逐字节不变」（未计 destructive-solid）；压缩本文件时不必修 visual-spec，但可在方案备注，避免引用时被当成矛盾。
- **未发现失效的关键约定**：夹具/种子契约、auto_confirm 不确认调仓、helpers 单点、webkit 三层放宽、归一化两列判定与标签豁免、改种子/CI 脚本的联动测试均与当前代码一致。`verify-e2e-pr.sh` 确已删除；`auth.spec.ts` 三用例计数当前准确但属易腐数字。

---

## 三、压缩方案：目标结构、预算与逐动作清单

### 3.1 必须冻结的对外锚点（先于结构设计）

以下三个 H2 标题/编号被仓内 6 处机器校验链接 + 1 处散文编号引用，**建议重写时原样保留**（改标题须同 PR 改全部引用并过 `python3 scripts/check_context_docs.py`）：

- `## 1. E2E（Playwright）` → 锚点 `#1-e2eplaywright`
- `## 2. 运行前置检查` → `#2-运行前置检查`
- `## 3. 归一化对比（纯测试重构验证）` → `#3-归一化对比纯测试重构验证`

§1 内部可自由加 H3 分组（无外部锚点）。注意 #1058 改动清单第 8 项（`code-review.md:145`）已规划「§1 拆快速路径/失败模式/归一化」，与本压缩是同一文件的重叠重写，建议合并为一次 PR（见 §5.4）。

### 3.2 目标结构（建议）

```
# frontend/e2e/AGENTS.md — 前端 E2E 指南
> 头部（≤460）：一句话持有范围 + 触发面指向 ci_policy.json e2e_morph；
  前端通用约束/业务规则/种子正文/文档规范 4 个链接；路径口径一句。

## 1. E2E（Playwright）
### 1.1 快速路径（≤600）
  - 一条 verify.py 命令（保留代码块）+ local_stack 归属、全新栈、非 setup 验收一句
  - 影响面 spec / CI 全套 / 静态门禁与运行时分工
  - production standalone 与 E2E_SERVER_MANAGED
  - projects（setup/chromium/mobile）与 auth 硬依赖（不写用例数）
### 1.2 种子契约与数据隔离（≤1,300）
  - 凭据与 storageState（修正 fixtures/ 路径）
  - 两组合是契约 + 指向 backend#3/seed_base/契约测试（不枚举形态数值）
  - 日期锚一句 + 指针
  - 禁直连 DB（本地 SQLite vs CI MySQL）
  - isolatedCode 规则要点（repeat/suffix/20 守门/无 nonce），码长算术与论证移代码注释
  - 全新库/禁复用 + repeat/shard 菜谱（保留可复制命令，压到 ~250）
  - 删除契约归 portfolio-delete；E2E_ACTIVE 红线一行 + 指针；改种子联动契约测试
### 1.3 定位、交互与断言契约（≤2,300）
  - code 直达三 helper + 缺组合硬失败 + proxy 重定向
  - skip 规则合并条（条件数据/两类端专属/镜像点名/禁句），#371/#383 史全删
  - 选择框 helper 与两种 skip 触发；浮层 openPopover/settlePopovers（机制指 helpers 注释）
  - inputSlot 与禁文本谓词（实现指组件注释）
  - 日历/toISODate/UTC 禁令 + 两个例外台账（保留，压缩）+ mock 例外补一句
  - DatePicker id；modal toast testid；eslint 三类禁令；主题守卫（治理指 visual-spec）
### 1.4 超时、webkit 与失败纪律（≤750）
  - 三层覆盖结构与互不覆盖（数值指 config 注释；waitForRequest 待 E5 裁定）
  - webkit 帧率计费一句话 + #958 单点放宽结论（值指 config）+ 显式 setTimeout/{timeout} 不动（枚举改「以各 spec 为准」或补 180_000）
  - trace 采集与排查入口；不得掩盖失败的纪律（只出现一次）

## 2. 运行前置检查（≤630，四条全保留，删决策过程）
  - POSIX/Windows 结论（#861 过程删，根 AGENTS §2 散文引用本节）
  - 依赖自装、端口独占、不杀未知进程
  - 构建锁/环境变量/产物目录

## 3. 归一化对比（≤2,560）
  - 一段用途 + CI 兜底（删 verify-e2e-pr.sh 史）
  - 触发（指 ci_policy.json）、两侧同源/分叉点
  - 两列判定 + 标签/巡检 + 裸 skip（指守门测试）；耦合枚举删，留「改 workflow/脚本同步 test_ci_e2e_compare」
  - reusable stack + MySQL 账号指针；flaky 两档；采集口径与 TSV 指针（不抄枚举）
  - 跨日噪音、baseline-only 各 1–2 行
  - 本地复现最小代码块（~200）+ 三句说明
  - #414 重跑语义压成一行（待拍板 D1）
```

### 3.3 字符预算总表（非空白字符，按 3.2 口径估算）

| 区块 | 现状 | 目标 | 需省 |
| --- | ---: | ---: | ---: |
| 头部 L1–3 | 610 | ≤460 | ≥150 |
| §1（含新 H3 标题约 +100） | 10,549 | ≤5,620 | ≥4,930 |
| §2 | 761 | ≤630 | ≥130 |
| §3 | 4,402 | ≤2,560 | ≥1,840 |
| **合计** | **16,322** | **≈9,270（上限 9,800）** | **≥7,050** |

目标留约 200–700 字符裕量给拍板后保留项与新 H3 标题；改完必须用同一行命令复测，不得只凭估算宣称达标。

### 3.4 逐动作压缩清单（保守节省估算，合计约 7,150）

> 节省为按行实测体量的保守估计（取激进出值的约 75–85%）；「删史」均指删叙述、保留现行规则句与 issue 编号（编号可保留为指针，不占多少字）。

**第一批：删事故/复核叙事（规则全部保留，约省 2,370）**

1. **L23（670→约 200，省 ~470）**：删 #371 两处旧用例名、#383 九处分类明细与「前提全为假」叙事；保留：移动路由以 `src/app/m` 为准、共享组件可移植、合法 skip 仅两类、镜像须点名、禁「桌面断言仅针对桌面项目」文案。用例编号现状由 `platform-select-search.spec.ts:31-34` 持有。
2. **L29（1,506→约 420，省 ~1,000）**：删帧间隔毫秒表、run id、PR 轮次、#763/#951/#958 过程与「#524 嫌疑」排查故事（config 注释 L117-127 已持有同一证据）；保留：stable 按帧率计费的机理一句、处置=只按 project 放宽内层三层、显式 setTimeout/`{timeout}` 不动、排查先看 trace 与 screencast 帧间隔、降并发未落地、不得掩盖。
3. **L24（1,008→约 530，省 ~480）**：删三份拷贝漂移史、连红 5 次、settlePreview 退役过程；保留选择框 helper 强制与两种 skip 触发差异、浮层 helper 强制与「同步点是卸载非动画」一句（机理指 helpers 注释）、inputSlot 规则与禁文本谓词（理由指 ConfirmInfoDialog 注释）。
4. **L25（917→约 500，省 ~420）**：删 4 份拷贝名单、#640 轮次/日期、TZ 长篇机制；保留 helper 单点、UTC 禁令与一句后果、`dialogByTitle` 作用域与 PopoverContent 自带 role=dialog、两个例外台账（压成两句），并按 E2 补「`Date.UTC` 合成序列除外」。

**第二批：去重与外移到持有者（约省 2,670）**

5. **L20（1,635→约 835，省 ~800）**：删净值 D..D+4 枚举与「一一对应」展开（按 E3 改为「种子窗口与 spec NAV 联动，数值以两文件+契约测试为准」一句）；删 #820 删除史、nonce 论证与码长算术（helpers 注释已完整）；保留禁直连 DB 及本地/CI 差异、isolatedCode 规则要点、全新库纪律、repeat/shard 可复制命令（命令块约 150 字符）、900s 一句与「真实失败不得掩盖」（与 L29 末合并只出现一次）。
6. **L28（857→约 430，省 ~430）**：删 #665 成因故事与 mobile 放宽复述（与 L29 合并）；保留三层覆盖面、互不覆盖与小于总预算、`page.request` 30s 例外、显式 timeout/3_000 探针不动、改上界同步 config 注释；waitForRequest 按 E5 处理。
7. **L50（983→约 520，省 ~460）**：删「六处耦合」逐项枚举与 #490 失效叙事（守门测试即清单）；保留两列判定、标签+labeled 重跑+用完即摘/巡检、裸 skip 属形态列（一句，守门测试已锁）、改 workflow/脚本同步 `test_ci_e2e_compare.py`。
8. **L52（608→约 328，省 ~280）**：删 #466/#491 过程与未实现方案评估；保留 retries=2+flaky summary warning、产物缺失两档（成功缺 JSON 才 `--require-input` 红）、形态登记测试。
9. **L51（536→约 286，省 ~250）**：删 MySQL 权限逐理由复述与 caller 语法细节（两处均有持有者）；保留 reusable stack 单点、caller 限制一句、MySQL 账号指针、本地 SQLite 例外。
10. **L49（533→约 323，省 ~210）**：触发路径改「以 `ci_policy.json` 的 `e2e_morph` 为准」并保留「不含 workflows、workflow 改动走四栈」；删 #401/#467 史；分叉点只留一句并与 L55 合并。
11. **L53（492→约 302，省 ~190）**：保留采集三参数与「retry 洗平 flaky」半句、normalizer 指针与「Playwright 升级先跑 test_e2e_normalize」；TSV 六列保留列名一行，删状态枚举展开（脚本/测试持有）。
12. **L19（617→约 337，省 ~280）**：修正 auth.setup 路径；删两组合形态逐项枚举（指向 backend#3 与契约测试）与日期机制展开；保留凭据、storageState 缺省、契约硬失败、日期锚一句。

**第三批：其余 bullets、头部与 §2/§3 收尾（约省 2,110）**

13. **L17（334→~185，省 ~149）+ L18（241→~135，省 ~106）**：删 #354 历史句、「历史 P0 均如此」与 #171 dev 竞态史（config 注释持有）；保留影响面/CI 分工、静态 vs 运行时、standalone 与 managed 标记/禁复用。合计 ~255。
14. **L21（371→~221，省 ~150）**：删 ORDER BY 机理与 #354 旧惯例；保留三 helper、禁 first、硬失败、proxy 重定向。
15. **L22（364→~244，省 ~120）**：skip 定义与 L23 合并去重；红线压成一行 + backend#3 指针；保留改种子对照 spec 头与契约测试。
16. **L26（335→~175，省 ~160）、L27（423→~223，省 ~200）、L30（350→~200，省 ~150）、L31（329→~209，省 ~120）**：各删后果渲染/历史编号；规则句全保留；L31 治理句指向 visual-spec L285。合计 ~630。
17. **头部 L1–3（610→~460，省 ~150）**：触发文件枚举改为「触发面以 `ci_policy.json` `e2e_morph` 为准」+ 一句口语触发；保留四个文档链接、受管文档维护规范链接与 `e2e/`、`scripts/` 路径口径。
18. **§2（761→~631，省 ~130）**：四条现行前提全保留；删 #861 决策过程与重复强调，平台结论压成两句（根 AGENTS L28 散文引用「§2」，编号不可变）。
19. **§3 剩余（合计省 ~450）**：L45–47 删本地脚本删除史（~50）；L54 跨日噪音保留（省 ~20）；L55 与 L49 分叉点合并（~110）；L57–66 本地复现保留最小代码块+三句、删与正文重复的参数解释（~190）；L68 #414 压成一行（~80，**需拍板 D1**）。
20. **L32–33（193→~163，省 ~30）**：删「三用例」易腐计数（保留 auth 硬依赖）；projects 与镜像 skip 保留。

**合计保守节省约 7,150 非空白字符 → 预计落 ~9,170；即使部分动作只做到七成，也在 ~9.8k 内。** 若维护者驳回第四章的保留项，可再释放约 1,000–1,500，通向 ~7.7k（非必需）。

### 3.5 明确不建议删的「骨架句」（删了会改变约束）

- 「JSON 只有收集/全跳过/仅 setup 不算通过」（虽有代码强制，是验收口径）。
- 「缺种子组合或形态退化即硬失败，helper 不做优雅 skip」。
- 「spec 不得直连 E2E 数据库」与本地 SQLite/CI MySQL 差异。
- 「每次 E2E 必须使用全新种子库；不复用已监听服务」。
- 「禁止对 E2E_ACTIVE 跑 recalculate/catch-up/generate-next；推进场景自建隔离组合」。
- skip 三类条件数据 + 两类合法端专属 + 镜像文案点名 + 禁「桌面断言仅针对桌面项目」。
- 浮层/选择框/日历/toast/DatePicker 的 helper 与定位强制。
- 超时三层不互相覆盖、显式 timeout 不删、mobile 只放宽 project 预算。
- 形态列硬 fail / 结果列只披露 / 标签临时且巡检。
- 采集 `--retries 0 --workers 2 --trace retain-on-failure` 与「Playwright 升级先跑 test_e2e_normalize」。
- §2 的 POSIX 结论、端口独占、构建锁与产物目录（目检共用）。

---

## 四、删了会丢信息、必须维护者拍板的项

| # | 候选删除/外移内容 | 独有性与风险 | 建议 |
| --- | --- | --- | --- |
| D1 | L68 #414 compare job 不可单独重跑的 GitHub 语义（~200 字符） | 仓内唯一记载；删后只能翻 issue #414 或重新踩坑 | 保留一行结论（~80 字符）；或经维护者确认移到 `docs/runbooks/`（当前无 E2E/CI 排障 runbook，新建文件不满足最小变更，不建议本次做） |
| D2 | L54 跨 0 点产假 diff「重跑即愈」（75 字符） | 仓内唯一；与 #827 分支落后是两种信号，删后易被误报为夹具 bug | 保留 1–2 行（~45 字符） |
| D3 | L25 两个日历例外台账（share-change 刻意未并的 `toBeEnabled` 差异；datepicker 的 `data-day$="-18"`），约 200–250 字符 | 文档与 `helpers.ts:241` 注释两处；注释只记「刻意未并」，不记完整差异与第二类 | 建议压成两句保留在文档（测试语义例外是「为什么不能统一」的关键）；若外移需先扩写 helpers 注释 |
| D4 | L20 `--repeat-each`/`--shard`/900s 压力菜谱与码长算术（约 450 字符） | 码长算术在 helpers 注释有；**完整 shard 拆分命令与 900s 操作判据仅本文有** | 保留可复制命令 + 900s 一句（~250 字符）；算术删 |
| D5 | L57–66 双 worktree 本地 compare 菜谱（555 字符） | 脚本 `--help` 只给参数，不给「两份 worktree 仅 e2e 目录不同 + 两端口 + side」方法论 | 保留最小代码块与三句（~300 字符） |
| D6 | L22/L23 的治理禁句「桌面断言仅针对桌面项目」「skip 文案须点名镜像用例」（约 120 字符） | 属评审执行的措辞约束；`code-review.md` §4.5/§4.6 未收录该具体禁句，删后无第二处成文 | 保留；或由维护者决定同步进 code-review.md 后再从本文件删（跨文件改动需同 PR） |
| D7 | L31 主题「改 light 值同批改 golden 并走口径决策」（约 60 字符） | `visual-spec.md:285` 已有「改 light 值须先走口径决策」+ golden 钉住，基本覆盖 | 可删治理句、保留测试手法；注意 visual-spec 数字是 33 而非 33+1（E6），不影响本动作 |
| D8 | L24 测试侧「不得引入文本谓词同步点」（约 80 字符） | 实现侧理由在 `ConfirmInfoDialog.tsx` 注释，但「禁止再写 `settlePreview` 类等待」是测试约束，spec 里只有两处退役注释 | 建议保留一句禁令 + 组件指针 |
| D9 | L39 Windows 显式豁免结论（约 120 字符） | 根 `AGENTS.md:28` 有散文「Windows 见 E2E 指南 §2」；整删会让根指南指向落空且丢失平台口径 | **不可整删**；只删 #861 决策过程，结论压两句 |
| D10 | L32「auth.spec.ts 三用例」等易腐计数（~20 字符） | 数字已与当前一致，但增减用例即腐；setup project 依赖已表达硬依赖 | 删数字、留「auth 与 setup 是硬依赖」 |
| D11 | **长行 ratchet 处置方式**：本文件若整体重写，diff 会触碰全部 68 行，按 `code-review.md:140-145`「改到即拆，无存量豁免」，6 条 >800 长行（以及被改到的其他长行）必须在同 PR 拆成短 bullet，不能只做字符压缩保留长行 | 审查口径，非 CI 机器检查（`check_context_docs.py` 无行长阈值） | 方案默认按「重写即全拆」执行；若维护者选择外科式逐段删、不碰未改行，则未碰长行可保留为 #1058 存量——需明确选哪条 |
| D12 | 与 #1058 另一条「§1 拆快速路径/失败模式/归一化」线的分工 | 两线同改一个文件，分别合入必然冲突或二次漂移；锚点策略（保 H2 vs 随拆节改锚）影响 6 处链接 | 建议合并为一次重写：结构采用本方案 §3.2 的 H3 分组（等价快速路径/数据/契约/稳定性），H2 与锚点不动；若另线坚持改 H2 编号/标题，须同 PR 同步 §5.1 全部引用 |

---

## 五、风险与需要同步的引用

### 5.1 机器校验的链接/锚点（改标题或路径会直接让 CI 的 `Check context documentation` 红，步骤见 `ci.yml:934`）

- [`docs/reference/code-review.md:115`](file:///workspace/investring-jane0g7b/docs/reference/code-review.md#L115) → `#1-e2eplaywright`
- [`docs/reference/code-review.md:128`](file:///workspace/investring-jane0g7b/docs/reference/code-review.md#L128) → `#3-归一化对比纯测试重构验证`
- [`docs/reference/code-review.md:145`](file:///workspace/investring-jane0g7b/docs/reference/code-review.md#L145) → `#1-e2eplaywright`（#1058 第 8 项引用）
- [`frontend/AGENTS.md:74`](file:///workspace/investring-jane0g7b/frontend/AGENTS.md#L74) → `#2-运行前置检查`
- [`frontend/AGENTS.md:88`](file:///workspace/investring-jane0g7b/frontend/AGENTS.md#L88) → `#1-e2eplaywright`
- [`backend/AGENTS.md:195`](file:///workspace/investring-jane0g7b/backend/AGENTS.md#L195) → `#1-e2eplaywright`
- 根 [`AGENTS.md:28`](file:///workspace/investring-jane0g7b/AGENTS.md#L28) 散文「Windows 见 E2E 指南 §2」：`check_context_docs.py:150-155` 会把散文 §N 解析到真实编号标题，§2 编号/标题不可变。
- 纯文件链接（无锚点，路径不可变）：根 `AGENTS.md:18-19`、`frontend/AGENTS.md:3-4,68`、`docs/reference/frontend-component-contracts.md:3`。
- 受管文件清单与模块解析基：`scripts/check_context_docs.py:17`（MANAGED_DOCS）、`:99`（MODULE_BASES，含 `backend/tests/integration/`）、`:93`（LOCKFILE）；影响面测试断言文件仍是入口指南：`scripts/tests/test_impact.py:59-62,138`。**不可删除/移动本文件。**

### 5.2 代码/注释中的散文 §引用（无机器校验，拆节后需人工更新措辞）

- [`frontend/e2e/helpers.ts:241`](file:///workspace/investring-jane0g7b/frontend/e2e/helpers.ts#L241)：指向「§1 的台账：share-change 的 pickDay」——若台账移出/改名需同步。
- [`frontend/e2e/helpers.ts:798`](file:///workspace/investring-jane0g7b/frontend/e2e/helpers.ts#L798)：指向「§1『E2E（Playwright）』的『净值夹具』条」。
- [`frontend/e2e/cash-flows.spec.ts:1208`](file:///workspace/investring-jane0g7b/frontend/e2e/cash-flows.spec.ts#L1208)：「e2e/AGENTS.md §1」toast 条。
- [`frontend/e2e/product-detail.spec.ts:340`](file:///workspace/investring-jane0g7b/frontend/e2e/product-detail.spec.ts#L340)：「§1 与 frontend/AGENTS.md §5」。
- [`frontend/e2e/regression.spec.ts:486`](file:///workspace/investring-jane0g7b/frontend/e2e/regression.spec.ts#L486)：禁「把未证前提写进 skip」的同源引用。
- [`frontend/scripts/visual-shot.mjs:61`](file:///workspace/investring-jane0g7b/frontend/scripts/visual-shot.mjs#L61)：「种子契约组合（见 e2e/AGENTS.md §1）」。
- [`frontend/src/components/shared/PortfolioListContent.tsx:361`](file:///workspace/investring-jane0g7b/frontend/src/components/shared/PortfolioListContent.tsx#L361)：定位器契约。
- [`frontend/playwright.config.ts:127`](file:///workspace/investring-jane0g7b/frontend/playwright.config.ts#L127)：「见 frontend/e2e/AGENTS.md §1」（mobile 降并发待落地）。
- [`.github/workflows/e2e-stack.yml:327`](file:///workspace/investring-jane0g7b/.github/workflows/e2e-stack.yml#L327)：「见 frontend/e2e/AGENTS.md §3」。
- `frontend/vitest.config.ts:45` 为纯文件引用，无节号。

### 5.3 源码锚点指纹锁

- [`context-anchors.lock.json:41`](file:///workspace/investring-jane0g7b/context-anchors.lock.json#L41) 锁定 `frontend/e2e/AGENTS.md|backend/tests/integration/test_seed_contract.py::TestE2EActiveContract` 的指纹。建议压缩时**保留该 `` `...::TestE2EActiveContract` `` 锚点 token**（字符成本极低）；若改写导致锚点消失，检查器不判孤儿锁（`check_context_docs.py:440-447` 只遍历当前文档中的锚点），但下次 `--refresh-anchors` 会移除该键；若锚点目标内容变化则须按提示跑 `python3 scripts/check_context_docs.py --refresh-anchors`（会改锁文件，属另一条显式动作，需在 PR 说明）。

### 5.4 压缩后可能被弱化的关键约束（单点记载风险）

1. **#414 重跑语义、跨日噪音**：仓内仅本文件（D1/D2），删前必须拍板。
2. **两个日历例外台账**：第二条例外（`data-day$="-18"` 不属规则面）在 spec 代码里只有选择器、没有「为什么不统一」的说明（D3）。
3. **文本谓词同步点禁令（settlePreview 教训）**：测试侧仅本文件 + 两处退役注释（D8）。
4. **标签「用完即摘」流程**：CI 只在长期挂载时变红，不会自动摘标；操作纪律主要靠 `code-review.md:128` 与本文件两处。
5. **「不得用 retries/删断言/固定 sleep 掩盖真实失败」**：在 L20 与 L29 两现，压缩时必须保留至少一处总纲句，否则 #958 残余抖动期的处置口径会弱化。
6. **waitForRequest 超时归属（E5）**：两处现行文档口径不一，压缩不是删除该条的时机，应先裁定再落权威正文。
7. **#1058 拆节线撞车**：若另一条线先把 §1 改为无 `#1-e2eplaywright` 锚点的结构，本方案的预算与引用清单需重做；建议合并为同一次重写、同 PR 更新 5.1/5.2 全部引用，并跑 `python3 scripts/check_context_docs.py` 与 `python3 scripts/verify.py plan --base origin/main` 验证影响面。

### 5.5 改写后的建议验证（实施 PR 执行，本方案不代跑修改）

```bash
# 字符/长行复测（仓库口径）
python3 - <<'PY'
text=open('frontend/e2e/AGENTS.md',encoding='utf-8').read()
print('non-ws:', len(''.join(text.split())))
for i,l in enumerate(text.splitlines(),1):
    n=len(''.join(l.split()))
    if n>800: print('LONG', i, n)
PY
# 文档链接/锚点/源码锚点锁
python3 scripts/check_context_docs.py
# 影响面与入口指南断言
.venv/bin/python scripts/verify.py plan --base origin/main
python3 -m pytest scripts/tests/test_impact.py -q
```

---

## 附：本次分析实际核对过的主要证据文件

`frontend/e2e/AGENTS.md`、`frontend/playwright.config.ts`、`frontend/e2e/helpers.ts`、`frontend/e2e/fixtures/auth.setup.ts`、`frontend/e2e/{auth,platform-select-search,trade-in-transit,datepicker-in-dialog,share-change-cash-pay-date,cash-flows,portfolio-delete,theme}.spec.ts`、`frontend/eslint.config.mjs`、`frontend/src/components/ui/date-picker.tsx`、`frontend/src/components/shared/ConfirmInfoDialog.tsx`、`frontend/AGENTS.md`、`backend/AGENTS.md`、`backend/tests/seed_base.py`、`backend/tests/integration/test_seed_contract.py`、`backend/scripts/run_e2e_backend.py`、`backend/app/routers/portfolios.py`、`scripts/{verify.py,local_stack.py,ci_policy.json,e2e_normalize.py,e2e_morph_compare.py,e2e_flaky_summary.py,check_context_docs.py}`、`scripts/tests/{test_ci_e2e_compare.py,test_e2e_morph_compare.py}`、`.github/workflows/{ci.yml,e2e-stack.yml,label-hygiene.yml}`、`docs/reference/{code-review.md,frontend-component-contracts.md}`、`docs/design/visual-spec.md`、`context-anchors.lock.json`。
