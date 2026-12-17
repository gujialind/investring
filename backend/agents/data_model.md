# 数据模型切片：数据模型与关键约束

> 本切片持有 `backend/AGENTS.md` §1.4 的完整实现说明（#1061 Phase 2 第 4 条）。
> 入口仍在 [backend/AGENTS.md](../AGENTS.md) §1.4，并在 §5「迁移（alembic）」加直连；
> 业务规则正文仍在[业务规则](../../docs/reference/business-constraints.md)。按源码与文档分工（#1060），
> 就地理由与踩坑细节默认由源码注释/docstring 持有，本文件只记读代码拿不到的决策与跨文件不变量。

表结构与全部唯一约束以 `app/models/` 为准。

* `trade.transfer_group` **NOT NULL**（每笔 trade 必属一个业务组）+ 唯一约束 `(transfer_group, product_code, trade_type)`：组成与「为何无碰撞」见 [`trade.py`](../app/models/trade.py) 模型注释（组号编码规则同处）。

* `trading_calendar` 双市场日历（#777）：唯一键 `(calendar_date, exchange)`，`exchange` 缺省 `SSE`。**所有 TradingCalendar 查询必须带 exchange 过滤**——同一日期有两行，漏过滤会随机命中另一市场、`limit` 窗口被稀释（helper 缺省与完整口径见 [`trading_utils`](../app/services/trading_utils.py) 模块 docstring）。产品市场→日历的单点映射是 `trading_utils.exchange_for_market`；存量由迁移 0023 收敛（完整可逆，分支见其 docstring）。测试种 HKEX 行经 [`calendar_helpers.py`](../tests/integration/calendar_helpers.py) 镜像生成、用后必须删除（共享库契约）。业务边界见[交易日规则](../../docs/reference/business-constraints.md#rule-trading-day)。

* `share_change_event` 日期分工（#743/#765）：`entitlement_date` 为权益登记基数日、`ex_date` 为除息日；**份额应用日与现金到账日的单一口径是 hybrid property `share_effective_date` / `cash_effective_date`**（Python/SQL 两侧同口径）——快照份额窗口、pending 闸门与非现金分红 auto_confirm 按前者判键，现金分红不动份额、闸门改按后者。日期约束（默认 `ex_date > entitlement_date` 且均为产品市场交易日；reinvest 设 `share_confirm_date`、cash_dividend 带严格晚于除息日的 `cash_pay_date` 两类放宽为 `>=`）与两个可空日期字段的清除语义见[事件日期规则](../../docs/rules/rule-event-dates.md)；属性文档见 [`share_change_event.py`](../app/models/share_change_event.py)。`parent_event_id` 为拆分子记录自引用。

* 外键删除行为均为 **RESTRICT**：生命周期经业务流程（关闭/停用）管理，保留历史数据。

* **台账两表**（#905 PR2）：`ledger_entry` / `ledger_flow` 与净值型三表相反，**可 update/delete、无 ORM 禁改 hook**（D5），且不被现金/在途/快照口径消费（D1 隔离）。表契约与列语义见 [`ledger_entry.py`](../app/models/ledger_entry.py) / [`ledger_flow.py`](../app/models/ledger_flow.py) docstring。

* **`price_record` 覆盖索引（#1077，迁移 0032）**：`ix_price_record_cover_nav (product_code, market, price_date, accumulated_nav)` 服务产品列表收益排序的 S1 全历史计数与 S2/S3 非空端点定位，避免回表；唯一约束仍由 `uix_price_record` 承担。downgrade 仅删索引、无损，MySQL 在线增删使用 `ALGORITHM=INPLACE, LOCK=NONE`。

* **`price_record` 写入判据分三层**（#580/#692/#701）：取数层 `akshare_client._finite_number` 判「有限数」；写入层 `market_data_service._usable_price` 判「上游给没给值」，是 `pct_change` 的唯一判据（平盘 `0.0` 必须保留）；`_usable_nav` 在其上再判「像不像净值」（`quantize_nav` 收口后 `> 0`），管 `unit_price`（整行跳过 + WARNING）与 `accumulated_nav`（只丢该列）。**改任一层须同时复核另两层**，并跑 `tests/unit/test_sync_product_prices.py` 的 `TestUnusablePriceFiltered` / `TestZeroPriceNotCountedAsCovered`。三层理由与 #704 `accum_degraded` 的冲突保留例外（只到降级批次、与「上游合法缺序列」可区分）见各函数 docstring；业务后果见[快照](../../docs/reference/business-constraints.md#rule-snapshot)。

