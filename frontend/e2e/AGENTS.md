# frontend/e2e/AGENTS.md — 前端 E2E 指南

> 本文件只保留三类内容：代码/配置/测试里读不到的隐性契约、本仓特有的约定、不读必然翻车且无护栏的坑。运行命令与参数读 `scripts/verify.py`、`scripts/local_stack.py`，超时/project/服务形态读 `frontend/playwright.config.ts` 注释，helper 机理读 `frontend/e2e/helpers.ts` 各符号 JSDoc，CI 对比读 `.github/workflows/` 与 `scripts/tests/test_ci_e2e_compare.py`。前端通用约定见[前端模块指南](../AGENTS.md)，业务语义见[业务规则](../../docs/reference/business-constraints.md)，种子形态归[后端指南「种子数据单一事实来源」](../../backend/AGENTS.md#3-种子数据单一事实来源)，文档维护见 [AI 文档规范](../../docs/reference/documentation.md)。路径口径：`e2e/…` 相对 `frontend/`，`scripts/…` 相对仓库根。

## 1. E2E（Playwright）

### 1.1 共享种子与数据红线

- 登录 setup 的真实文件是 `frontend/e2e/fixtures/auth.setup.ts`（不是 `frontend/e2e/auth.setup.ts`）；storageState 默认落 `e2e/.auth/admin.json`，由 setup project 生成。
- **净值夹具与重灌菜谱**：净值窗口由 `backend/tests/seed_base.py` 的 `seed_e2e_active()` 统一铺设，`frontend/e2e/trade-in-transit.spec.ts` 的 `NAV` 常量与种子窗口口径跨文件绑定，任改其一都会让净值断言失效；契约由 `` `test_seed_contract.py::TestE2EActiveContract` `` 锁定，但锁的只是种子侧。复用同一后端二跑撞 `ALREADY_EXISTS` 时，重启 `scripts/local_stack.py e2e` 走全新独占库重灌，不要改 code 绕开：runner 每次新建库、不 drop 旧库。
- **spec 不得直连 E2E 库注入夹具**：本地后端可用 `--database`/`E2E_DB_PATH` 指向独占 SQLite（路径已存在即拒绝），但 CI 的 `.github/workflows/e2e-stack.yml` 只注入 `DATABASE_URL`（MySQL）、不设 `E2E_DB_PATH`。在 spec 里直连该变量写夹具会本地绿、CI 红，且没有静态护栏。
- **`E2E_ACTIVE` 是跨 spec 共享的固定契约组合**：禁止对它跑 recalculate/catch-up/generate-next 等会改写固定快照与可编辑窗口的操作；`auto_confirm` 不确认调仓，到期 pending 调仓会阻断快照推进，这类场景用 `helpers.ts::isolatedCode`/`isolatedPortfolioCode` 自建隔离组合。后端行为虽有契约测试，但锁不住共享库被污染后以跨 spec flaky 呈现的问题。

### 1.2 定位、skip 与 helper 边界

- 进业务页一律走 `helpers.ts::gotoPortfolioDetail`/`gotoPortfolioSubpage`/`portfolioPath` 按 code 直达，不要在组合列表上用 `.first()`：`backend/app/services/portfolio_service.py` 的 `list_portfolios()` 查询没有 `ORDER BY`，首项不确定。`portfolioPath` 恒为桌面路径，mobile 由 `src/proxy.ts` 按 UA 重定向到 `/m`。
- **skip 语义没有自动守门**：`test.skip` 只允许两类条件——条件性数据缺失、真实端专属（功能缺失或输入设备语义缺失）。双端镜像用例应去重而不是 skip；写下「移动端无此页/路由」前先核实 `src/app/m/portfolio/[code]/` 与双端共用的 `components/shared/*Content.tsx`（`variant` 多只改布局），移动筛选栏先经 `helpers.ts::openFilterPanelIfMobile` 展开。端专属 skip 文案必须写清具体缺失，禁用「桌面断言仅针对桌面项目」这类把镜像用例笼统排除的文案（该句全仓只出现在本指南，无 lint/测试拦截）。
- **helper 收敛时两处日历代码刻意不并回 `pickCalendarDay`**：`frontend/e2e/share-change-cash-pay-date.spec.ts` 内同名 `pickDay` 在点击前多一道 `toBeEnabled()` 断言，合并会改变语义；`frontend/e2e/datepicker-in-dialog.spec.ts` 用 `data-day$="-18"` 月内日后缀选择器处理跨月固定日，不走完整 ISO 的 `data-day` 路径。
- **Dialog 内 DatePicker 的 `id` + `<Label htmlFor>` 是 E2E 定位契约**：spec 用 `dlg.locator("button#<id>")` 定位；多日期表单缺 `id` 时只能退化为文案正则加 `.first()`，会取错按钮，缺 `htmlFor` 时 `getByLabel` 不可用。eslint 与 `scripts/tests` 均无这条规则。
- **写新 spec 的 helper 边界**：机理细节都在 `frontend/e2e/helpers.ts` 各符号 JSDoc 与 `frontend/playwright.config.ts` 注释里，这里只点名不读会静默踩坑、且调用点没有护栏的约定：
  - 浮层开合与同步一律走 `helpers.ts::openPopover`/`settlePopovers`；弹窗按标题收窄走 `helpers.ts::dialogByTitle`（Radix Popover 自带 `role="dialog"`，嵌套 `getByRole("dialog")` 会收窄失败）；日历选择走 `helpers.ts::pickCalendarDay`（作用域、翻页基准、父容器 overflow 前提见其 JSDoc）。不要手搓触发点击，探针与分支预算见 `openPopover` 的 JSDoc。
  - modal 内 toast 断言只能用 `page.getByTestId('toast-card')`（已由 `helpers.ts::toastByTitle` 封装）：直接按 role/标题查询会被 modal 的 aria-hidden 树挡住，原因见该符号 JSDoc。
  - 日期串一律走 `helpers.ts::toISODate`，禁止 `toISOString().slice(0,10)`：UTC 切日错误只在 UTC+8 的 00:00–07:59 出现，CI 跑 UTC 反而测不到；交易日推算走 `helpers.ts::nearestTradingDay`/`latestTradingDayOnOrBefore`（内部请求 `/api/trading-calendar`），不要在 spec 用 `new Date()` 自判交易日。
  - 冻结页面时钟（`page.clock.install`/`setFixedTime`）且锚点可能落在真实 7 天登录凭证有效期之外时，一律走 `helpers.ts::installFixedClock`（装时钟同时把 localStorage 的 `token-expires-at` 保全为远期值）；裸调固定时钟会触发前端强制续期并因 renew 响应时间过不了假时钟校验而整页报错，机理、例外（`auth-lifecycle.spec.ts` 禁止使用）与「不覆盖时钟安装后的用例内 UI 登录」边界见该 helper JSDoc。
  - 「浮层有没有开成」与「有没有数据可 skip」是两阶段触发，`helpers.ts::pickFirstProduct` 与其内部函数 `firstOptionOrSkip` 刻意不合并；做 helper 收敛时不要合成一个 skip，理由在 `pickFirstProduct` 的 JSDoc。

### 1.3 压测与 mobile webkit 抖动

- **整 spec × `--repeat-each 10` 会撞 900s 进程硬等待**：`scripts/local_stack.py` 对 playwright 子进程是裸 `wait(timeout=900)`，超时即杀；重复压测用 Playwright 原生 `--shard=<N>/4` 拆段，每段由 runner 起全新栈与库（透传入口 `scripts/verify.py run e2e -- <playwright 参数>`；隔离码码长与越界 fail-loud 边界见 `helpers.ts::isolatedCode` 的 JSDoc）。
- **mobile webkit 停在 `waiting for ... stable` 先查 trace，不要先怀疑浮层**：低核数 `--workers=2` 下帧间隔可达秒级，耗尽点击前的 stable 检查；排查先看失败 artifact `trace.zip` 的 screencast 帧间隔（capture 的 `--trace` 取值经 `e2e-stack.yml` 的 `trace` 入参单点给出、默认 `retain-on-failure`；本地缺省 `on-first-retry` 在 `--retries 0` 下不产 trace）。处置只有 `frontend/playwright.config.ts` mobile project 的预算单点放宽；禁止用 retries、删断言或固定 sleep 掩盖。采集参数 `--workers=2` 与 trace 取值来源（`inputs.trace` + 默认值 `retain-on-failure`）被 `scripts/tests/test_ci_e2e_compare.py` 钉住，改 `.github/workflows/e2e-stack.yml` 必须同步该测试；mobile 降并发尚未落地（`playwright.config.ts` 注释反向指向本节）。
- **CI 并发是 2 shard × 2 workers，不是加单机 worker**（#1195，#763 的 2 物理核约束不变）：`e2e-stack.yml` 的 `e2e` matrix `shard: [1,2]` 各自起独立 runner 与全套栈、单机仍 `workers=2`（`playwright.config.ts` 不改），命令显式带 `--shard=${{ matrix.shard }}/2`。Playwright 的 `setup` 是 dependency project、不参与分片切分，**每个 shard 都会重建并执行一次登录 setup**（合并 JSON 里 `setup` 执行数为 2，未分片为 1）；chromium/mobile 业务用例仍各自只落一个 shard。不做跨 shard 共享 auth artifact。

## 2. 运行前置检查

- `scripts/local_stack.py` 顶层依赖 `fcntl`/`os.killpg`，本地 E2E/visual 的进程管理只支持 POSIX（Linux/macOS/WSL），Windows 原生请用 WSL 或 CI；`scripts/verify.py plan` 与 `run env` 懒加载该模块，因此这两个子命令可在任意平台做影响面与环境核对。
- E2E 与 visual 共用的其余前置约定以代码为唯一持有者，本文件不复制：前端依赖安装口径（`npm ci`、`verify-frontend.sh`）见 [前端指南「质量门禁」](../AGENTS.md#2-质量门禁)；端口占用即拒且不杀未知进程、并行 worktree 须用 `scripts/local_stack.py` 的 `--backend-port`/`--frontend-port` 显式换端口、构建锁与 standalone 环境变量、产物目录不作为缓存，见 `scripts/local_stack.py`、`scripts/verify-frontend.sh` 与 `frontend/playwright.config.ts`。

## 3. 归一化对比（纯测试重构验证）

纯测试重构（helper 收敛、skip 复核等）须证明 pass/skip 形态未变。判定本体是 `scripts/e2e_morph_compare.py`，归一化是 `scripts/e2e_normalize.py`，按 project 的耗时汇总（执行数/总时长/p50/p90 与「用例总时长 ÷ 墙钟」的有效并行度）是 `scripts/e2e_durations.py`（单测 `scripts/tests/test_e2e_durations.py`；**仅人工对下载的 artifact 执行，不接 CI**，#1190）；触发路径集合、TSV 六列与 status 双枚举、CI 六处耦合、MySQL 最小权限账号、flaky 汇总两档判红分别以 `.github/workflows/ci.yml` 的 changes job、`.github/workflows/e2e-stack.yml`（caller 硬约束见该文件头注释）、`scripts/e2e_normalize.py` 头注释、`scripts/tests/test_ci_e2e_compare.py`、`scripts/tests/test_ci_mysql_account.py` 为准（均有测试或 CI 守门，本节不复制）。以下只留代码读不到的操作语义：

- **预期形态变化走标签豁免**：增删用例、改 skip 文案或 skip 状态属于形态差异，compare 硬 fail；给 PR 加 `e2e-morph-expected` 标签后，labeled 事件触发重跑并把 compare 转为 warning 放行；标签用完即摘，长期挂载会被 `.github/workflows/label-hygiene.yml` 巡检点名。
- **跨 0 点的假形态 diff**：两侧 capture 跨午夜起跑时，`backend/tests/seed_base.py` 中 `date.today()` 锚定的动态种子日期窗口落到不同日期，可能产出整行差异；重跑同一 run 即愈，不要据此修改归一化规则。
- **compare 被 skip 后不能单独 rerun**：capture 失败导致 compare 跳过时，GitHub 对 compare 的单独 rerun 返回 cannot be rerun；须重跑失败的 capture job（级联带起 compare 与 `CI OK`），或整 run 重跑。
- **分片产物链：blob → `merge-reports` → canonical 单 JSON / HTML**（#1195 方案 A）：分片运行步用 `--reporter=list,blob` 且只写 `PLAYWRIGHT_BLOB_OUTPUT_FILE`，不再直接产 JSON/HTML。内部产物 `blob-<artifact_prefix>-s<i>`（必需，`if-no-files-found: error`）与 `diag-<artifact_prefix>-s<i>`（分片 trace/截图/后端日志，`continue-on-error`）只作中间与诊断用途；merge job 下载 `blob-<artifact_prefix>-s*` 后先摊平到单层目录并显式校验 zip 数恰为 2（用 `set -C` 跨平台不覆盖写法，macOS 本地可复跑；缺片/多片打 `::error::` 并 exit 1，因为 `merge-reports` 只拒 0 片、1 片会静默合并），再合并产出 canonical `e2e-raw-<side>`（单 JSON，供 normalizer/compare）与 `playwright-report`（merged HTML），并额外上传 3 天短保留内部诊断品 `merged-json-<artifact_prefix>`（main 合并 JSON，供 `e2e_durations.py` 复算 main 口径，勿作 compare 输入）。`merge-reports` 对「有用例失败」退出 0、仅 reporter 自身故障退出非 0，所以 capture 的「采集 job 绿、由 compare 判定」契约不变；flaky 汇总移到 merge job 以 `needs.e2e.result` 驱动原两档判红。
- **`e2e_durations.py` 读合并 JSON 的口径**：合并后的 `stats.duration` 是跨 shard 的最早开始→最晚结束跨度（可近似墙钟，不等同单机测试步时长），因此合并口径「用例总时长 ÷ 墙钟」≈ 两片并行度之和（目标 ≥3.4×），单 shard 并行度（≈1.95×）须看各 shard 自身的步时长/单片统计。核对执行数/跳过 parity 用 `--projects chromium,mobile`（不传 `--projects` 时脚本默认也滤掉 `setup`），setup 每 shard 双跑多出的 1 次按 #1195 Q4① 单列披露、不计入业务用例 parity；缺片反向验证或结构改动后若三守卫报错，先查合并形态而不是放宽守卫。
- **本地比对方法**：开两份 worktree，应用代码保持相同、仅 `frontend/e2e` 不同（baseline 侧按 base 与 head 的分叉点检出 e2e 目录），各自用 `scripts/verify.py run e2e` 起独立栈（第二份换端口），产物分别归一化后再比对；测试失败仍会产出 JSON，缺报告不能当作空结果：

```bash
python3 scripts/e2e_normalize.py --input <baseline>/playwright.json \
  --output <baseline>/rows.tsv --projects chromium,mobile --side baseline
python3 scripts/e2e_normalize.py --input <candidate>/playwright.json \
  --output <candidate>/rows.tsv --projects chromium,mobile --side candidate
python3 scripts/e2e_morph_compare.py --base <baseline>/rows.tsv \
  --candidate <candidate>/rows.tsv
```
