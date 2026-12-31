# backend/AGENTS.md — 后端模块指南

> 先按[根指南](../AGENTS.md#2-按任务加载)定位；业务读[业务规则](../docs/reference/business-constraints.md)，日志读[日志规范](../docs/reference/logging.md)，文档读 [AI 文档规范](../docs/reference/documentation.md)。

> **索引**：§1 架构 · §2 测试表 · §3 种子 · §4 启动 · §5 迁移 · §6 依赖 · §7 E2E · §8 OpenAPI。

## 1. 架构

### 1.1 分层目录与职责

| 目录 | 职责 |
| --- | --- |
| `app/routers/` | HTTP 薄适配：鉴权、调 service、`db.commit()`、序列化；业务错误交全局 handler |
| `app/services/` | 业务规则、不变量、计算、状态机、ORM 读写；**只抛领域异常、不 import fastapi、不 commit（可 flush）** |
| `app/models/` / `app/schemas/` | SQLAlchemy 表模型；Pydantic 请求/响应模型 |
| `app/constants/` | 常量单一来源；`log_charset.py` 的 0014 `CHARSET_TABLES` 快照只读；`db_charset.py` 与 0015 共用字符集（`test_db_charset.py` 守门）；埋点禁写字面量 |
| `app/utils/` | 安全、量化 `quantize.py`、死锁重试 `db_retry.py` 等工具 |
| `app/config.py` / `database.py` / `dependencies.py` | 配置、DB 会话、鉴权依赖；**声明式 `Base` 在 `app/models/base.py`**（见[模型切片](agents/data_model.md)） |

跨任务保护（分层/事务/异常/文案/认证与代理凭证）见 [common.md](agents/common.md)。

### 1.2 路由与 API 前缀

端点以 `app/main.py` 注册为准（`/api/<资源名>`，`cash_transfers` 为 portfolios 子资源）。

- JSON 端点必须声明 `response_model`；例外在 `test_response_model_guard.py` 白名单登记（只减不增），并与 `openapi.json` 互证。
- 更新路径接入 `null_guard.reject_explicit_nulls`：显式 null 一律 422 `INVALID_PARAM`，**勿为新字段放行 null**；见[易错陷阱](../docs/reference/business-constraints.md#易错陷阱)。
- 清除型字段以 `allow` 声明；`portfolio.display_config` 的 null/`{}` 为清空（[错误码](../docs/reference/business-constraints.md#错误码总表) `INVALID_DISPLAY_CONFIG`）。

### 1.3 核心服务

<a id="backend-auto-confirm"></a>

* **`snapshot_service.py`**：见 [snapshot 切片](agents/snapshot_service.md)；1213 重试见 [`db_retry.py`](app/utils/db_retry.py)；规则 [快照](../docs/reference/business-constraints.md#rule-snapshot)、[在途](../docs/reference/business-constraints.md#rule-cash-transit)（现金规则见下方 `position_service.py` 条目）。

* **[position_service.py](app/services/position_service.py)**（无切片，可用量口径唯一完整落点）：[现金](../docs/reference/business-constraints.md#rule-cash) · [可用量](../docs/reference/business-constraints.md#可用量口径) · [现金更新](../docs/reference/business-constraints.md#rule-cash-override) · [流水](../docs/reference/business-constraints.md#rule-cash-flow)。
  - `calculate_available_cash(as_of_date=...)`：空＝不封顶；基线仅 CASH、排除在途。
  - `exclude_override_on=...`：基线取严格早于该日的最新快照（等价该日更新不存在），须同给 `as_of_date`。
  - `calculate_available_cash_batch` 与标量逐键同值、查询数不随键数增长，**禁止反向逐键调标量**；`exclude_override_on_key_date=True` 同口径（重估行更新前值）。
  - 写守卫 `_assert_cash_override_writable`：`value_date <= 最新快照日` 拒 `SNAPSHOT_DEPENDENCY`；`computed_value` 退役，参照值只写审计 `new_value.reference_cash`。
  - `compute_cash_balance` 全量 confirmed 口径**不可作降级基线**；无快照禁止「全量基线 + 1970 哨兵增量」双计账，见 [test_position_service.py](tests/unit/test_position_service.py) `TestNoSnapshotCashCountedOnce`。

* **`trade_service.py`**：见 [trade 切片](agents/trade_service.md)；[调仓矩阵](../docs/rules/rule-trade-leg.md) · [生命周期](../docs/rules/rule-lifecycle.md)；锚点 [调仓](../docs/reference/business-constraints.md#rule-trade) · [现金腿](../docs/reference/business-constraints.md#rule-trade-leg) · [读侧](../docs/reference/business-constraints.md#rule-trade-read) · [生命周期](../docs/reference/business-constraints.md#rule-lifecycle)。

* **`subscription_service.py`**：见 [subscription 切片](agents/subscription_service.md)；[申赎](../docs/rules/rule-subscription.md)（[锚](../docs/reference/business-constraints.md#rule-subscription)）· [组合管理](../docs/rules/rule-portfolio.md)。

* 其余隐性契约：
  - 数据源批量切换 fail-fast 零写入；[产品规则](../docs/reference/business-constraints.md#rule-product)。
  - `product_service.py::calculate_confirm_days` 是确认天数单一实现；`product_service.py::delete_product` 仅删无引用产品（虚拟产品无豁免），检查复合 FK 表并补查无 FK 的 `manual_market_value`，`nav_sync_detail` 豁免；有引用抛 409 `PRODUCT_HAS_DEPENDENT_DATA`，savepoint 内 delete+flush 兜底竞态，成功后同事务调 `bump_summary_version`，**service 不 commit**。
  - 累计收益只读：[cumulative-profit](../docs/rules/rule-cumulative-profit.md)（[锚](../docs/reference/business-constraints.md#rule-cumulative-profit)）；缺省无快照降级 None、显式日期抛 `NOT_FOUND`。
  - 台账组合（`ledger_service.py`/`ledger_profit_service.py`）流水配同平台同日市值、批量单事务、缺配对链降级；`compute_ledger_totals_batch` 固定 3 查询；[台账组合](../docs/reference/business-constraints.md#rule-ledger-portfolio)。

* **精度**：入口 [`quantize.py`](app/utils/quantize.py)，切片 [quantize](agents/quantize.md)（守门清单/AST 豁免）；[rule-precision](../docs/rules/rule-precision.md)（[锚](../docs/reference/business-constraints.md#rule-precision)）。

* **份额变动事件**：切片 [share_change_event](agents/share_change_event_service.md)；[事件](../docs/reference/business-constraints.md#rule-event) · [正文](../docs/rules/rule-event.md) · [现金](../docs/rules/rule-cash.md)；细分 [分红](../docs/rules/rule-event-dividend.md)（[锚](../docs/reference/business-constraints.md#rule-event-dividend)）· [检测](../docs/rules/rule-event-detect.md)（[锚](../docs/reference/business-constraints.md#rule-event-detect)）· [方式](../docs/rules/rule-event-method.md)（[锚](../docs/reference/business-constraints.md#rule-event-method)）· [日期](../docs/rules/rule-event-dates.md)（[锚](../docs/reference/business-constraints.md#rule-event-dates)）。

* **审计/错误**只经 `audit_service.record_audit`/`record_system_error`，不 commit；见[审计规范](../docs/reference/logging.md#logging-audit)。router catch-all 的 `except Exception`→5xx 须调 `app/error_reporting.py::report_unexpected(e, operation=...)`；`BusinessError`/`ValueError` 走全局 WARNING。

<a id="backend-models"></a>
### 1.4 数据模型与关键约束

见 [数据模型切片](agents/data_model.md)；写迁移/改模型前读该切片与 §5。

### 1.5 配置与运行

* 配置以 `app/config.py` + `.env` 为准；日志由 `app/logging_config.py::setup_logging` 配置，约束见[运行日志](../docs/reference/logging.md#logging-runtime)。
* 调度（`scheduler_enabled`）：`daily_nav_sync`、`daily_snapshot_generate` 各持 MySQL `GET_LOCK`，cron 取 `scheduler_cron_daily`/`scheduler_cron_snapshot`；自动快照仅处理 `auto_snapshot_enabled=True`（默认 False）。
  - `cron_expr` **生效源是 settings**，DB 行仅展示，启动同步为 settings 值。
  - **业务时钟**：`settings.timezone`（默认 Asia/Shanghai）是触发时区与业务日期单一来源；业务日一律用 `app/utils/business_time.py` 的 `business_today()`/`business_yesterday()`/`business_now()`/`business_day_start()`，**禁用 `date.today()`/`datetime.now()`**（UTC 容器下 07:00 CST 的「昨天」落 T-2、闸门反转）；测试冻结走 `_utcnow`；naive 墙钟须与 `started_at` 同钟比较（`scheduler_service._snapshot_succeeded_today`）。
  - JobStore 为共享 DB 表、缺表拒启动；锁被占、非交易日、当日已成功三类跳过不落记录；明细见[任务规范](../docs/reference/logging.md#logging-tasks)。
* 数据源 Tushare/AkShare，`data_sources` 路由读写 `.env`；权限见[认证规则](../docs/reference/business-constraints.md#rule-auth)（凭证例外见 [common.md](agents/common.md)）。

***

## 2. 跑测试

```bash
cd backend && pytest tests -q
```

- **默认跑影响面子集**，拿不准宁宽勿窄；全量由 CI 兜底（SQLite+MySQL 双套，映射见 `.github/workflows/ci.yml` 的 `changes` job）。示例：`pytest tests/test_snapshot_service.py -q -x`、`pytest tests -q -k snapshot`；多区域取并集，表外按 `-k <领域词>` 圈定：

  | 改动区域 | 最小子集 |
  | --- | --- |
  | `snapshot_service.py`（生成/重算/级联回退） | `pytest tests/unit/test_snapshot_service.py tests/integration -q -k snapshot` |
  | 产品级非披露日取价例外（`nav_price_exception_service.py` / `routers/nav_exceptions.py` / `snapshot_service._resolve_snapshot_nav_price` / `market_data_service.get_nav_coverage` / 迁移 0034、0035，#1198） | `pytest tests/unit/test_nav_price_exception_service.py tests/integration/test_nav_price_exceptions_api.py tests/integration/test_snapshot_nav_exception.py tests/integration/test_nav_exception_discovery.py tests/integration/test_market_data_coverage.py tests/unit/test_migration_0034.py tests/unit/test_migration_0035.py -q`（迁移两条与覆盖盘点 `-k` 抓不到，须显式列出；候选发现的上游复查在 `tests/unit/test_data_source_probe.py`） |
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

- 通配项只匹配复数前缀：新测试命名 `test_trades_*`/`test_subscriptions_*`/`test_cash_transfers_*`，否则静默漏圈；单数文件显式入表；跨核心服务改动连带 `-k snapshot`。
- **测试库由 pytest 选定**（`tests/db_isolation.py`，conftest 在 **`import app.main` 前**调用）：`TEST_DB_URL` > `backend/.env.test` > 会话临时 SQLite；`DATABASE_URL` 忽略，`SCHEDULER_ENABLED` 恒关；CI 账号见 [test_ci_mysql_account.py](../scripts/tests/test_ci_mysql_account.py)。
- **破坏性初始化只打在 pytest 持有实例**：空库/本次自建/带 `__ir_pytest_ownership__` 且无不明表，否则拒绝；只回收自建临时目录。
- **marker**：`unit`/`integration`/`e2e` 由 `tests/conftest.py::pytest_collection_modifyitems` 自动打标；`dialect` 显式声明（MySQL 方言，SQLite skip），`test_dialect_marker_guard.py` 守门。
- **覆盖率**：阈值与 `branch=true` 口径在 `pyproject.toml [tool.coverage.*]`；棘轮以最近 main 全量实测为基准，口径为合并 TOTAL，子集加 `--cov` 必红属预期。
- **增量门禁**：CI 跑 `diff-cover backend/coverage.xml --compare-branch=<PR base.sha> --fail-under=80`；本地先在 `backend/` 跑全量 coverage，再回仓库根执行；映射断裂时 exit 0 并提示 `No lines with coverage information`。

## 3. 种子数据（单一事实来源）

[tests/seed_base.py](tests/seed_base.py) 两入口，改种子只改这里：

* **`seed_base_data(db)`**：字典/适用关系/平台产品（含分红在途）/日历/draft `E2E_PORT`/测试用户，pytest/CI/E2E/本地共用。
* **`seed_e2e_active(db)`**：活跃组合 `E2E_ACTIVE`，仅两个 E2E 脚本在 `seed_base_data` 后调用，**不进 pytest session 种子**。

形态契约由 [test_seed_contract.py](tests/integration/test_seed_contract.py) 持有，**改形态先改契约测试**；E2E spec 经 `frontend/e2e/helpers.ts` 按 code 取种子。

* **禁止对共享 `E2E_ACTIVE` 跑 recalculate/catch-up/generate-next**：固定快照与可编辑窗口会被到期 pending 调仓阻断，相关场景自建隔离组合；见 `seed_base.py::seed_e2e_active`。

日历起点 2025-01-01、终点 today+365 滚动；**today+400 哨兵必须保留**（契约断言未来侧耗尽），耗尽守卫见 docstring。E2E 日期经 `/api/trading-calendar` 取最近交易日，禁止 `new Date()` 取当日或写死年份。

## 4. 本地启动

先确认配置指向目标库（`.env.example`），从 `backend/` 运行：

```bash
python -m app.bootstrap status
python -m app.bootstrap check
uvicorn app.main:app --reload
```

初始化或 schema 待升级：授权目标库后执行 `python -m app.bootstrap prepare --expect-state "<status 输出的 fingerprint>"` 再 check。`status` 退出 0 ≠ 已准备；`check` ready 退出 0、未准备 1、执行错误 2。指纹绑定目标身份、schema（列与非空约束）、revision、任务缺失项与迁移内容；prepare 锁内复检，状态改变即拒绝。

import 不连库；lifespan 先 check，再同步任务文案、恢复孤儿任务、启动调度，**不跑 DDL/迁移**；JobStore 缺表拒启动。prepare 顺序为 `create_all → alembic upgrade head → JobStore 建表与任务种子`；**Alembic 不能单独从零建库**（如 0007 直接 UPDATE product）。MySQL 同连接持初始化锁；失败不自动 downgrade，也不以 revision 未变推断 DDL 未执行。

SQLite prepare 只建模型/调度表与种子，**不跑历史迁移、不 stamp 伪造完成**，不能替代 MySQL 验收；不用忽略 WAL 的 immutable 模式；pytest 建库与 E2E 空 lifespan 独立于生产迁移链。

## 5. 迁移（alembic）

- 新迁移必须可逆 downgrade；CI 往返最新一条，不可逆时 PR 设 `SKIP_DOWNGRADE`、合入后移除。
- 写迁移先读 [模型切片](agents/data_model.md)：全库 utf8mb4，FK 名以 `ForeignKey(name=...)` 为准；日志表 schema 源在 0013。
- **采纳型**（0013/0016，对已存在库近 no-op）downgrade **刻意 no-op 且不得 raise**，理由写注释。
- **回填型 no-op**（0020 回填 `price_record.pct_change`）三条件：可由同表他列重算；反向清除会误删运行期合法值；纯展示列无账务下游；登记[回滚手册可逆性表](../docs/runbooks/deploy-rollback.md#43-现有迁移可逆性速查downgrade-风险)。
- 不可逆 **0006、0008**（DROP 列），只能靠备份。
- **条件不可逆（跳过+WARNING）**：0014/0015 转 utf8mb4，含 4 字节字符的表跳过，空库往返可过；0014 已在生产执行、刻意不改。
- **条件拒绝降级（零写入整体中止）**：0019（非空 `cash_pay_date` 或 FK 引用）、0022（非空 `share_confirm_date`）在任何 DDL/DELETE 前命中即 `RuntimeError`；已使用不可回退，未使用库（含 CI 空库）可逆；`test_migration_0019.py` 守门零写入。
- **0025 凭证迁移**：凭证表有**任何行**（含撤销/过期）或审计已记凭证身份，即在 DDL 前整体拒绝；`log_cleanup` 90 天回收后放宽；认证回滚约束见[回滚手册](../docs/runbooks/deploy-rollback.md#43-现有迁移可逆性速查downgrade-风险)。

## 6. 依赖

- `requirements.txt` 是镜像与 CI **唯一安装来源**；`pyproject.toml` 只有 `>=` 下界，不参与构建。
- **传递依赖不显式钉＝没钉**：已钉 `click`、`starlette`、`opentelemetry-api`（1.45.x），其余包构建时解析。
- **本地 ≠ CI**：pip 不升级已满足下界的包；测试前用 `.venv/bin/python scripts/verify.py run env` 核对，并按输出同步 `backend/requirements.txt`。

## 7. E2E 相关脚本

- `scripts/run_e2e_backend.py`：独占 `127.0.0.1`，每次新建 SQLite 灌种子，空 lifespan 跳迁移；临时目录退出清理，`--database`/`E2E_DB_PATH` 指向的新文件保留，**已有文件或符号链接拒绝、绝不删除**；子进程隔离配置并关调度；联调用[本地隔离入口](../frontend/e2e/AGENTS.md#1-e2eplaywright)。

## 8. OpenAPI 契约检查与导出

从仓库根、用装了 `backend/requirements.txt` 的 Python（发布用 `.venv-openapi/bin/python`）：

```bash
python backend/check_openapi.py
python backend/export_openapi.py --offline
python ir-cli/scripts/gen_response_fields.py
python ir-cli/scripts/gen_response_fields.py --check
```

- 共用 `openapi_runtime.py`：父进程不导 app；子进程使用独立临时 cwd/SQLite，隔离 `.env`、凭证与 `APP_VERSION`，关调度 DEBUG；超时 60 秒，退出清理临时目录。
- `check_openapi.py` 只读仓库 `backend/openapi.json`，退出码 **0 一致 / 1 漂移 / 2 失败**，与 cwd 无关；`--offline` 原子替换，失败不覆盖旧契约。
- 隔离测试：仓库根 `python -m pytest scripts/tests/test_openapi_isolation.py -q`。
