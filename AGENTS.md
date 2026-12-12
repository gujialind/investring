# InvestRing 开发指南 (AGENTS.md)

> AI 编程助手的项目入口：项目地图、任务路由、跨域不变量摘要与动作边界。完整业务规则只在专题文档维护；源码与文档的分工及冲突处理见[文档规范](docs/reference/documentation.md#doc-ownership)。

## 1. 项目概览

**InvestRing** 是供个人和家庭使用的净值化投资组合记账系统，支持多投资人、公募基金（场内 ETF、场外 OEF/LOF、港互认）与现金。股票仅为分类维度（`asset_class_code="ASSET_STOCK"`），暂不支持个股持仓。所有资产人民币计价，无汇率换算。

| 目录 | 内容 |
| --- | --- |
| `backend/` | FastAPI + SQLAlchemy；应用、迁移与测试 |
| `frontend/` | Next.js App Router，桌面/移动双端 |
| `ir-cli/` | 独立轻量 HTTP CLI（typer + httpx） |
| `nginx/`、`scripts/`、`docker-compose*.yml` | 部署与运维 |

技术栈版本以各栈依赖文件为准；后端入口 [app/main.py](backend/app/main.py)，前端入口 `npm run dev`，CLI 入口与运行要求见 [ir-cli 指南](ir-cli/AGENTS.md)。

模块操作细节分别在 [backend/AGENTS.md](backend/AGENTS.md)、[frontend/AGENTS.md](frontend/AGENTS.md)、[ir-cli/AGENTS.md](ir-cli/AGENTS.md)。**编写或迁移文档先读 [AI 文档规范](docs/reference/documentation.md)**；其他工具只引用这套规范，不复制正文。

## 2. 按任务加载

先定位章节/符号，再读取必要正文；多类型任务取并集，不默认加载全部专题或完整 CLI 手册。

「路径前缀」列是机器字段：`scripts/impact.py` 按前缀匹配推导最低必读集；写 `—` 表示该行由任务而非路径触发，不参与路径推导。

| 任务 | 路径前缀 | 默认加载 | 验证入口 |
| --- | --- | --- | --- |
| 后端业务 | `backend/` | [后端指南](backend/AGENTS.md) §1.1（分层目录）+ §1.2（路由 API）+ §1.3 目标服务条目 + §1.5（配置与运行）+ §2（影响面表）；[通用保护](backend/agents/common.md)（跨任务约束：事务边界、领域异常、用户文案、认证与代理凭证）；[业务规则](docs/reference/business-constraints.md) 对应 rule-* 锚点；目标服务及相关测试；DB 迁移加读 [deploy-rollback](docs/runbooks/deploy-rollback.md) §4.3 | [后端指南](backend/AGENTS.md) §2 的影响面表 |
| 前端交互 | `frontend/` | [前端指南](frontend/AGENTS.md) §1.1（双端路由与 basePath）+ §1.2（组件复用）+ §1.3（日志）+ §2（质量门禁），§3 单测仅改测试时读；目标页面与 API 契约；涉及业务时读对应规则 | [前端指南](frontend/AGENTS.md) §2 质量门禁与影响面 E2E；运行 E2E / 目检才适用：[前端指南](frontend/AGENTS.md) §4/§5 与 [E2E 指南](frontend/e2e/AGENTS.md) |
| 前端视觉 | `frontend/`, `docs/design/` | 前端交互的入口 + [visual-spec](docs/design/visual-spec.md) 相关节（如 §14 交互反馈，按任务取节） | [前端指南](frontend/AGENTS.md) §5 的双端目检；目检与 E2E 共用本地栈，运行前提见 [E2E 指南](frontend/e2e/AGENTS.md) §2 |
| CLI | `ir-cli/` | [CLI 指南](ir-cli/AGENTS.md)（短，整份）；[CLI 手册](ir-cli/CLI_MANUAL.md) 对应命令组（先 `ir schema --index` 定位，不整份加载） | CLI 单测与响应字段契约检查 |
| 发布与运维 | `.github/`, `scripts/`, `docs/runbooks/` | [versioning](docs/reference/versioning.md) §4（发布流程）/§5（镜像标签）；目标 workflow、相关 runbook；依赖升级（[后端指南](backend/AGENTS.md) §6、[前端指南](frontend/AGENTS.md) §3 vitest 同版约束）；CI 门禁/策略脚本（[ci_policy.json](scripts/ci_policy.json)、[scripts/tests/](scripts/tests/)，跨栈非仅前端 E2E）；一次性操作 [server-init](docs/runbooks/server-init.md)、安全扫描响应 [security-scan-response](docs/runbooks/security-scan-response.md) | 版本/契约验证及 runbook 的成功与恢复判据；CI 门禁合入条件见 [code-review](docs/reference/code-review.md) §5.3 |
| 日志与任务记录 | — | 模块指南 + [logging](docs/reference/logging.md) 对应锚点（logging-runtime / logging-audit / logging-tasks） | 对应服务/任务日志测试 |
| 代码审查 | — | [code-review](docs/reference/code-review.md) §1–§3（边界·输入·五问）+ §4 命中风险项 + §5 判定与合入条件 + §6.1 结论字段 + §6.2 修后复核；本次变更涉及的规则 | L2 语义审查，不重复 CI 的 L1 检查 |
| 文档变更 | `docs/`, `AGENTS.md`, `CLAUDE.md`, `.github/PULL_REQUEST_TEMPLATE.md` | [documentation](docs/reference/documentation.md) 的[任务入口](docs/reference/documentation.md#doc-reading)：核心流程必读，专项按任务加读；持有正文的专题及其引用方 | `python scripts/check_context_docs.py` 与相关契约/测试 |

### 本地验证入口

从仓库根运行 `.venv/bin/python scripts/verify.py plan --base origin/main` 查看既有 CI 策略的影响面；`run contract`、`run e2e -- <参数>`、`run visual -- <参数>` 分别执行契约、隔离 E2E 与截图，`run env` 核对当前解释器已装包与 `backend/requirements.txt` 声明钉版的漂移，`--json` 输出机器可读结果（#619）。E2E 的运行前提与参数入口见 [E2E 指南](frontend/e2e/AGENTS.md)，两者共用的本地栈前提在其[运行前置检查](frontend/e2e/AGENTS.md#2-运行前置检查)，目检入口见[前端指南](frontend/AGENTS.md#5-目检视觉验证)。**平台口径**：`contract`/`e2e`/`visual` 以 POSIX 为准、`plan`/`env` 跨平台，Windows 本地限制与豁免见 [E2E 指南](frontend/e2e/AGENTS.md) §2。

`plan` 不是验证，单次 `run` 不是全任务验收；每次真实执行、不缓存跳测，输出范围、状态和日志引用，不替代对应业务测试、人工看图或必需 CI。`scripts/check_openapi_stop.py` 仅提供契约 Stop 适配；宿主接线需单独确认，不自动修改私有配置。

### 跨域不变量摘要

下列只作导航，完整定义、原因和例外以链接正文为准。

- [双层账本](docs/reference/business-constraints.md#rule-ledger)：投资人组合份额与内部产品持仓分账，只有申赎改变组合份额。
- [组合生命周期](docs/reference/business-constraints.md#rule-portfolio)与[投资人份额](docs/reference/business-constraints.md#rule-investor)：状态和可用量不能靠列表/快照字段猜测。
- [产品与市场](docs/reference/business-constraints.md#rule-product)：确认间隔与快照取价滞后是独立机制。
- [现金账本](docs/reference/business-constraints.md#rule-cash)：按平台分账，CASH 腿显式落账；在途计市值、不计可用现金。
- [快照](docs/reference/business-constraints.md#rule-snapshot)：严格交易日连续、严格取价；整体回滚与允许的单笔自动确认失败必须区分。
- [生命周期](docs/reference/business-constraints.md#rule-lifecycle)：确认、回退、取消与配对腿的操作边界由业务矩阵决定。
- [申赎](docs/reference/business-constraints.md#rule-subscription)、[调仓](docs/reference/business-constraints.md#rule-trade)、[份额事件](docs/reference/business-constraints.md#rule-event)：各自定价和生效日期不能互相套用。
- [数值口径](docs/reference/business-constraints.md#rule-precision)与[交易日](docs/reference/business-constraints.md#rule-trading-day)：使用统一量化入口及交易日历，不自造舍入/工作日判断。

### 高频实现与测试入口

| 主题 | 实现 | 代表性测试 |
| --- | --- | --- |
| 金额/份额/净值量化 | [quantize.py](backend/app/utils/quantize.py) 的三个 helper | [test_quantize.py](backend/tests/unit/test_quantize.py) |
| 交易日 | [trading_utils.py](backend/app/services/trading_utils.py) | [test_trading_day.py](backend/tests/integration/test_trading_day.py) |
| 快照事务 | [snapshot_service.py](backend/app/services/snapshot_service.py) 的 recalculate_snapshots | [test_snapshot_service.py](backend/tests/unit/test_snapshot_service.py) |

## 3. 开发流程约定

> 单人 + AI 协作。以下约束动作边界；代码是当前实现事实来源，不用推测替代读取。

### 3.1 分支模型（GitHub Flow，单长期分支，issue #211）

- `main` 是唯一长期分支与生产交付线，受 ruleset 保护：禁删除/强推、require PR、required check `CI OK`。
- 一切改动从最新 `origin/main` 拉短命分支，经 PR 合入 main；不从本地旧 ref 重建。命名用 `feature/<issue号>-<简述>`、`hotfix/<issue号>-<简述>`；按下方 Issue 约定免开 issue 的小修可用 `hotfix/<简述>`。AI 可用 `trae/`、`codex/` 前缀；多 Agent 隔离并行开发用 `agent/<简述>`（由 `scripts/agent-spin` 建，worktree 落点 `<repo>/.worktrees/`，回收用 `scripts/agent-clean`，#793）。
- 合入 main 触发 CI → CD；纯文档合入不重建镜像、不重部署、不推进 deploy 标签（机制见 [code-review](docs/reference/code-review.md) §5.3）。
- PR 触发器禁止添加 paths-ignore（docs-only PR 仍须产出 CI OK）；路径模式只按后缀/目录精确匹配，不扩大到漏掉代码（机制见 [code-review](docs/reference/code-review.md) §5.3）。
- 手动部署（deploy.yml workflow_dispatch）只对服务器已保留的发布（release-id）操作，显式区分 redeploy / rollback / migrate；migrate 须附服务器 `bootstrap status` 的 DB 状态指纹授权。

### 3.2 Issue 约定

- 新功能、大改、涉及业务规则或 DB 迁移必须先提 issue；影响面大或需留痕的 bug 同样如此。需留痕的决策、延期缺陷或跨 PR 工作使用 issue；局部 bug 可直接修复、验证并在 PR 说明，不强制另开 issue（#608）。
- 按 `.github/ISSUE_TEMPLATE/` 的 bug_report / feature_request / chore 模板提交。
- 标题使用 `[bug]` / `[feat]` / `[chore]`（含文档和运维），与 Conventional Commits 对齐。
- 任务级 SPEC、方案版本与待实施状态按[方案承载与开工复核](docs/reference/documentation.md#doc-issue-spec)维护；方案确认不等于实施授权，小 bug/chore 保持轻量（#929）。
- **口径偏离 issue 原文就回填正文**：改口径、收窄/放宽验收措辞或延期某条时，回填 `评估结论` / `验收断言` 等原文所在节并写明原因，评论只作补充；关闭前逐条核对，未达项保持未勾选并给 follow-up 链接。正文是跨 PR 的稳定持有处，不回填则后来者照旧文案对账会把正确实现判成回归（#595/#598）。

### 3.3 PR 约定

- 使用 [.github/PULL_REQUEST_TEMPLATE.md](.github/PULL_REQUEST_TEMPLATE.md)。同目标、可共同验收的小改可合并，不要求一 issue 一 PR，不按行数或每日数量凑批。
- 审查标准、分级处置与规模护栏见 [code-review](docs/reference/code-review.md)。CI 已强制的 lint、类型、构建、测试和契约漂移属 L1，审查不重复。
- L2 审查由维护者发起、结论以 PR 评论留痕，PR 正文不写审查结论，见[合入条件](docs/reference/code-review.md#review-merge)（#633）。
- 改 PR base 不触发 CI：retarget 后须 close/reopen 或推新 commit 触发，不等空 checks 自行补齐（机制见 [code-review](docs/reference/code-review.md) §5.3）。

### 3.4 commit 信息

Conventional Commits：`fix:` / `feat:` / `docs:` / `refactor:` / `chore:`，简述目的并尽量带 issue 号，如 `fix(snapshot): 快照净值严格匹配 (#96)`。

<a id="ai-agent-rules"></a>
### 3.5 AI AGENT铁律

1. **改完必须验证，以证据交付**：按第 2 节任务入口及模块指南圈定影响面，本地相关检查与测试必须通过，拿不准宁宽勿窄；前端还须实际操作验证，按模块指南完成必要的双端目检。CI 兜底不替代本地验证。交付说明改动、验证结果和未覆盖项；验证不了不提交，不把未运行写成通过。
2. **开发负责闭环，排查/审查不越权修复**：已授权开发范围内的实现、自检和修复直接推进，本次改动引入的问题必须修复并回归验证；专项排查/审查及任务外发现先核实并报告证据、影响与建议，不顺手改代码。可选建议不自动派生任务，确需跟进时按 Issue 约定经授权登记。任务外问题若阻塞验收，先确认是否扩围；审查分级处置及机械修例外遵循[审查规范](docs/reference/code-review.md#review-disposition)，不得以 follow-up 绕过阻塞项。
3. **只做最小必要变更，保护已有工作**：不夹带无关重构，不引入未明确要求的依赖或表结构变更；获准的 DB 变更必须同步提供 Alembic 迁移。修改前检查工作区状态，不覆盖用户或其他 agent 的改动，不擅自清理其他 worktree 的进程或数据。
4. **文档按需同步，其他操作另行授权**：按 [AI 文档规范](docs/reference/documentation.md#doc-sync)在同一次提交中同步受影响文档、引用与生成契约，无需同步时说明理由；决策留痕按 Issue 约定执行。**正文同步持续授权**（#929）：当前任务已关联 issue/PR 的正文，必须忠实回填已确认的方案、范围、验收调整及实际进展、验证证据、授权记录，无需逐次询问；同步方式见[方案承载与开工复核](docs/reference/documentation.md#doc-issue-spec)。这不授权未确认方案覆盖定稿；用户明确暂停或收窄时按其要求执行。除上述正文同步外，新建/关闭 issue/PR、发布或修改评论/审查、标签、提交、推送、合入、发布、图片上传及其他远程写操作、生产或破坏性操作仍须明确授权；此类授权仅覆盖指定动作与范围，不自动延续到后续任务。
5. **边界内自主，关键歧义才询问**：先查代码、测试和项目约定；目标明确、局部可逆且不改变业务规则或公开契约的实现细节自行决定，交付时说明关键取舍。需求歧义、文档与实现冲突、数据安全或授权不清时必须询问，未澄清前不做相关决定；仅暂停受影响部分，可独立完成的工作继续推进。
6. **把建议说清楚**：先用白话说明会错什么、已有证据、是否需要现在处理，再推荐最小方案；可选项允许“不做”。术语须解释，不把未核实的担忧或可自行解决的技术细节交给维护者裁决。不理解不代表同意增加工作，详见[表达要求](docs/reference/code-review.md#review-output)。
7. **避免过度增加自动检查**：先核实已有检查和更简单的修法，说明新增检查能避免的具体错误及以后要维护什么；不只因“更稳健”就加层、建后续任务或扩大范围。保留必要的正确性、安全检查及验证检查有效的测试，详见[按需保护](docs/reference/code-review.md#review-guard-cost)。

<a id="collaboration-handoff"></a>
### 3.6 跨设备交接与图片（#929）

- 跨设备/跨工具切换时，仅有尚需接续的新状态才在对应 issue 或 PR 留一处完整交接，其他入口引用；无新状态不重复发。同设备多 worktree 可继续用 `docs/handoffs/` 本地草稿，不以此搬运未提交/未推送工作区或完整日志、会话。
- 交接含五类信息：**范围/文件所有权、当前摘要与版本、验证结果与证据、下一步/阻塞/待授权动作、待核实假设**。开发接续注明 PR/分支及提交 SHA，评估接续注明当前决策/定稿链接；证据须能由接收端读取，优先 CI run、已有验证评论或脱敏摘要。本机日志路径/指纹只作辅助，禁止只有「已通过」而无版本和证据；交接不替代操作授权。
- 截图上传、隐私分流与设计版本绑定统一按[截图与设计定稿](docs/reference/documentation.md#doc-images)，不把任意预览或历史定稿自动当作当前验收判据。
