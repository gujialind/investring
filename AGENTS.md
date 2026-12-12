# InvestRing 开发指南 (AGENTS.md)

> AI 编程助手的项目入口：项目地图、任务路由、跨域不变量摘要与动作边界。完整业务规则只在专题文档维护；源码与文档的分工及冲突处理见[文档规范](docs/reference/documentation.md#doc-ownership)。

## 1. 项目概览

**InvestRing** 是供个人和家庭使用的净值化投资组合记账系统，支持多投资人、公募基金（场内 ETF、场外 OEF/LOF、港互认）与现金。股票仅为分类维度（`asset_class_code="ASSET_STOCK"`），暂不支持个股持仓；所有资产人民币计价，无汇率换算。

技术栈为 FastAPI + SQLAlchemy（`backend/`）、Next.js App Router 双端（`frontend/`）、typer + httpx CLI（`ir-cli/`）。**编写或迁移文档先读 [AI 文档规范](docs/reference/documentation.md)**，其他工具只引用这套规范；入口与分工见路由表。

## 2. 按任务加载

先定位章节/符号再读必要正文；多类型任务取并集，不整份加载。「路径前缀」是机器字段：`scripts/impact.py` 据此推导最低必读集；`—` 表示按任务触发、不参与推导。

| 任务 | 路径前缀 | 默认加载 | 验证入口 |
| --- | --- | --- | --- |
| 后端业务 | `backend/` | [后端指南](backend/AGENTS.md) §1.1–§1.3、§1.5、§2；[通用保护](backend/agents/common.md)（事务、异常、文案、认证）；[业务规则](docs/reference/business-constraints.md) 对应 rule-* 锚点；目标服务与测试；DB 迁移读 [deploy-rollback](docs/runbooks/deploy-rollback.md) §4.3 | [后端指南](backend/AGENTS.md) §2 影响面表 |
| 前端交互 | `frontend/` | [前端指南](frontend/AGENTS.md) §1.1–§1.3、§2；§3 仅改测试时读；目标页面与 API 契约；涉及业务读对应规则 | [前端指南](frontend/AGENTS.md) §2 质量门禁与影响面 E2E；运行 E2E / 目检才加读 [前端指南](frontend/AGENTS.md) §4/§5 与 [E2E 指南](frontend/e2e/AGENTS.md) |
| 前端视觉 | `frontend/`, `docs/design/` | 前端交互入口 + [visual-spec](docs/design/visual-spec.md) 相关节（按任务取节） | [前端指南](frontend/AGENTS.md) §5 双端目检；共用本地栈前提见 [E2E 指南](frontend/e2e/AGENTS.md) §2 |
| CLI | `ir-cli/` | [CLI 指南](ir-cli/AGENTS.md)（短，整份）；[CLI 手册](ir-cli/CLI_MANUAL.md) 对应命令组（先 `ir schema --index` 定位，不整份加载） | CLI 单测与响应字段契约检查 |
| 发布与运维 | `.github/`, `scripts/`, `docs/runbooks/` | [versioning](docs/reference/versioning.md) §4/§5；目标 workflow/runbook；依赖升级（[后端指南](backend/AGENTS.md) §6、[前端指南](frontend/AGENTS.md) §3 vitest 同版）；CI 策略（[ci_policy.json](scripts/ci_policy.json)、[scripts/tests/](scripts/tests/)）；[server-init](docs/runbooks/server-init.md)、[security-scan-response](docs/runbooks/security-scan-response.md) | 版本/契约验证与 runbook 判据；合入条件见 [code-review](docs/reference/code-review.md) §5.3 |
| 日志与任务记录 | — | 模块指南 + [logging](docs/reference/logging.md) 对应锚点（logging-runtime / logging-audit / logging-tasks） | 对应服务/任务日志测试 |
| 代码审查 | — | [code-review](docs/reference/code-review.md) §1–§3（边界·输入·五问）、§4 风险项、§5 判定、§6.1/§6.2；相关规则 | L2 审查，不重复 L1 |
| 文档变更 | `docs/`, `AGENTS.md`, `CLAUDE.md`, `.github/PULL_REQUEST_TEMPLATE.md` | [documentation](docs/reference/documentation.md) 的[任务入口](docs/reference/documentation.md#doc-reading)：核心必读，专项按需 | `scripts/check_context_docs.py` 与相关测试 |

### 本地验证入口

本地验证统一用 `.venv/bin/python scripts/verify.py`：`plan --base origin/main` 看 CI 策略影响面，`run contract|e2e|visual|env` 分别执行契约、隔离 E2E、截图与装包核对，`--json` 输出机器可读结果；参数与前提见 [E2E 指南](frontend/e2e/AGENTS.md)，目检见[前端指南](frontend/AGENTS.md#5-目检视觉验证)。`contract`/`e2e`/`visual` 以 POSIX 为准，`plan`/`env` 跨平台，Windows 见 E2E 指南 §2。

`plan` 不是验证，单次 `run` 不是全任务验收；不缓存，不替代业务测试、人工看图或 CI。`scripts/check_openapi_stop.py` 仅提供契约 Stop 适配，宿主接线需单独确认。

### 跨域不变量摘要

导航用，定义与例外见正文。

- [双层账本](docs/reference/business-constraints.md#rule-ledger)：组合份额与内部持仓分账，仅申赎改变份额。
- [组合生命周期](docs/reference/business-constraints.md#rule-portfolio)与[投资人份额](docs/reference/business-constraints.md#rule-investor)：状态与可用量不靠列表/快照字段猜测。
- [现金账本](docs/reference/business-constraints.md#rule-cash)：按平台分账；在途计市值、不计可用现金。
- [快照](docs/reference/business-constraints.md#rule-snapshot)：严格交易日连续、严格取价；整体回滚与单笔失败必须区分。
- [数值口径](docs/reference/business-constraints.md#rule-precision)与[交易日](docs/reference/business-constraints.md#rule-trading-day)：统一量化入口与交易日历，不自造判断。

## 3. 开发流程约定

> 单人 + AI 协作。以下约束动作边界；代码是当前实现事实来源，不用推测替代读取。

### 3.1 分支模型（GitHub Flow，单长期分支）

- `main` 是唯一长期分支与生产交付线，受 ruleset 保护：禁删除/强推、require PR、required check `CI OK`。
- 一切改动从最新 `origin/main` 拉短命分支经 PR 合入，不从旧 ref 重建。命名 `feature/<issue号>-<简述>`、`hotfix/<issue号>-<简述>`；免开 issue 的小修可用 `hotfix/<简述>`。AI 可用 `trae/`、`codex/`；多 Agent 用 `agent/<简述>`（`scripts/agent-spin` 建、`agent-clean` 回收）。
- 合入 main 触发 CI → CD；纯文档合入不重建镜像、不重部署、不推进 deploy 标签。
- PR 触发器禁止 paths-ignore（docs-only PR 仍须产出 CI OK）；路径模式只按后缀/目录精确匹配，不扩大到漏掉代码。
- 手动部署（deploy.yml workflow_dispatch）只对已保留 release-id 操作，区分 redeploy / rollback / migrate；migrate 须附服务器 `bootstrap status` 的 DB 指纹授权。

### 3.2 Issue 约定

- 新功能、大改、涉及业务规则或 DB 迁移必须先提 issue；影响面大或需留痕的 bug 同样如此。需留痕的决策、延期缺陷或跨 PR 工作用 issue；局部 bug 可直接修复并在 PR 说明。
- 按 `.github/ISSUE_TEMPLATE/` 模板提交；标题用 `[bug]` / `[feat]` / `[chore]`（含文档和运维）。
- 任务级 SPEC、方案版本与待实施状态按[方案承载与开工复核](docs/reference/documentation.md#doc-issue-spec)维护；方案确认不等于实施授权，小 bug/chore 保持轻量。
- **口径偏离 issue 原文就回填正文**：改口径、收窄/放宽验收或延期时，回填 `评估结论` / `验收断言` 所在节并写明原因；关闭前逐条核对，未达项保持未勾选并给 follow-up。正文是跨 PR 的稳定持有处，不回填会让后来者按旧文案对账、把正确实现判成回归。

### 3.3 PR 约定

- 使用 [.github/PULL_REQUEST_TEMPLATE.md](.github/PULL_REQUEST_TEMPLATE.md)。同目标、可共同验收的小改可合并，不要求一 issue 一 PR。
- 审查标准、分级处置与规模护栏见 [code-review](docs/reference/code-review.md)；CI 强制的 lint、类型、构建、测试与契约漂移属 L1，审查不重复。
- L2 由维护者发起、结论以 PR 评论留痕，正文不写结论，见[合入条件](docs/reference/code-review.md#review-merge)。
- 改 PR base 不触发 CI：retarget 后须 close/reopen 或推新 commit，不等空 checks。

### 3.4 commit 信息

Conventional Commits：`fix:`/`feat:`/`docs:`/`refactor:`/`chore:`，简述目的并带 issue 号。

<a id="ai-agent-rules"></a>
### 3.5 AI AGENT铁律

1. **改完必须验证，以证据交付**：按任务入口与模块指南圈定影响面，本地检查与测试必须通过，宁宽勿窄；前端须实际操作并完成双端目检。CI 不替代本地验证。交付说明改动、验证结果与未覆盖项；验证不了不提交，不把未运行写成通过。
2. **开发负责闭环，排查/审查不越权修复**：已授权范围内的实现、自检与修复直接推进，本次改动引入的问题必须修复并回归；专项排查/审查及任务外发现先核实并报告证据、影响与建议，不顺手改代码。可选建议不自动派生任务；阻塞验收的任务外问题先确认扩围。审查分级处置及机械修例外遵循[审查规范](docs/reference/code-review.md#review-disposition)，不得以 follow-up 绕过阻塞项。
3. **只做最小必要变更，保护已有工作**：不夹带无关重构，不引入未明确要求的依赖或表结构变更；获准的 DB 变更须同步提供 Alembic 迁移。修改前检查工作区，不覆盖用户或其他 agent 的改动，不擅自清理其他 worktree 的进程或数据。
4. **文档按需同步，其他操作另行授权**：按 [AI 文档规范](docs/reference/documentation.md#doc-sync)在同一次提交同步受影响文档、引用与生成契约，无需同步时说明理由；决策留痕按 Issue 约定。**正文同步持续授权**：已关联 issue/PR 的正文须忠实回填确认过的方案、范围、验收调整、进展、证据与授权记录；方式见[方案承载与开工复核](docs/reference/documentation.md#doc-issue-spec)。不用未确认方案覆盖定稿；用户暂停或收窄时从其要求。其余远程/生产写操作（issue/PR、评论审查、标签、提交、推送、合入、发布等）仍须明确授权，且仅覆盖指定范围。
5. **边界内自主，关键歧义才询问**：先查代码、测试与约定；目标明确、局部可逆且不改业务规则或公开契约的细节自行决定并说明取舍。需求歧义、文档与实现冲突、数据安全或授权不清时必须询问，未澄清前不做决定；仅暂停受影响部分。
6. **把建议说清楚**：先用白话说明会错什么、已有证据、是否需现在处理，再推荐最小方案；可选项允许「不做」。术语须解释，不把未核实的担忧或可自行解决的细节交给维护者裁决；详见[表达要求](docs/reference/code-review.md#review-output)。
7. **避免过度增加自动检查**：先核实已有检查与更简单修法，说明新增检查能避免的具体错误及维护成本；不只因「更稳健」就加层、建后续任务或扩围。保留必要的正确性、安全检查及验证有效的测试，详见[按需保护](docs/reference/code-review.md#review-guard-cost)。

<a id="collaboration-handoff"></a>
### 3.6 跨设备交接与图片

跨设备/跨工具交接见[方案承载与开工复核](docs/reference/documentation.md#doc-issue-spec)；截图与设计版本绑定见[截图与设计定稿](docs/reference/documentation.md#doc-images)。交接不替代授权。