* **外键约束名以模型 `ForeignKey(name=...)` 为规范名**（#434）：MySQL 不做同列对重复外键去重，后续按显式名 `DROP FOREIGN KEY` 只删一条、前提静默失真。**新加外键一律显式 `name=`** 且与迁移 `create_foreign_key` 同名；0001 刻意不改，存量收敛由 0016 负责（downgrade 刻意 no-op）。根因、三条分支与「不做通用去重」的边界见 [0016 docstring](../alembic/versions/0016_dedupe_nav_sync_detail_job_id_fk.py)，守门 `test_migration_0016.py`。

* **虚拟产品**（#93/#522）：`CASH` 与 `IN_TRANSIT_BUY` / `IN_TRANSIT_SELL` / `IN_TRANSIT_DIVIDEND` 同构（`market=""`、`product_type="IN_TRANSIT"`、`confirm_days=0`），以 `product_code` 区分在途类型；维度标签（CASH→`ASSET_CASH`、在途五维全 NULL）见迁移 0008 与 [`asset_dimensions.py`](../app/constants/asset_dimensions.py)。计算与现金可用性见[现金账本](../../docs/reference/business-constraints.md#rule-cash)。

* `is_qdii` 已降级为纯展示标签（见 [`product.py`](../app/models/product.py) 注释）；`nav_lag_days` 逐产品自设，迁移 0012 只回填场外 QDII，**港互认需手工设为 1**（业务语义见[产品规则](../../docs/reference/business-constraints.md#rule-product)）。

* **资产分类五维度字典**（#128）：正交维度值字典 + 产品 5 个 FK 挂维度值；维度语义、**`asset_class.sort_order` 即前端色板序位（变更即改色）**、YAGNI 扩展约定与种子单一事实来源都在 [`asset_dimensions.py`](../app/constants/asset_dimensions.py) 模块 docstring。前端二级分组默认子集与组合级覆盖（#915）的契约在 `frontend/src/lib/dimensions.ts` 与 `portfolio.display_config`（校验见 `portfolio_service.validate_display_config`）。快照表无分类列，分类信息仅读侧派生。

* **适用关系双层落库**（#135）：运行期事实来源为 DB（`asset_class_dimension_rule` / `asset_dimension_applicability`，常量为种子源）；**无规则行 = forbidden，无规则行的大类 = 全 forbidden**；四层校验（存在性、`is_active` 软失效、维度级规则、值级关联）只收紧不放松，语义与规则矩阵见 [`asset_dimensions.py`](../app/constants/asset_dimensions.py) docstring 与 `validate_dimension_tags`。

* **四张日志表 schema 的事实来源是迁移 0013**（#405，名单见其 docstring 首行）：此前仅由 `create_all` 建表，模型改列后生产库静默漂移；0013 逐表 `has_table()` 幂等，downgrade 刻意 no-op（删表销毁审计/任务历史，且 `task_execution_log` 被外键引用）。**`audit_log` 列宽是硬约束**：具体宽度以 [`audit_log` 模型](../app/models/audit_log.py)为准，改 `audit_actions.py` 常量前必须核对；`test_audit_service.py::TestConstantWidths` 钉住常量与 `SYSTEM_ACTOR` 不超过既有宽度，但不替代新增/改宽字段时的模型对照。

* **全库字符集统一 utf8mb4**（#427/#433，常量单一来源 `app/constants/db_charset.py`）：库级 charset/排序规则、建库语句（`ci.yml` 两处 + `e2e-stack.yml` 一处）、`app/config.py` 连接串与生产 RDS 必须同口径；两侧不一致时 4 字节字符触发 errno 1366、整条记录写不进。**两层落地缺一不可**：① 建表侧由 [`base.py`](../app/models/base.py) 的 `_CharsetBase` 钩子统一补 `mysql_charset`/`mysql_collate`，**不得靠逐模型重复配置**（漏一处即一处静默 utf8mb3 表）；② 存量侧由 0015 逐表 `CONVERT` + 库级 `ALTER DATABASE`（0014 是 #427 中间态、保留不改）。**0015 的「先拆外键 → 转码 → 再建外键」不是可选优化**（MySQL errno 3780）：约束名运行时从 `information_schema` 读、**禁用 `DROP FOREIGN KEY IF EXISTS`**（MySQL 不支持，会导致外键整批丢失）。四条被否决路线、downgrade 跳过判据与实测见 [base.py](../app/models/base.py)、[0014](../alembic/versions/0014_log_tables_utf8mb4.py)、[0015 docstring](../alembic/versions/0015_db_wide_utf8mb4.py) 与[回滚手册](../../docs/runbooks/deploy-rollback.md#43-现有迁移可逆性速查downgrade-风险)；守门 `test_db_charset.py`、`test_migration_0014.py`、`test_migration_0015.py`。
