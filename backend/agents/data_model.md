# 数据模型切片：数据模型与关键约束

> 本切片持有 `backend/AGENTS.md` §1.4 的完整实现说明（#1061 Phase 2 第 4 条）。
> 入口仍在 [backend/AGENTS.md](../AGENTS.md) §1.4，并在 §5「迁移（alembic）」加直连；
> 业务规则正文仍在[业务规则](../../docs/reference/business-constraints.md)；
> 本文件不复制业务规则，只持实现侧的机制、边界与例外。

表结构与全部唯一约束以 `app/models/` 为准。需记住的设计决策：

* `trade.transfer_group` **NOT NULL**（每笔 trade 必属一个业务组），唯一约束 `(transfer_group, product_code, trade_type)`：基金腿与 CASH 腿按 `product_code` 区分、现金转移两腿按 `trade_type` 区分、申赎为单腿 `sub_{id}`，故 NOT NULL 下仍无碰撞。

* `trading_calendar` 为 **`(calendar_date, exchange)` 联合唯一**（#777）：双市场日历（`SSE` 缺省 / `HKEX`），`exchange` NOT NULL + server_default 'SSE'，存量形态由迁移 0023 收敛（完整可逆：downgrade 删非 SSE 行、恢复单列唯一）。**所有 TradingCalendar 查询必须带 exchange 过滤**——同一日期有两行，漏过滤会随机命中另一市场的行、`limit` 窗口被稀释。产品市场 → 日历的单点映射在 `trading_utils.exchange_for_market`（HK_MUTUAL→HKEX，其余→SSE）；切换面与保持 SSE 的边界见[交易日规则](../../docs/reference/business-constraints.md#rule-trading-day)。测试种HKEX 行经 `tests/integration/calendar_helpers.py` 镜像生成、用后必须删除（共享库契约）。

* `portfolio_position` 有 CHECK 约束：`shares` 与 `cash_amount` 二者恰有其一（净值型 vs 非净值型）。

* `share_change_event` 日期分工：`entitlement_date`（权益登记日，基数日）+ `ex_date`（除息日）；**「份额应用日」的职责属 hybrid property `share_effective_date`**（#743：reinvest 且设了确认日取 `share_confirm_date`，其余一律 `ex_date`，写法仿既有 `cash_effective_date`、Python/SQL 两侧同口径），快照份额窗口按它选窗、pending 闸门与 auto_confirm 对**非现金分红**按它判键，不存在「份额恒在除息日应用」；**现金分红（#765）的闸门与 auto_confirm 改按 `cash_effective_date` 判**（现金分红不动份额，现金按到账日生效）。默认要求 `ex_date > entitlement_date` 且均为交易日；**两类放宽为 `>=`（同日登记/除息）**：reinvest 设了可空 `share_confirm_date`（仅 reinvest，须为交易日且晚于除息日，#743），或 `cash_dividend`（须携带严格晚于除息日的 `cash_pay_date`，#765）。可空 `cash_pay_date` 仅供现金分红到账（#522，允许非交易日）。两个可空日期字段都是清除型（显式 null = 清空），省略/清空与生效规则见[事件正文](../../docs/reference/business-constraints.md#rule-event)。`parent_event_id` 为基金级拆分子记录自引用。

* 外键删除行为均为 **RESTRICT**，通过业务流程（关闭/停用）管理生命周期，保留历史数据。

* **台账两表**（#905 PR2）：`ledger_entry`（唯一键 `(portfolio_code, platform_code, value_date)`，`market_value` Numeric(15,4) ≥0，`asset_kind` cash/non_cash）与 `ledger_flow`（无唯一约束，`direction` inflow/outflow，`amount` Numeric(15,2) >0）均**可 update/delete、无 ORM 禁改 hook**（D5，与净值型三表只增不改相反）；两表不被现金/在途/快照口径消费（D1）。外键显式命名 `fk_ledger_entry_*`/`fk_ledger_flow_*`（#434）。

