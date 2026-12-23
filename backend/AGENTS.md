# backend/AGENTS.md — 后端模块指南

> 先按[根指南](../AGENTS.md#2-按任务加载)定位任务；改 services/routers 前读[业务规则](../docs/reference/business-constraints.md)的对应领域与错误码。日志改动读[日志规范](../docs/reference/logging.md)，文档改动读[AI 文档规范](../docs/reference/documentation.md)。本文件持有后端分层、事务、迁移兼容与操作边界。

> **小节索引**：§1 架构（§1.1 分层 · §1.2 路由 API · §1.3 核心服务 · §1.4 数据模型 · §1.5 配置运行）
> §2 跑测试（影响面表）· §3 种子数据 · §4 本地启动
> §5 迁移 · §6 依赖 · §7 E2E 脚本 · §8 OpenAPI 契约

## 1. 架构

### 1.1 分层目录与职责

| 目录                                                  | 职责                                                                                          |
| --------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `app/routers/`                                      | HTTP 薄适配层：解析参数、鉴权（`Depends`）、调 service、`db.commit()`、序列化；业务错误交全局 handler，不写 try/except 业务分支 |
| `app/services/`                                     | 全部业务规则/不变量/计算/状态机/ORM 读写；**只抛领域异常、不 import fastapi、不 commit（可 flush）**                      |
| `app/models/`                                       | SQLAlchemy 表模型                                                                              |
| `app/schemas/`                                      | Pydantic 请求/响应模型                                                                            |
| `app/constants/`                                    | 纯数据常量的单一事实来源：`asset_dimensions.py`（五维字典种子）、`audit_actions.py`（审计 action / resource\_type 枚举，列宽由 `tests/unit/test_audit_service.py` 守门）、`db_charset.py`（**全库** charset/collate，`Base.metadata` 钩子与迁移 0015 共用，由 `tests/unit/test_db_charset.py` 守门）、`log_charset.py`（#427 的历史快照：迁移 0014 的纳管清单 `CHARSET_TABLES`，只读勿增删）、`return_periods.py`（#1078 区间收益的区间键 / 窗口锚点单点 `window_start` / 空值原因码，产品列表·产品详情·净值型组合绩效同源，台账型不计算固定窗口，锚点口径见模块 docstring）；埋点处禁止写字面量 |
| `app/utils/`                                        | 安全（密码/Token/登录锁）、数值量化（`quantize.py`）、MySQL 1213 有界重试（`db_retry.py`，#618）等工具                    |
| `app/config.py` / `database.py` / `dependencies.py` | 配置、DB 会话、鉴权依赖（**声明式 `Base` 不在 `database.py` 里**——见 `app/models/base.py`，字符集钩子与之同址，完整口径见[数据模型切片](agents/data_model.md)）                                                                               |
| `app/logging_config.py` / `context.py` / `request_context.py` | 集中日志配置（stdout 单行 JSON）、请求级上下文（request_id / actor / client_ip）、请求上下文中间件（#404，约定与踩坑见 §1.5）    |

**跨任务通用保护**（分层约定、事务边界、领域异常、用户可见文案、认证与代理凭证）已切片到 [通用保护](agents/common.md)（#1071）：即使只做只读分析也必须知道，改 `app/services/` 与 `app/routers/` 前必读；条件、理由、例外与守门测试以该切片为准，本节只保留分层目录表与入口。

### 1.2 路由与 API 前缀

端点以 `app/main.py` 注册为准；CLI 机读契约见 `ir schema`。

> 前缀约定：所有资源挂 `/api/<资源名>`（如 `/api/snapshots/...`）；`cash_transfers` 作为 `portfolios` 子资源挂 `/api/portfolios/{code}/cash-transfer`；日志/任务/通知/数据源在 `/api/system/*` 二级命名空间。

**响应模型守门**：返回 JSON 的端点必须声明 `response_model`——ORM 行不加收窄会全列直吐（#487）。未声明者逐条登记在 `tests/integration/test_response_model_guard.py` 的白名单（附理由、只减不增），并与 `backend/openapi.json` 两层互证（扫描操作全集；「`200` 带 `application/json` 媒体类型但 schema 为空壳」集合）；「可空列 ↔ 响应字段不接受 None」的静态核对与例外台账由 `tests/unit/test_response_model_nullability.py` 守门（`service_guard` 条目按字段登记守门模块，测试实调守门 + 更新路径调用点 AST 复核；未修缺口以 `known_gap` 登记并挂 follow-up issue 号）。**显式 null 收口（#579 起全仓口径统一）**：全部更新路径已接入 `null_guard.reject_explicit_nulls`——投资人 / 产品 / 资产分类 / 申赎 / 调仓 / 份额事件六个服务（#573/#579）与 `platforms` / `data_sources` / `portfolios` 三个路由（#579），显式传 null 一律 422 `INVALID_PARAM`，不要为新字段放行 null；清除型字段在调用点用 `allow` 显式声明，口径 = 列可空且响应 Optional（如 `platforms.platform_type`、`portfolio.description`、`trade.notes`），或属既定清空语义 / 专用校验器字段（`portfolio.display_config` 的 null / `{}` 是清空，见[错误码总表](../docs/reference/business-constraints.md#错误码总表)的 `INVALID_DISPLAY_CONFIG`；`trade.cash_confirm_date` 走 #493 专用拒绝）。收口位置保持在专用状态码之后（调仓的状态守卫、份额事件的 confirmed 阻断优先），不再存在「null = 未提供」端点。新增更新端点/字段必须显式接入本收口，不要据本节推测已全覆盖——见[易错陷阱](../docs/reference/business-constraints.md#易错陷阱)。

### 1.3 核心服务

业务核心集中在以下服务模块（函数级细节读源码）：

<a id="backend-auto-confirm"></a>

* **`snapshot_service.py`**：完整实现说明已切片到 [服务切片 snapshot_service](agents/snapshot_service.md)（级联回退日期键、auto_confirm 前后置与到期守卫、pending 预校验闸门、取价共用函数、可观测性与 savepoint 形态约束）；并发 1213 的重试机制与接入边界直接见 [`db_retry.py`](app/utils/db_retry.py) 模块 docstring；业务正文见[快照](../docs/reference/business-constraints.md#rule-snapshot)与[现金账本](../docs/reference/business-constraints.md#rule-cash)；事件现金与在途见[事件现金与在途](../docs/reference/business-constraints.md#rule-cash-transit)。入口为 `generate_daily_snapshots`、`_delete_existing_snapshots`、`recalculate_snapshots`、`auto_confirm_before_snapshot`、`auto_confirm_after_snapshot`。

* **[position_service.py](app/services/position_service.py)**：业务正文见[现金账本](../docs/reference/business-constraints.md#rule-cash)与[可用量](../docs/reference/business-constraints.md#可用量口径)；现金更新见[现金更新](../docs/reference/business-constraints.md#rule-cash-override)、读侧流水见[现金流水](../docs/reference/business-constraints.md#rule-cash-flow)。`calculate_available_cash(as_of_date=...)` 为空时不设上限，基线只取 CASH、排除在途；`exclude_override_on=...`（#976 参照值）把基线改为严格早于该日的最新快照，等价于「假设该 (平台, 日期) 的更新不存在」，需同时给 `as_of_date`。`calculate_available_cash_batch` 是 #948 的多键只读入口，SQL 数量不随键数增长，但必须与标量函数逐键同值，且不得反向逐键调用标量函数；`exclude_override_on_key_date=True` 与标量 `exclude_override_on` 同口径（重估行「更新前」值）。`update_cash_position` / `delete_manual_cash_override` 写前都经 `_assert_cash_override_writable`（`value_date <= 最新快照日` 拒绝 `SNAPSHOT_DEPENDENCY`），`computed_value` 已退役（迁移 0030）、提交参照值只写审计 `new_value.reference_cash`；`compute_cash_balance` 的全量 confirmed 口径不再承担审计字段（`computed_value` 退役后无生产调用方，get_cash_value 同），不可拿来作可用现金降级基线。无快照不能恢复“全量基线 + 1970 哨兵增量”的双计账（#515），守门见 [test_position_service.py](tests/unit/test_position_service.py) 的 `TestNoSnapshotCashCountedOnce`。

* **`trade_service.py`**：完整实现说明已切片到 [服务切片 trade_service](agents/trade_service.md)（同步单点与日期传播、确认计划组合、配对腿映射与双向推广、现金转移跨天判据与撤销行锁）；完整操作矩阵见[调仓矩阵](../docs/rules/rule-trade-leg.md)与[生命周期](../docs/rules/rule-lifecycle.md)（入口锚点仍在[调仓](../docs/reference/business-constraints.md#rule-trade)、[现金腿与生命周期](../docs/reference/business-constraints.md#rule-trade-leg)、[列表读侧](../docs/reference/business-constraints.md#rule-trade-read)与[生命周期](../docs/reference/business-constraints.md#rule-lifecycle)），不以两腿同状态假设替代规则。入口为 `sync_transfer_group`、`compute_confirm_plan`、`build_paired_cash_leg_map`、`build_paired_leg_map`；现金转移入口 `list_cash_transfers`、`confirm_cash_transfer`、`cancel_cash_transfer` 在 `cash_transfer_service.py`。

* **`subscription_service.py`**：完整实现说明已切片到 [服务切片 subscription_service](agents/subscription_service.md)（unconfirm 重算期望 confirm_date、申购现金守卫不恢复的边界与负现金暴露）；定价见[申赎](../docs/rules/rule-subscription.md)（入口锚点仍在[申赎](../docs/reference/business-constraints.md#rule-subscription)），激活见[组合管理](../docs/rules/rule-portfolio.md)。入口为 `calculate_subscription_confirm_preview`、`create_subscription`、`update_subscription`、`confirm_single_subscription`、`unconfirm_single_subscription`、`cancel_subscription`、`delete_subscription`。

其余模块中需记住的设计点：`snapshot_recalc_job.py`（#89 异步重算：复用 sync\_job 表 + 线程池，同类型单 active 锁，终态经 `GET /api/sync-jobs/{id}` 轮询）；`data_source_switch_job.py`（#882 批量切换：同先例 + 整批预校验 fail-fast 零写入 + 源级快检早拒 + 逐产品 checkpoint 台账 `params["results"]`，`/details` 对本类型返回台账而非 NavSyncDetail；业务口径见[产品规则](../docs/reference/business-constraints.md#rule-product)）；`product_service.py::calculate_confirm_days` 为确认天数单一实现；`product_service.py::delete_product`（#906 统一删除规则：任何产品未被引用才可删，系统虚拟产品无特殊保护/豁免；判据=元数据派生复合 FK 引用表 + 无 FK 的 `manual_market_value` 显式补查，`nav_sync_detail` 同步日志显式豁免，名单守门 `tests/unit/test_product_delete_dependents.py`；有引用 `PRODUCT_HAS_DEPENDENT_DATA` 409，savepoint 内 delete+flush 捕获 IntegrityError 兜底竞态，消灭 MySQL 未捕获 500；router 仅保留 404 回显形状；#1077 删除成功（审计写入之后）在同一外层事务调用 `bump_summary_version` 推进产品收益摘要缓存版本，版本 UPDATE 随调用方一起 commit/回滚，service 不自行 commit）；`snapshot_service.py` 悬空产品码视同缺价（#906：生成侧 else 与预校验 `_check_price_data_completeness` 同报 `MISSING_NAV`，分流与缺价逐字同构）；`compute_catchup_pending_dates`（#906 读侧停更信号：最新快照日之后至 `business_yesterday()` 的 SSE 交易日 trailing 缺口，与 `compute_missing_snapshot_dates` 内部空洞互补；status 端点对台账型与非 active 恒空——closed 刻意停更非故障）；`cumulative_profit_service.py`（#598 三粒度累计收益，只读，公式见[累计收益](../docs/rules/rule-cumulative-profit.md)（入口锚点仍在[累计收益](../docs/reference/business-constraints.md#rule-cumulative-profit)），与持仓列表旧 `profit_loss` 并存不替换；经 #595 聚合端点 `holdings/by-product|by-platform` 接入，端点 `snapshot_date` 可选（#672）：默认最新日路径无当日市值快照时降级 None，显式传日期时 `NOT_FOUND` 上抛不降级——改本服务会影响这两个端点）；`holding_aggregation_service.py`（#595 组合详情页双视图聚合，读侧，口径单一事实来源在其模块 docstring）；`ledger_service.py` / `ledger_profit_service.py`（#905 PR2 台账型组合：`ledger_entry`/`ledger_flow` CRUD + 审计，收益与 MWR 截至最后估值日，绩效为 mwr(XIRR)+累计原子链式 twr_chained；流水须配同平台同日市值、批量更新单事务，缺配对时链降级，nav/逐日序列类恒 None（#1086）；与净值型现金/在途/快照口径完全隔离 D1；`compute_ledger_totals_batch` 批量台账收益（#905 PR3，固定 3 查询非逐组合 N+1），`list_portfolios` 按 kind 分流消费它（R8 仪表盘跨口径合并），nav 列表 total_value/total_profit 走 `_nav_list_aggregates` + `_nav_totals`，详情走 `_nav_totals_from_latest` → `_nav_totals`，公式同源、逐字不变；业务口径见[台账型组合](../docs/reference/business-constraints.md#rule-ledger-portfolio)）。其他服务职责读各文件 docstring。

* **`dashboard_service.py`**（#944）：`GET /api/dashboard/summary` 只读汇总 active 组合（draft/closed 除外）；nav 复用 `_nav_list_aggregates`（latest/first）与 `_nav_totals`，ledger 复用 `compute_ledger_totals_batch`，外部流与期末值均走固定批量 IN 查询，逐行 MWR 与既有绩效同源。聚合 XIRR 仅在每个有外部流的组合都有可用正期末值时，将全部 active 组合的外部现金流与各自期末市值并集后单次 `_xirr`，不平均、不用 CAGR；任一组合缺正期末值则整体 `insufficient_flows` 且不求解，无外部流的空组合不阻塞；无解与短历史分别返回显式 reason，service 不 commit。

* **精度入口 [quantize.py](app/utils/quantize.py)**：完整实现说明已切片到 [服务切片 quantize](agents/quantize.md)（守门测试清单与四位边界、HALF_UP/HALF_EVEN 区分、AST 守卫与豁免台账、已知逃逸面）；规则与产生点统一见[rule-precision](../docs/rules/rule-precision.md)（入口锚点仍在[数值口径](../docs/reference/business-constraints.md#rule-precision)）。入口为 `quantize_amount`、`quantize_shares`、`quantize_nav`。

* **份额变动事件：计算单点、预览复用**（#424/#425）：完整实现说明已切片到 [服务切片 share_change_event_service](agents/share_change_event_service.md)（计算单点与写回分离、forced_adjustment 语义、分红方式候选、前置校验/权益份额/再投资净值同点、应收在途派生与快照保护、preview 口径、div_cash 三道出口）；规则入口见[事件](../docs/reference/business-constraints.md#rule-event)（完整正文：[事件规则切片](../docs/rules/rule-event.md)；细分：[分红计算与免成本份额](../docs/rules/rule-event-dividend.md)（[锚点](../docs/reference/business-constraints.md#rule-event-dividend)）、[分红自动检测](../docs/rules/rule-event-detect.md)（[锚点](../docs/reference/business-constraints.md#rule-event-detect)）、[分红方式配置层](../docs/rules/rule-event-method.md)（[锚点](../docs/reference/business-constraints.md#rule-event-method)）、[事件日期与同日形态](../docs/rules/rule-event-dates.md)（[锚点](../docs/reference/business-constraints.md#rule-event-dates)））与[现金账本](../docs/rules/rule-cash.md)。入口为 `compute_event_fields`、`apply_event_fields`、`resolve_entitlement_shares`、`resolve_reinvest_nav`、`_prepare_confirmation_event`。

* **审计与系统错误**只经 `audit_service.record_audit` / `record_system_error`，不 commit；Core INSERT + 连接级 savepoint 的理由、失败隔离与载荷规则统一见[审计规范](../docs/reference/logging.md#logging-audit)。不要套用 auto_confirm 的 ORM savepoint。
  - **`system_error_log` 的覆盖面含 router 兜底**（#553）：`HTTPException` 由中间件链内侧就地渲染、冒不到全局 `Exception` handler，故 `app/routers/**` 里「`except Exception` → 抛 5xx」的分支**必须自己留痕**——统一走 `app/error_reporting.py::report_unexpected(e, operation=...)`（ERROR 带原异常堆栈 + 落 `system_error_log`，`error_type` 取原始异常类名；`raise` / `db.rollback()` 仍归调用点，错误码与响应契约不变）。**只给 catch-all 用**：`BusinessError` / `ValueError` 走全局 handler 的 WARNING 口径。守门：`tests/unit/test_catchall_logging_guard.py`（AST 扫 `app/routers/**`，缺出口即判红并点名 `文件:行`）+ `tests/integration/test_router_catchall_observability.py`（行为）。
* **任务记录**只经 `task_runner.run_task`；这是分阶段提交的事务例外，session 归调用方、不 close。手动触发经 `task_runner.submit_task` 提交即返（`pending` 行 + 线程池执行体接管后改 `running`，#714），进程重启遗留的未终态行由 `main.py` lifespan 的 `recover_orphan_task_executions()` 标 `interrupted`。编排、跳过、NULL 语义与异常收口见[任务执行规范](../docs/reference/logging.md#logging-tasks)。

<a id="backend-models"></a>
### 1.4 数据模型与关键约束

完整实现说明已切片到 [数据模型切片](agents/data_model.md)；写迁移/改模型前先读该切片与 §5「迁移（alembic）」。

### 1.5 配置与运行

* 配置项以 `app/config.py` + `.env` 覆盖为准。

* **运行日志**由 `app/logging_config.py::setup_logging` 配置；JSON、级别、初始化先后、请求上下文与程序化 `log_config=None` 约束统一见[运行日志规范](../docs/reference/logging.md#logging-runtime)。修改入口时须保留 uvicorn 父进程明文这一已知例外。

* 服务版本：`FastAPI(version=…)` 取仓库根 `VERSION` 文件（`app.main._resolve_version`，`APP_VERSION` 环境变量优先）；版本变更必须同 commit 重导出 `openapi.json`（`check_openapi.py` 全量比对含 `info.version`），发布流程见 `docs/reference/versioning.md`。

* 调度：`scheduler_enabled`；两条独立每日 job——`daily_nav_sync`（净值同步+分红检测）与 `daily_snapshot_generate`（快照生成，#156），各持 MySQL `GET_LOCK` 互斥锁，cron 分别取 `scheduler_cron_daily` / `scheduler_cron_snapshot`；自动快照仅处理 `auto_snapshot_enabled=True` 的活跃组合（组合级开关默认 False，opt-in，只约束自动任务，手动生成/重算端点不受影响）。`init_tasks.py` 确保任务记录存在并同步文案；`cron_expr` 的**生效源是 settings**（调度器只读 `scheduler_cron_*`），DB 行纯展示、全仓无调度消费方——`nav_sync` / `snapshot_generate` 两条的展示值随启动同步为 settings 生效值（#746 cron 双源收敛，选项 2），其余任务 cron 仅登记、不重置。**业务时钟（#746）**：`settings.timezone`（默认 Asia/Shanghai）是调度触发时区与业务日期计算的单一来源，业务日一律经 `app/utils/business_time.py`（`business_today()` / `business_yesterday()` / `business_now()` / `business_day_start()`）取值，**不得用进程本地 `date.today()`/`datetime.now()` 算业务日**（生产容器为 UTC 时，07:00 CST 的「昨天」落 T-2、交易日闸门方向反转）；测试冻结经唯一取数点 `_utcnow`（不引 freezegun）。「当日成功记录」窗口须与 `started_at`（进程 naive 写入）同钟比较，故 `business_day_start()` 返回业务午夜换算进程墙钟的 naive 形态（陷阱在 `scheduler_service._snapshot_succeeded_today`）。**自动运行同样落 `TaskExecutionLog`**（#406，`trigger_type="scheduled"`，与手动共用 `task_runner.run_task`，见[任务执行规范](../docs/reference/logging.md#logging-tasks)）；两处闸门收敛在 `_should_run_today`（GET\_LOCK 互斥 → 交易日判断；快照按业务今天，`nav_sync` 按业务昨天，#747），**锁被占、判定日非交易日、当日快照已成功（仅 `snapshot_generate`）三类跳过不落执行记录**。**定时失败有界自动重试 + 快照联动（#715/#747）**：`nav_sync` 定时首跑终态非 `success` 时注册一次性 date job 在 +2h 重试、最多 3 次（`trigger_type="retry"`，仍走 `_should_run_today` 闸门，job 存共享 jobstore 且 `misfire_grace_time=None` 故重启后仍触发）；**联动条件是终态 `success`/`partial_success` 且 `new_nav_count > 0`**（真正的 `price_record` 新增日期数，含回看段幂等重写不计），首跑与重试同判据、首跑 partial_success 也联动（与 #715「仅重试成功」的旧口径差异），补跑一次当日 `snapshot_generate`（`trigger_type="cascade"`，已成功则跳过），手动触发不重试也不联动；07:30 定时快照在当日已有 success 记录时跳过、不建第二条记录，`_generate_snapshots_for_date` 无日可补时对最新快照日补一次到期确认（结果并入既有 `auto_confirm_failed` / `warnings` 通道，不计生成数）——详见[任务执行规范](../docs/reference/logging.md#logging-tasks)。

* 数据源：Tushare / AkShare，`data_sources` 路由读写 `.env`；认证与代理凭证（登录失败锁定、持久化会话撤销与滚动续期、独立代理 API Key、改密只撤销密码会话）的条件、理由与例外已切片到 [通用保护](agents/common.md)；权威规则入口仍留本指南：生命周期与权限边界见[认证规则](../docs/reference/business-constraints.md#rule-auth)，参数见 `config.py`。

***

## 2. 跑测试

```bash
cd backend && pytest tests -q
```

- **本地默认跑影响面子集**：全量耗时长，全量回归由 CI 兜底——PR 侧 CI 按路径裁剪 job，但**触碰的栈仍跑全量**（改后端即 SQLite + MySQL 两套全量，映射见 `.github/workflows/ci.yml` 的 `changes` job）；跨栈组合与纯时间流逝型失效由 push 侧保守全量与下一个触碰该栈的 PR 兜底。按改动文件圈定，如 `pytest tests/test_snapshot_service.py -q -x` 或 `pytest tests -q -k snapshot`；影响面拿不准就宁宽勿窄。上面整条命令留给怀疑大改动或合入前自检。
- **影响面圈定程序**（改动后按改动区域对照下表圈定子集，多区域取并集；表外区域按 `-k <领域词>` 就近圈定）：

  | 改动区域 | 最小子集 |
  | --- | --- |
  | `snapshot_service.py`（生成/重算/级联回退） | `pytest tests/unit/test_snapshot_service.py tests/integration -q -k snapshot` |
  | `position_service.py`（可用现金/份额） | `pytest tests/unit/test_position_service.py tests/integration -q -k "position or in_transit or cash"` |
  | `cumulative_profit_service.py`（累计收益读侧，#598；消费方含 #595 聚合端点） | `pytest tests/integration/test_cumulative_profits.py tests/integration/test_holding_aggregation.py tests/unit/test_position_service.py -q` |
  | `holding_aggregation_service.py`（#595 按产品/按平台聚合读侧；#1169 按产品行情摘要走聚合+缓存入口） | `pytest tests/integration/test_holding_aggregation.py tests/integration/test_holdings_summary_cache.py -q` |
  | `product_service.py` / 产品显示码与港互认销售码（`utils/product_code.py`、`Product.hk_sale_code`、迁移 0021，#705） | `pytest tests/unit/test_product_code.py tests/integration/test_product_display_code.py tests/unit/test_migration_0021.py -q`（`-k product` 抓不到迁移那条，须显式列出） |
  | 产品列表收益排序与持仓按产品摘要聚合/读取快照/结果缓存（`market_data_service.py`、`routers/products.py`、`routers/positions.py`、`holding_aggregation_service.py`、`database.py`、`product_summary_cache.py`、`read_model_version_service.py`、`app_cache_version` 模型/迁移 0033、`price_record` 覆盖索引/迁移 0032，#1077/#1169） | `pytest tests/unit/test_product_market_summary.py tests/unit/test_product_market_summary_aggregated.py tests/unit/test_product_summary_cache.py tests/unit/test_migration_0032.py tests/unit/test_migration_0033.py tests/integration/test_products_list_filters.py tests/integration/test_products_read_snapshot_wiring.py tests/integration/test_products_summary_cache.py tests/integration/test_holdings_summary_cache.py -q` |
  | `trade_service.py` / 调仓交易路由 | `pytest tests/integration/test_trades*.py tests/integration/test_trade_cash_check.py -q` |
  | `subscription_service.py`（申赎） | `pytest tests/integration/test_subscriptions*.py -q` |
  | `cash_transfer_service.py`（跨天现金转移，两腿 Trade） | `pytest tests/integration/test_trades*.py tests/integration/test_cash_transfers*.py tests/integration/test_trade_cash_check.py -q` |
  | `cash_flow_service.py`（现金流水聚合读侧，#725/#948；余额批量消费 `calculate_available_cash_batch`，构成按 `include_breakdown` 开关） | `pytest tests/unit/test_cash_flow_service.py tests/integration -q -k "cash_flow or cash_transfers or in_transit"` |
  | 份额变动事件 | `pytest tests/integration -q -k "share_event or event_window or forced_adjustment"` |
  | 分红方式配置（`dividend_config_service.py` / `routers/dividend_configs.py` / 迁移 0027，#887） | `pytest tests/unit/test_dividend_config_service.py tests/unit/test_migration_0027.py tests/unit/test_migration_0019.py tests/integration/test_dividend_configs.py -q`（0019 含新 product 外键子表登记；账务路径零改动，A3 不变量见 `test_share_events_dividend_method.py::test_default_config_does_not_fill_method_on_confirm`） |
  | 金额/份额量化 | `pytest tests/unit/test_quantize.py tests/integration/test_amount_precision.py tests/integration/test_shares_precision.py tests/unit/test_snapshot_service.py tests/integration/test_trades_validation_preview.py tests/integration/test_snapshot_position_precision.py tests/integration/test_snapshot_holding_precision.py -q` |
  | 分层红线（service 事务/异常约定） | `pytest tests/unit/test_service_no_commit.py -q` |
  | 交易日 / 严格取价（`trading_utils.py` 的 get_*/try_get_* 与快照取价 `_prev_trading_day`） | `pytest tests/unit/test_trading_utils.py tests/integration/test_trading_day.py tests/integration/test_snapshot_nav_strict.py tests/integration/test_snapshot_calendar_exhaustion.py -q` |
  | 交易日历双市场（HKEX 同步 / 迁移 0023 / 港互认取价与调仓日历，#777） | `pytest tests/unit/test_calendar_sync_hkex.py tests/unit/test_migration_0023.py tests/integration/test_snapshot_hk_calendar.py tests/integration/test_trades_hk_calendar.py -q` |
  | 原子性 / 双层账本测试及共享状态 helper | `pytest tests/integration/test_snapshots.py tests/integration/test_snapshot_observability.py tests/integration/test_trades_in_transit_lifecycle.py tests/integration/test_subscriptions_create.py -q` |
  | 死锁有界重试（`utils/db_retry.py`；generate、申赎/份额事件/现金转移的 create 与申赎/份额事件的两个 PUT 更新端点，#618/#997/#1166） | `pytest tests/unit/test_db_retry.py tests/integration/test_snapshots_deadlock_retry.py tests/integration/test_update_endpoints_deadlock_retry.py tests/integration/test_dedupe_key_lifecycle.py tests/integration/test_router_catchall_observability.py tests/unit/test_catchall_logging_guard.py -q` |
  | 任务执行记录（`task_runner.run_task` / `scheduler_service` / `routers/tasks.py`；含 #887 PR2 检测器 explicit 配置接线/A5/A5b/degraded 留痕 `_detect_dividends`） | `pytest tests/unit/test_task_log_orchestration.py tests/unit/test_scheduler_service.py tests/unit/test_run_nav_sync.py tests/unit/test_detect_dividends.py tests/unit/test_get_fund_div_otc.py tests/integration/test_task_execution_log.py tests/integration/test_tasks.py tests/integration/test_log_cleanup.py -q` |
  | 数据源批量切换（`data_source_switch_job.py` / `routers/products.py` batch 端点 / `data_source_probe.quick_check_data_source` / `routers/sync_jobs.py` details 分支，#882） | `pytest tests/unit/test_data_source_switch_job.py tests/integration/test_products_batch_data_source.py tests/integration/test_sync_jobs_api.py tests/unit/test_data_source_probe.py tests/unit/test_service_no_commit.py -q` |
  | 审计/系统错误日志（`audit_service.py`、任一埋点、日志表迁移） | `pytest tests/unit/test_audit_service.py tests/integration/test_audit_log.py tests/unit/test_migration_0013.py tests/unit/test_migration_0014.py -q` |
  | 字符集 / 建表（`db_charset.py`、`models/base.py`、迁移 0015、`ci.yml` 建库语句） | `pytest tests/unit/test_db_charset.py tests/unit/test_migration_0015.py tests/unit/test_migration_0014.py -q` |
  | 外键约束 / 外键名（`models/nav_sync_detail.py` 的 `name=`、迁移 0016） | `pytest tests/unit/test_migration_0016.py tests/unit/test_migration_0015.py -q` |
  | 测试库隔离（`tests/db_isolation.py`、`tests/conftest.py` 的库选定与归属判据） | `pytest tests/unit/test_db_isolation.py -q`（结构性守卫，改 conftest 导入顺序必跑；全量会话验证由 CI 兜底） |

  表中的通配项（`test_trades*.py` / `test_subscriptions*.py` / `test_cash_transfers*.py`）只匹配该前缀开头的文件：新增这些领域的集成测试必须以**复数前缀**命名（`test_trades_*` / `test_subscriptions_*` / `test_cash_transfers_*`），否则静默落在影响面外；不便改名的单数文件（如 `test_trade_cash_check.py`）在表中显式列出，后续同类文件照此登记。

  跨核心服务的改动（snapshot/position/trade/subscription 任一）额外连带 `-k snapshot` 兜底——快照链是所有写路径的下游。
- **测试库一律由 pytest 选定**（#539 第二单元，判据在 `tests/db_isolation.py`、由 `tests/conftest.py` 在 **`import app.main` 之前**调用）：env `TEST_DB_URL` > `backend/.env.test`（gitignored，按需配置本地/远程 MySQL）> **缺省 = 本次会话自建的临时目录 SQLite**。外部环境 `DATABASE_URL` 一律忽略（只 WARN），不再像早期那样 `setdefault` 继承；`SCHEDULER_ENABLED` 测试期恒关（调度 job 在 lifespan 内会真写库）。次序仍是硬要求：`app.database` 导入时绑定设置与引擎；`app.main` 导入不再连接或建表，pytest 继续自行显式建库。CI 的 SQLite job 两条显式通道都不存在（走缺省临时目录），MySQL job 显式设 `TEST_DB_URL`，且连接账号是**与库同名的最小权限账号**（#539/#548）：pytest 的归属闸门不检查权限，E2E 更无此闸门，故不能替代数据库权限隔离。账号、root 例外、共用权限清单及反例统一见 [test_ci_mysql_account.py](../scripts/tests/test_ci_mysql_account.py) 的 `TARGETS` / `REQUIRED_PRIVILEGES` / `root_connections`。
- **破坏性初始化只允许打在 pytest 创建并持有的实例上**，判据**不看库名**（名字含不含 test 都不构成许可）：目标为空、或本次会话自建、或带 pytest 写入的归属标记表 `__ir_pytest_ownership__` 且除标记表与模型表外无来源不明之表——三者皆不满足即整体拒绝，探测连不上同样拒绝（失败不等于空库）。会话开始仍 `drop_all + create_all` 保证干净起跑；会话结束**只回收本次自建的临时目录**，显式声明的库保留数据（那种情况下跑完仍可直接登录本地前端浏览种子数据）。守门反例集：`tests/unit/test_db_isolation.py`。
- fixture 层级：session（`test_engine`、`_seed_base_data`）→ autouse（认证全局状态隔离）→ function（`test_db`/`client`/`admin_headers`/`sample_portfolio` 等），业务数据一律用 function 级 fixture/factories 造，不动 session 种子。
- **共享测试 helper（#478/#479/#481 评审，issue #494）**：仅单目录内复用 → `tests/<layer>/<domain>_helpers.py`；跨层/全局 → `tests/` 根（与 `factories.py`、`seed_base.py` 同层）。命名固定 `<domain>_helpers.py`、**无 `test_` 前缀**（pytest 不收集，也不会被 `test_dialect_marker_guard.py` 的 AST 扫描误判为用例）。形态是**模块级工厂函数 + 显式 import**，不是 fixture（业务数据仍按「fixture 层级」条走 function 级 fixture/factories）；**跨 ≥2 个测试文件共用才提取**，调用点全在单文件则留原位。头部注释分「溯源 / 现状」两句写，不把 helper 绑死单一 issue；改 helper 时跑消费它的同一 `-k` 子集。
- pytest 配置在 `pyproject.toml`（`--strict-markers`），新增 marker 须登记。
- **分层 marker（#469）**：`unit` / `integration` / `e2e` 由 `tests/conftest.py::pytest_collection_modifyitems` 按目录自动打标（新增文件天然带标），可用 `pytest tests -m integration -q` 选子集；`dialect` 表达「依赖 MySQL 方言行为（SQLite 下自动 skip）」，由用例显式 `@pytest.mark.dialect` 声明（迁移 0014/0015/0016 的 MySQL 类、审计日志的列宽/4 字节用例），**守门**：`tests/unit/test_dialect_marker_guard.py` 断言「凡调用 `_mysql_only()` 或判断 `dialect.name` 含 mysql 的用例必带该标记」（漏标时 `-m` 收窄会静默丢覆盖，#382 教训）；`slow` 已登记备用、暂未使用。**CI 仍全量双跑**（`backend-test` SQLite + `backend-test-mysql` 同一批用例）：#469 原设想的「MySQL job 只跑 `-m "integration or dialect"`」经评估否决——省约 1.5 分钟，代价是 dialect 漏标即静默失去 MySQL 覆盖，收益不抵风险；marker 能力先落地，narrowing 待有实测依据再议（漏标已由上述守门测试兜住）。
- **覆盖率（#254 设防期，#171 观察期已结束）**：本地跑测试默认**不收集**覆盖率（不传 `--cov` 即零开销）；查看口径用 `pytest tests/ -q --cov=app --cov-report=term-missing`（带分支列与缺失行号）。口径与阈值配置在 `pyproject.toml [tool.coverage.*]`：`branch=true`（分支含口径，line+branch 合并计总覆盖率）+ `fail_under`（**当前值、基线来历与历次上调以该文件的注释为单一事实来源**；本指南与 `ci.yml` 都不复述数值——#621 之前 `82` 同时硬编码在 5 处、改一次要动 4 个文件，这本身就是棘轮长期没被执行的摩擦之一）。CI backend-test job 带 `--cov` 运行，跌破阈值即门禁失败；该 job 的 Step Summary 同时印出**门禁真正比较的合并口径 TOTAL** 与距阈值的 pp 差（#621）。
  - **棘轮规则（口径由 #621 钉死）**：`fail_under` 只升不降。此前条文只写「任何 PR 全量实测超阈值 ≥1pp 就上调到实测下取整」，没定义「实测」是哪一次运行、也没定余量，结果是 2026-09-09 定 82 之后 **94 个 merge 里至少 4 次触发点（84/85/86/87）全被跳过**，缺口长到 5.06pp（≈458 units：删/skip 掉这个量级的测试 CI 仍全绿，而增量门禁只看 `app/` 改动行、删测试不产生改动行，它看不见）。四条口径：
    - **触发（谁该动）**：任何 PR——只要「最近一次 main 的全量实测」超当前阈值 ≥1pp 即触发，**不看本 PR 自身增量多少**（+0.01pp 的 PR 照样触发）。刻意用「距阈值的缺口」而非「本 PR 的贡献」作判据：后者要 CI 多测一次 base 全量（≈3 分钟/PR），且缺口会永久留在原地——自愈性是这条规则唯一的执行力来源。与覆盖率无关的 PR 触发时，可另开独立 chore PR 补齐，不强制夹带（铁律 3）。
    - **「实测」= 最近一次 main 的全量运行**，不是本 PR head/merge 那次的数：后者会因 base 落后而系统性偏低（实测 #614 的 base 落后 main 8 小时即低 0.60pp）。
    - **目标值 = `floor(main 实测 − 1pp)`**，与前端 `vitest.config.ts` 同口径；并受硬约束「**不得高于本 PR 自身那次全量实测的下取整**」（否则本 PR 会被自己刚抬的阈值弄红：#614 自身运行 86.47%，写 87 即 CI 红，而它的改动行覆盖是 100%）。两者取小。留 1pp 不是保守而是必要：分母 9050 units 下 1pp = 90 units，而同一 commit 两次运行的噪声就有 5 units（CI 87.06 / 本地 87.12）；若按 `floor(实测)` 定 87，余量只剩 0.06pp ≈ 5 units，base 漂移容忍 ≈5 小时，且新代码按增量门禁最低档 80% 覆盖时加 ~79 units 就会让全局门禁红——等于把「新码 ≥80%」偷偷抬成「≈100%」。
    - **「实测」指合并口径 TOTAL**（stmts 与 branches 一起算），即 `--cov-report=term` 的 `TOTAL` 行 / Step Summary 的「合并口径 TOTAL」行。**不是** `line-rate`（行覆盖）也不是 `branch-rate`（分支覆盖）：main@e882912 三者分别是 87.06 / 89.63 / 78.67，照 line-rate 下取整会写 89 而立刻长红。分支覆盖不单设独立阈值（`branch=true` 下 `fail_under` 已是分支含口径）。
  - 注意 fail_under 作用于 `--cov` 收集的那次运行：本地跑**子集**加 `--cov` 必然跌破阈值（子集覆盖不了全量代码），属预期，阈值只对全量运行有语义。
- **增量覆盖率门禁（#464）**：CI `backend-test` 在 pytest 之后跑
  `diff-cover backend/coverage.xml --compare-branch=<PR base.sha> --fail-under=80`，
  只约束**本 PR 改动行**——堵住「新模块 0% 覆盖被既有高覆盖稀释通过」。与全局
  `fail_under` 职责正交（增量防新码裸奔、全局防整体退化），两者并行。本地复现：
  `cd backend && pytest tests -q --cov=app --cov-report=xml`，再从**仓库根**跑 diff-cover
  （diff-cover 自行按 git root 对齐 `<source>` 绝对路径，实测 cwd 不影响选行；从仓库根跑
  是为了 `diff-cover.md` 落在仓库根，Summary/artifact 依赖该相对路径）。阈值 80 低于全局
  `fail_under`：首次启用避免大面积红，观察一期后可上调。该门禁与全局阈值度量的是**同一个集合**——
  只有 `--cov=app` 收集到的文件（`pyproject.toml` `source = ["app"]`），alembic/scripts
  等口径外文件**不受任何覆盖率门禁约束**。**退化可见化**：若映射断裂，diff-cover 会
  报 `No lines with coverage information` 并 exit 0（静默空转），故 CI 在有新增行落
  `backend/app/` 时发 `::warning::` 提示人工确认（不 fail：只改注释的 PR 也会合法地无可测行）。

## 3. 种子数据（单一事实来源）

[tests/seed_base.py](tests/seed_base.py) 提供两个入口，改种子只改这一处：

* **`seed_base_data(db)`**——基础数据：维度字典、适用关系、4 平台、10 产品（4 虚拟 + 6 业务，含 #522 分红在途）、交易日历、draft 组合 `E2E_PORT` 与测试用户。pytest、CI E2E、本地 E2E 共用；消费入口、测试口令及日历增量补尾见该文件。
* **`seed_e2e_active(db)`**——E2E 专属活跃组合 `E2E_ACTIVE`（#354）。**仅两处 E2E 脚本在 `seed_base_data` 之后调用，不进 pytest session 种子**，避免业务数据泄漏进全局账本断言；具体消费方、动态日期编排、service 造数与单事务幂等设计见该函数 docstring，创建与确认之间的 `db.flush()` 理由见其调用点注释（#493）。

**前端 E2E 依赖两个组合的形态契约，勿删勿改形态**：完整定义与回归断言由 [test_seed_contract.py](tests/integration/test_seed_contract.py) 持有，**改种子形态先改契约测试**；它在 function 级 fixture 现造 E2E_ACTIVE，不操作共享 E2E 库。spec 经 `frontend/e2e/helpers.ts` 按 code 直达，缺组合或形态退化会硬失败，不再优雅 skip。

* `E2E_PORT`：draft、零交易/申赎/快照——platform-select-search、trade-buy-amount-linkage（用例 7 依赖零快照的 1.0000 首购窗口）等 spec 的目标。
* **禁止对共享 `E2E_ACTIVE` 跑 recalculate/catch-up/generate-next**：它承诺固定快照与可编辑窗口；auto_confirm 不确认调仓，到期 pending 调仓会阻断推进，相关场景须自建隔离组合。交易、价格与快照编排查 `seed_base.py::seed_e2e_active`，不在指南复制数值。

日历起点固定 2025-01-01，终点随 today + 365 天滚动（#468，原固定 2026-12-31 会形成日期时间炸弹：2027-01-04 起 `frontend-e2e` 红、2028 起 `test_seed_contract` 红）。「日历未同步」哨兵测试（`test_trading_day`/`test_snapshot_service`）取 today + 400 天动态日期；today+400 哨兵**必须保留**（`test_seed_contract` 仍断言该形态），它测的是**未来侧**耗尽，不随终点滚动漂移。向过去回溯的起点耗尽、#591 后的异常行为与 RuntimeError 守卫保留理由见 `seed_base.py::seed_e2e_active` docstring，两种方向不可混同。E2E spec 的日期锚定一律经 `/api/trading-calendar` 取「today 起最近一个交易日」，禁止以 `new Date()` 直接当交易日或写死年份。

## 4. 本地启动

先确认配置指向要操作的数据库（见 `.env.example`），从 `backend/` 运行：

```bash
python -m app.bootstrap status
python -m app.bootstrap check
uvicorn app.main:app --reload
```

首次初始化或 schema 待升级时，在明确授权目标库后执行 `python -m app.bootstrap prepare --expect-state "<status 输出的 fingerprint>"`，再运行 check。`status` 只报告状态（探测成功退出 0 不等于已准备）；`check` 仅 ready 退出 0，未准备退出 1；执行错误退出 2。指纹绑定目标身份、当前 schema（含列与必需非空约束）、revision、任务缺失项及本次迁移内容；prepare 在数据库锁内再次比对，状态改变即拒绝，不自动接受新状态。

应用 import 不连接数据库；lifespan 先 check，再同步已有任务文案、恢复孤儿任务和启动调度，**不运行 DDL/迁移**。调度 JobStore 缺表拒绝启动，容器 entrypoint 仅透传命令（#537）。prepare 显式执行 `create_all → alembic upgrade head → JobStore 建表与任务种子`；**alembic 不能单独从零建库**（如 0007 直接 UPDATE product）。MySQL 使用同一连接持有初始化锁并执行迁移；失败不自动 downgrade，不以 revision 未变推断 DDL 未执行。

SQLite 的 prepare 仅建模型/调度表与任务种子，**不跑 MySQL 历史迁移、不 stamp 伪造迁移完成**，不能替代 MySQL 验收。只读探测不创建或修改数据库本体；SQLite 自身可能生成 WAL/SHM 协调文件，不使用会忽略 WAL 内容的 immutable 模式。后端 pytest 的自有建库入口和本地 E2E 的空 lifespan 仍独立于生产迁移链。

## 5. 迁移（alembic）

- 新迁移必须提供可逆 downgrade；CI（backend-test-mysql）对最新一条迁移做 downgrade/upgrade 往返验证；确不可逆时 PR 设 `SKIP_DOWNGRADE` 豁免、合入后移除。
- **写新迁移 / 改数据模型前先读 [数据模型切片](agents/data_model.md)**：外键约束名须以模型 `ForeignKey(name=...)` 为规范名（#434）、全库字符集统一 utf8mb4（#427/#433）、四张日志表 schema 的事实来源是迁移 0013（#405）——三条高发坑的完整前提与例外都在该切片。
- **采纳型迁移**（把早已存在的事实纳入管理，`upgrade()` 对已存在的库近乎 no-op）的 **downgrade 刻意 no-op、且不得 `raise`**：**0013**（四张日志表纳入 alembic）与 **0016**（`nav_sync_detail.job_id` 外键去重收敛）。no-op 的逆操作本身无物可还原，`raise NotImplementedError` 还会把 `ci.yml` 的 `alembic downgrade -1` 弄红。理由逐条写在各自 `downgrade()` 的注释里。
- **回填型迁移的 downgrade 亦可刻意 no-op**：**0020**（`price_record.pct_change` 存量回填，#692）是本仓第一条**非采纳型** no-op —— `upgrade()` 真写了约 24.4 万行，downgrade 却什么都不做。适用边界三条同时成立才照此办理：① 被回填的值可由**同表其他列**重新推导（重跑迁移即可恢复，无数据被销毁）；② 反向清除会连带删掉上线后运行期正常写入的合法值（库里无从区分「迁移补的」与「同步写的」）；③ 该列是**纯展示列、无账务下游**，回滚功能本身不需要动数据。有账务下游的回填不得套用。理由同样写在 `downgrade()` 注释里，并登记进[回滚手册的迁移可逆性表](../docs/runbooks/deploy-rollback.md#43-现有迁移可逆性速查downgrade-风险)——注释在仓库里、回滚决策在服务器上，只写注释等于运维查不到。
- 现有不可逆迁移：**0006、0008**（含 DROP 列），回滚只能靠备份。
- **部分条件下不可逆**：**0014**（日志/同步明细表 utf8mb3→utf8mb4）与 **0015**（全库 utf8mb4）的 downgrade 在目标表已含 4 字节字符时跳过该表并打 WARNING（反向转码必然失败，跳过优于半途而废），故对空库/无 4 字节数据的库仍是完整可逆迁移——CI 往返可过、不需要豁免。0015 的关系是 0014 → 0015（`down_revision = '0014'`）：0014 只转五张日志/同步明细表，0015 把库级默认与其余表一次转净，**0014 已在生产执行过、刻意不改**。
- **条件性拒绝降级（零写入整体中止）**：**0019**（`share_change_event.cash_pay_date` + `IN_TRANSIT_DIVIDEND` 种子，#522）的 downgrade 先探测「存在非空 `cash_pay_date`」与「该产品被外键引用」，任一命中即 `RuntimeError`，且拒绝发生在任何 DELETE/DROP 之前——与 0014/0015 的「跳过 + 继续」不同，是整体中止，故功能一旦被使用即不可回退（走前滚或快照），未被使用的库（含 CI 空库往返）完整可逆。守门：`tests/unit/test_migration_0019.py` 逐表断言拒绝路径零写入。**0022**（`share_change_event.share_confirm_date`，#743）同族：downgrade 在任何 DDL 之前探测「存在非空 `share_confirm_date`」，命中即 `RuntimeError`（该列被使用过即意味着「份额在哪一天到账」的记账事实存在，删列即销毁）；未被使用的库完整可逆，列不存在时空转。运维速查见[回滚手册的迁移可逆性表](../docs/runbooks/deploy-rollback.md#43-现有迁移可逆性速查downgrade-风险)。
- **0025 凭证迁移同样拒绝破坏性降级**（#797）：表内存在**任何记录**（含已撤销、已过期或历史遗留，判据只看有无行、与 `expires_at` / `revoked_at` 无关），或审计已记录凭证身份时，在任何 DDL 前整体拒绝；`log_cleanup` 按 90 天保留期回收失效凭证后两表逐步变空，判据随时间自然放宽，此时凭证结构可往返。回收属例行生命周期，不削弱该保护；手工提前删除记录仍属绕过。回滚认证代码仍可能绕过持久化撤销，须遵守[认证回滚约束](../docs/runbooks/deploy-rollback.md#43-现有迁移可逆性速查downgrade-风险)，不能以保留表结构代替安全验收。
- 种子类 DML 写迁移时双方言（SQLite/MySQL）都要过——迁移文件头注释写清幂等设计。

## 6. 依赖

- `requirements.txt` 是镜像与 CI 的**唯一安装来源**（`Dockerfile:30-32` + CI 侧三个安装点均裸 `pip install -r requirements.txt`——`ci.yml` 两个 job、`e2e-stack.yml` 一个）；`pyproject.toml` 的 `dependencies` 全是 `>=` 下界，**不参与构建**，改它不改变任何安装结果。加依赖须更新 requirements.txt。
- **传递依赖不显式钉版就等于没钉**：未出现在 requirements.txt 的包，版本由构建时解析决定、仓库零记录。已钉：`click`（uvicorn 传递）、`starlette`（fastapi 传递，#314）、`opentelemetry-api`（fastapi telemetry 兼容，固定 1.45.x）。干净环境实测解析 79 个包、requirements.txt 已显式钉住 32 个 distribution（29 行裸名 + 3 行带 extras），**其余 47 个传递依赖仍浮动**（清单见 issue #314；含 `anyio`、`typing_extensions`、`pydantic_core`、`cryptography`、`greenlet`、`h11`/`httptools`/`websockets` 等可能跨大版本者）。
- **本地 ≠ CI**：pip 不升级已满足下界的已装包 → 同一份 requirements.txt 在本地可能是旧版、干净环境解析成新版。dependabot 只 bump 文件、不碰本地 venv，长期不重装即漂移（实测曾落后 28/31 个钉版）。跑后端测试前从仓库根 `.venv/bin/python scripts/verify.py run env` 核对**声明钉版**与当前解释器已装包（不查传递依赖，见「传递依赖不显式钉版就等于没钉」条）；报漂移按输出给出的命令同步（`uv pip install --python .venv/bin/python -r backend/requirements.txt`，幂等、已满足时秒级）。排查单个包版本现象仍可直接 `pip show <pkg>`。
- `pip-audit`（`security-scan.yml`）按**声明**解析，抓不到未声明的传递依赖，别当锁文件用。

## 7. E2E 相关脚本

- `scripts/run_e2e_backend.py`：本地 E2E 后端，先独占监听 `127.0.0.1`，每次独占新建 SQLite 并灌种子，空 lifespan 跳迁移；导入不启动。默认临时目录在退出时清理，`--database` / `E2E_DB_PATH` 指定的新文件保留，已有文件或符号链接拒绝、绝不删除；端口由 `--port` / `E2E_PORT` 指定，默认 8000。子进程隔离 cwd/应用配置，关闭行情和调度。前后端联调优先使用[本地隔离入口](../frontend/e2e/AGENTS.md#1-e2eplaywright)，不复用其他运行的库或服务（#619）。
- `scripts/seed_e2e.py`：CI E2E 种子入口，**未设 `DATABASE_URL` 直接拒绝**（防误连）。

## 8. OpenAPI 契约检查与导出

从仓库根、使用安装了 `backend/requirements.txt` 的 Python（发布使用 `.venv-openapi/bin/python`）：

```bash
python backend/check_openapi.py
python backend/export_openapi.py --offline
python ir-cli/scripts/gen_response_fields.py
python ir-cli/scripts/gen_response_fields.py --check
```

- 检查与离线导出共用 `openapi_runtime.py`（#539）：父进程不导入 app；子进程使用独立临时 cwd/SQLite，不加载业务 `.env`，不继承数据库、外部服务凭证或 `APP_VERSION`，强制关闭调度和 DEBUG。超时 60 秒，子进程退出后清理整个目录（含 WAL/SHM）；失败与清理异常均报错。
- `check_openapi.py` 始终只读当前仓库的 `backend/openapi.json`，退出码 **0 一致 / 1 漂移 / 2 执行失败**。不同 cwd 不改变检查目标。
- `--offline` 默认原子替换当前仓库的 `backend/openapi.json`，自定义输出用 `--output 路径`；生成失败不覆盖旧契约。线上 `export_openapi.py [URL] [输出路径]` 仅保留兼容，CI/release 使用隔离离线入口。
- 隔离反例测试：从仓库根运行 `python -m pytest scripts/tests/test_openapi_isolation.py -q`（仅 stdlib + pytest，不加载后端 conftest）。pytest 侧的同类隔离见「跑测试」节的 `tests/db_isolation.py`（#539 第二单元），守门反例集 `tests/unit/test_db_isolation.py`。