* **`price_record` 的写入判据分三层**（#580/#692/#701）：取数层 `akshare_client._finite_number` 只判「是不是有限数」——同一个 helper 既喂价格也喂日涨跌，判正会弄坏平盘 `0.0`；写入层 `_usable_price` 判「上游给没给值」，是 `pct_change` 的唯一判据；`_usable_nav` 在其之上再判「像不像净值」（`quantize_nav` 收口后 `> 0`），管 `unit_price`（不合格整行跳过 + WARNING）与 `accumulated_nav`（不合格只丢这一列）。业务后果与 `MISSING_NAV` 边界见[快照](../../docs/reference/business-constraints.md#rule-snapshot)。
  - 把取数层的 truthiness 折法「顺手统一」成 `is not None` 现在是安全的（#701 起 0 价由写侧响亮拒绝，不再静默消失）；反过来在写侧放宽正负判据，会同时打开快照估值（0 市值）与 `nav_coverage` 盘点（按日期计数，看不见坏值行）两个洞。改任一侧须同时复核另两侧，并跑 `tests/unit/test_sync_product_prices.py` 的 `TestUnusablePriceFiltered` 与 `TestZeroPriceNotCountedAsCovered`。
  - **`_bulk_upsert_prices` 的冲突覆盖有一处例外**（#704）：akshare 场外累计净值整段失效（请求重试耗尽 / 缺「累计净值」列 / 日期整段不可解析）时，取数层在行上带 `accum_degraded`，冲突行保留库里已有的 `accumulated_nav`、只更新其余列。理由是增量窗自 #698 起只回看本地最大起最近 10 个交易日，窗口滑过仍未修复的降级（长时故障）不再被回访，先覆盖就可能抹掉最后的好值。**范围刻意只到降级批次**：放宽成全局「NULL 永不覆盖」会让真实逐日缺值（净值发布时差、坏值）永远修不回来。降级与「上游合法地没有该序列」（货币基金空 DataFrame）必须可区分——后者照旧写 NULL；降级不计失败，但要经 `NavSyncDetail.error_message` 与任务终态 `error_message` 留痕，否则运维答不出「哪些产品的累计净值待补」。守门：`tests/unit/test_sync_product_prices.py` 的 `TestAccumDegradedPreservesExisting`（含两个对照组）。

* **外键的约束名以模型 `ForeignKey(name=...)` 为规范名**（#434）：MySQL **不做**「同列对重复外键」去重（两条同语义约束同时生效），危害是**后续迁移按显式名 `DROP FOREIGN KEY` 只删掉一条**、前提静默失真。故**新加外键一律显式 `name=`**，且与迁移里 `create_foreign_key` 同名；0001 已在所有环境执行过、**刻意不改**，存量收敛交给 **0016**（`nav_sync_detail.job_id` → 恰好一条 `fk_nav_sync_detail_job_id`，**downgrade 刻意 no-op**；根因、三条分支、规则不一致响亮失败与只读哨兵见 [0016 docstring](../alembic/versions/0016_dedupe_nav_sync_detail_job_id_fk.py)）。守门：`tests/unit/test_migration_0016.py`。

* **虚拟产品**（#93/#522）：除 `CASH`（生产为部署期种子落库）外，迁移种子含 `IN_TRANSIT_BUY` / `IN_TRANSIT_SELL`（0006）及 `IN_TRANSIT_DIVIDEND`（#522），与 CASH 同构（`market=""`、`product_type="IN_TRANSIT"`、`confirm_days=0`）；以 `product_code` 区分买入/卖出/分红在途。维度标签（#128）：CASH 产品 `asset_class_code=ASSET_CASH`、其余四维 NULL；IN\_TRANSIT 五维全 NULL。计算与现金可用性见[现金账本](../../docs/reference/business-constraints.md#rule-cash)。

* `is_qdii` 已降级为**纯展示标签**、`nav_lag_days` 逐产品自设（业务语义见[产品规则](../../docs/reference/business-constraints.md#rule-product)）。**回填口径**：迁移 `0012` 仅把场外 QDII 的 `nav_lag_days` 置 1，**港互认基金需由界面/CLI 手工设为 1**——运行期不按产品类型自动映射。

* **资产分类五维度字典**（#128）：`asset_classification` 是正交维度值字典，五个维度 asset\_class（股票/债券/商品/现金，维持 4 类，REITs/另类按需再加）/region/style/size/segment（股票行业·债券期限·商品品种共用一维），产品以 5 个 FK 列挂维度值；字典种子单一事实来源为 `app/constants/asset_dimensions.py`（迁移与 `backend/tests/seed_base.py` 种子共用）。**维度值按需扩展（YAGNI），不为假想需求预留空值**；**asset\_class 的 `sort_order` 即前端饼图/分区色板序位，变更即改色**。分类信息仅读侧派生、快照表无分类列；前端二级分组为**维度子集组合键**（#915）：默认子集股票/债券 `region,segment`、商品 `segment`、现金空（平铺），可经组合级 `portfolio.display_config`（#144/#915）按大类覆盖——值为逗号分隔维度名（如 `"region,segment"`，单值=单元素子集），入库按固定全序 `region→style→size→segment` 归一；JSON 列仅存显式覆盖项（NULL=默认），校验以 `asset_class_dimension_rule` 规则矩阵为准（无规则行的大类如现金不可配），大类一级分区不可变；PUT 显式传 null 或空对象 {} 清空（{} 归一为 NULL 入库）、不传不修改（哨兵区分，service 公开常量 UNSET）。

* **适用关系双层落库**（#135 矩阵落库）：运行期事实来源为 DB（常量为种子源），`validate_dimension_tags` 四层校验叠加、只收紧不放松——①存在性+dimension 匹配；②`is_active` 软失效（无物理删除；update 仅校验实际变化字段的新值，存量引用停用值不阻断其他编辑）；③维度级规则表 `asset_class_dimension_rule`（required/optional，**无行=forbidden，无规则行的大类=现金型全 forbidden**——新建大类配规则后运行期即可用，无需发版）；④值级关联表 `asset_dimension_applicability`（多对多，产品所选值必须关联其 asset\_class）。产品五维标签的「必填/禁止」语义由此两表驱动，不再硬编码。

* **四张日志表的 schema 事实来源是迁移 0013**（#405，四表名单见其 docstring 首行）：此前只由 `create_all` 建表、迁移里没有 `create_table`，模型改列后生产库静默不跟随（schema drift）。0013 逐表 `has_table()` 守卫故幂等；**downgrade 刻意 no-op**：删表 = 销毁审计/登录/任务历史，且 MySQL 下 `task_execution_log` 被外键引用，DROP 会报 errno 3730（理由见 [0013 的 `downgrade()` 注释](../alembic/versions/0013_add_log_tables.py)）。**`audit_log` 列宽是硬约束**（`action` 20 / `resource_type` 50 / `investor_code` 20），改 `audit_actions.py` 常量值先看宽度（`tests/unit/test_audit_service.py` 守门）。

* **全库字符集统一 utf8mb4**（#427/#433，常量单一来源 `app/constants/db_charset.py`）：库级 charset/排序规则、建库语句（`ci.yml` 两处 + `e2e-stack.yml` 一处）、`app/config.py` 连接串与生产 RDS **必须同口径**。缺陷面是**两侧不一致**（utf8mb3 容不下 **4 字节**字符 → errno 1366 让**整条**记录写不进；失效两档名单与「刻意排除写入侧转义/替换」的理由见 [0014 docstring](../alembic/versions/0014_log_tables_utf8mb4.py)）。

  - **两层落地缺一不可**。① **建表侧**：`app/models/base.py` 的 `_CharsetBase.__init_subclass__` 为每个模型子类补 `mysql_charset`/`mysql_collate`（`setdefault` 语义，保留子类显式值与约束元组）；**不得靠逐模型重复配置字符集替代基类钩子**——漏一处就是一处静默 utf8mb3 表。② **存量侧**：迁移 **0015** 逐表 `CONVERT TO CHARACTER SET utf8mb4` + 库级 `ALTER DATABASE`；**0014** 是 #427 中间态、已在生产执行过、**保留不改**。四条被否决的实现路线见 [base.py docstring](../app/models/base.py)。

  - **⚠️ 0015 的「先拆外键 → 转码 → 再建外键」不是可选优化**：MySQL 拒绝在表被外键引用时转码（errno 3780）。约束名**运行时从 `information_schema` 读**再原样重建、绝不硬编码；**禁用 `DROP FOREIGN KEY IF EXISTS`**——MySQL 全系不支持，写了会整批重建外键失败、外键全丢。**downgrade 有条件跳过**（0014、0015 同判据）：反向转 utf8mb3 遇表内已有 4 字节字符必然失败、会让 `deploy-rollback.md` 的 `alembic downgrade` 半途而废，故逐列探测、命中**或探测自身抛错**都跳过该表并打 WARNING（判据、实测数字与幂等自愈见 [0015 docstring](../alembic/versions/0015_db_wide_utf8mb4.py) 与[回滚手册迁移风险表](../../docs/runbooks/deploy-rollback.md#43-现有迁移可逆性速查downgrade-风险)）；守门 `test_db_charset.py`、`test_migration_0015.py`、`test_migration_0014.py`。
