# 产品列表收益排序结果缓存 — 实施 Spec

- 关联：#1077（C1 查询重写，生产 main `756d744`，迁移 0032 已应用）
- 本轮性质：**只读调研 + 方案设计**。本文件是实施轮的可执行 spec，不含实现代码（仅接口签名与要点）。
- 调研基准 commit：`756d744`（工作区干净，未改任何代码、未建分支/PR/评论）。
- 角色边界：本 spec 由研发负责人产出；实施分派全栈工程师，功能 PR 的 L2 评审由测试工程师执行。

---

## 0. 背景与问题定性

`GET /api/products?sort=return_desc|return_asc` 的耗时不在 Python 排序，而在 `market_data_service.get_product_market_summaries_aggregated` 为约 134 只产品拼出的约 400 臂 `UNION ALL`：RDS 硬解析成本主导，`EXPLAIN` 本身约 0.94s（S2）/0.77s（S3），端到端 P50 约 2.64s。0032 覆盖索引解决的是"执行期回表"，解决不了"解析期"。

方向已定：**在 service 层缓存批量聚合的纯 dict 摘要**，稳态请求不再发起 S1/S2/S3，毫秒级返回；缓存可关闭，关闭后行为与当前逐字一致。

### 0.1 已核实的调用链（行号基于 `756d744`）

1. 路由 [products.py `GET ""`](file:///workspace/investring-l55t60yr/backend/app/routers/products.py#L28-L117)：`include_metrics: bool=False`（L51）、`return_period="y1"`（L52）、`sort: Literal["created","return_desc","return_asc"]="created"`（L53）、`page/page_size`（L54–55）；L59–60 仅收益排序调 `begin_products_read_snapshot(db)`；L99 `total = query.count()`；L100–103 调 `product_service.get_product_page(...)`；L104–117 序列化，仅 `include_metrics` 时挂 `market_summary`。
2. 快照接线 [database.py](file:///workspace/investring-l55t60yr/backend/app/database.py#L42-L95)：`_INCOME_SORT_VALUES=("return_desc","return_asc")`（L42）；`_is_income_sorted_products_request` 精确匹配 path `/api/products` + query `sort`（L46–53）；`_consistent_read_session` 对 MySQL 以 `engine.connect()` + `isolation_level="REPEATABLE READ"` 建连接、`SessionLocal(bind=connection)`、打 `db.info["products_read_consistent_snapshot"]=True`，finally 先关 session 再关 connection（L56–76）；`begin_products_read_snapshot` 对 flagged 会话先 `db.commit()` 再 `exec_driver_sql("SET TRANSACTION READ ONLY")`（L79–83）；`get_db` 对收益排序走该上下文，其余走普通 `SessionLocal`（L86–95）。
3. 分页/排序 [product_service.py `get_product_page`](file:///workspace/investring-l55t60yr/backend/app/services/product_service.py#L222-L247)：
   - `created` 分支（L230–235）：SQL 层 offset/limit 取当前页 ≤20 只，**仅 `include_metrics=True` 时**调旧版 `get_product_market_summaries(db, items)`。
   - 收益排序分支（L236–246）：`items = query.all()` 取**全部筛选产品**（当前 134 只）→ **L238 `get_product_market_summaries_aggregated(db, items)`** → Python 排序（null 末尾、平手按 code/market）→ 内存切片分页。**即使 `include_metrics=False`，收益排序仍全量计算摘要**（排序要用 `interval_returns[return_period]`），L247 仅在 `include_metrics` 时把摘要返回给路由。
4. 重查询 [market_data_service.py `get_product_market_summaries_aggregated`](file:///workspace/investring-l55t60yr/backend/app/services/market_data_service.py#L434-L463)：签名 `(db: Session, products: Sequence[Product]) -> Dict[Tuple[str, str], dict]`；每批 450 只、每批至多 3 条 SELECT（S1 计数与首尾基准；S2/S3 为常量臂顶层 `UNION ALL`，MySQL 加括号）。返回值是**纯 dict 嵌套结构**（`latest_value/latest_value_date/value_basis/interval_returns/return_reasons/return_basis/return_as_of`，L446–456），不含 ORM 实例/Session 引用，天然适合进程内缓存。
5. 价格写入全仓仅两处（grep 核实）：
   - [`_bulk_upsert_prices`](file:///workspace/investring-l55t60yr/backend/app/services/market_data_service.py#L1242-L1372)：空输入 L1263–1264 提前返回；MySQL 走原生 ODKU（冲突列 `unit_price/pre_close/pct_change/source`，累计口径非降级再加 `accumulated_nav`），SQLite 走 ORM fallback；L1372 `return len(values), new_count`。被 `sync_product_prices`（L940，L1029 调用）与后台同步 job `_run_price_sync_job_impl`（L1449+，独立 session、多处 commit）共用，覆盖定时/手动/后台全部价格写入。
   - 产品市场迁移复制行情：[product_service.py 约 L546–560](file:///workspace/investring-l55t60yr/backend/app/services/product_service.py#L546-L560)（`db.add(PriceRecord(...))`，位于 `update_product` 内）。
   - 产品删除在有行情等引用时被 `PRODUCT_HAS_DEPENDENT_DATA` 409 拦截（`delete_product` L883 起，docstring 明确 service 不 commit）。
6. 调度 [scheduler_service.py](file:///workspace/investring-l55t60yr/backend/app/services/scheduler_service.py#L119-L132)：`daily_nav_sync` 默认 `0 7 * * *`（L37 config）、`daily_snapshot_generate` 默认 `30 7 * * *`（L38）；MySQL 命名锁 `daily_nav_sync_lock`/`snapshot_generate_lock`（L70–71）。**快照任务只写快照表，不写 `price_record`**。
7. 部署形态：[backend/Dockerfile](file:///workspace/investring-l55t60yr/backend/Dockerfile#L101) 启动 `uvicorn ... --workers 2`；[docker-compose.yml](file:///workspace/investring-l55t60yr/docker-compose.yml#L17-L45) 单容器 `investring-backend`，`127.0.0.1:8000:8000`，`env_file: .env`，mem limit 2G / cpus 2.0 / reservations 512M；前置 nginx + certbot。**无 Redis、无独立缓存中间件**；`requirements.txt` 无 `cachetools`/`redis`/`prometheus-*`（仅 fastapi 0.165.0、SQLAlchemy 2.1.9 等）。
8. 配置 [config.py](file:///workspace/investring-l55t60yr/backend/app/config.py#L8-L68)：`Settings(BaseSettings)`、`env_file=".env"`、`get_settings()` 带 `@lru_cache`（L66）；现有 `sync_worker_count=2`（L33）、调度开关/cron（L36–38）、`timezone`（L43）。[backend/.env.example](file:///workspace/investring-l55t60yr/backend/.env.example) 仅 24 行，需按既有中文注释风格补项。
9. 前端：[providers.tsx](file:///workspace/investring-l55t60yr/frontend/src/app/providers.tsx#L12-L19) 全局 react-query `staleTime=30s`、`refetchOnWindowFocus=false`、`retry=1`；[useProduct.ts](file:///workspace/investring-l55t60yr/frontend/src/hooks/useProduct.ts#L17-L39) 列表 query `keepPreviousData`、30s staleTime；PC/移动共用 [ProductsContent.tsx](file:///workspace/investring-l55t60yr/frontend/src/components/shared/ProductsContent.tsx)，默认 `created` 排序，收益排序由用户主动切换。
10. CLI：[ir_cli/commands/products.py](file:///workspace/investring-l55t60yr/ir-cli/ir_cli/commands/products.py) 中 grep 不到 `sort/return_period/include_metrics`，**CLI 未暴露收益排序**；响应字段无变化 → `backend/openapi.json` 与 CLI 契约均无需变更。
11. 文档锚点：[docs/rules/rule-product.md](file:///workspace/investring-l55t60yr/docs/rules/rule-product.md#L31) L31 是 #1077 完整口径长段落；[deploy-rollback.md](file:///workspace/investring-l55t60yr/docs/runbooks/deploy-rollback.md#L125-L140) L125–136 为迁移登记表（0032 在 L136），新增迁移必须登记；[backend/AGENTS.md](file:///workspace/investring-l55t60yr/backend/AGENTS.md#L95) L95 是 #1077 影响面测试命令行；`docs/runbooks/server-init.md` grep 不到环境变量清单（仅说明人工维护 `.env`，L69–86），**无需同步**。

### 0.2 不可破坏的现有守卫

- [test_products_read_snapshot_wiring.py](file:///workspace/investring-l55t60yr/backend/tests/integration/test_products_read_snapshot_wiring.py)：`test_real_get_db_wiring_income_sort_snapshot_and_default_path`（约 L266）断言收益排序下 `_consistent_read_session` spy 的 `calls == ["enter","exit"]`（L293），默认路径 `calls == []`（L305）；`begin_..._behavior_and_failures`（L129）断言 flagged 时调用恰为 `["commit","connection"]` 且 SQL 恰为 `SET TRANSACTION READ ONLY`（L156–157）；另有失败→500 用例（L308）。
- [test_product_market_summary_aggregated.py](file:///workspace/investring-l55t60yr/backend/tests/unit/test_product_market_summary_aggregated.py)：`_ExecuteRecorder`（L76–100）；L457–470 守 `_aggregated` 全程不得 commit/rollback/flush；L473–487 读失败不得伪装；大样本守卫 L490–563（`total_products=134, history_len=2500`，三种净值形态），`check()` 内 `1 <= len(recorder.statements) <= 3`（L531）、`sum(returned_rows) <= 10*len(population)`（L532），结果须与 legacy 逐值相等；L603–622 MySQL 方言 S2/S3 守卫 `statements==3`、`returned_rows==[1,3,3]`；L721 真实跨会话交错。
- [test_service_no_commit.py](file:///workspace/investring-l55t60yr/backend/tests/unit/test_service_no_commit.py#L520-L527)：AST 递归扫描 `backend/app/services/**/*.py`，**禁止 import/引用 fastapi/starlette `HTTPException`**；并对 sync 等服务显式禁 commit/rollback（允许 flush）。新缓存/版本模块必须遵守（不抛 web 异常、不 commit）。
- [db_isolation.py](file:///workspace/investring-l55t60yr/backend/tests/db_isolation.py#L168-L172)：测试启动强制 `DATABASE_URL` 归属、`SCHEDULER_ENABLED=false`、`SECRET_KEY` setdefault。**应在此同处 setdefault `PRODUCT_SUMMARY_CACHE_ENABLED=false`**，使全量既有测试默认走旧路径；缓存启用行为由新测试显式打开。
- 迁移纪律（backend/AGENTS.md §5）：新迁移必须可逆 downgrade 并过 CI MySQL 往返；新表字符集须过 `tests/unit/test_db_charset.py` 与 `app/constants/db_charset.py` 单一口径；写迁移前读 `backend/AGENTS.md` §1.4 数据模型切片。

---

## 1. 决策点 1：缓存位置 —— 推荐 service 层包装聚合结果

**推荐：在 `backend/app/services/` 新增缓存模块，缓存 `get_product_market_summaries_aggregated` 返回的整包纯 dict；在 [product_service.py L238](file:///workspace/investring-l55t60yr/backend/app/services/product_service.py#L238) 外包一层 `get_cached_product_summaries(db, items)`。router、`database.py` 零改动。**

理由：

1. **复用粒度最大、键空间最小**：摘要 dict 含全部窗口（`SUMMARY_INTERVAL_KEYS`，m*/y* 等），`return_period` 选择、`sort` 排序、`page/page_size` 切片、`include_metrics` 裁剪全部是下游 Python 操作。缓存"全量产品集合 × 数据版本"的摘要一次，同集合的任意排序/翻页/窗口/指标开关请求共享同一条目。
2. **不破坏 RR 只读快照接线**：缓存调用仍发生在 `get_db` 依赖构造的 `_consistent_read_session` 会话与 `SET TRANSACTION READ ONLY` 之后，版本读（主键 SELECT）、`query.count()`、`query.all()`、缓存命中返回都在同一 RR 事务内。wiring 守卫的 `enter/exit` 序列与 READ ONLY 断言天然不变。
3. **守住分层**：缓存模块只做 dict 存取与版本表 SELECT/UPDATE，不 import fastapi、不 commit；写失效以"版本号 +1"加入既有写事务，提交权仍在 router（写路由 commit 点：products.py L145/L180/L228/L250 等）或后台 job 自己的 session。
4. **不放进聚合函数内部**：若在 `get_product_market_summaries_aggregated` 内部先读版本/查缓存，版本 SELECT 会被 `_ExecuteRecorder` 计入 `recorder.statements`，直接打破 [`1 <= len(statements) <= 3`](file:///workspace/investring-l55t60yr/backend/tests/unit/test_product_market_summary_aggregated.py#L531) 与 `statements==3` 的 MySQL 守卫语义；缓存/版本是编排关注点，应放在调用侧包装器。

**备选 A：HTTP 响应层缓存（不推荐）。** 以完整 query string 为键缓存序列化后的 `PaginatedProductResponse`：

- 键爆炸且复用差：`page×page_size×sort×return_period×include_metrics×筛选组合` 笛卡尔积，而每页响应只含 ≤20 只产品的摘要，同一批摘要被重复缓存 N 份；
- 命中发生在端点/依赖之外会绕过 `get_db` 与 `begin_products_read_snapshot`，与 [wiring 守卫](file:///workspace/investring-l55t60yr/backend/tests/integration/test_products_read_snapshot_wiring.py#L266) 直接冲突（守卫要求收益排序请求必须出现 enter/exit 与 READ ONLY 接线），需要为缓存开豁免，削弱既有保护；
- 要处理 `Authorization`/`Vary`、响应序列化失效与多投资人数据边界（虽然产品目录当前共享，但端点整体需鉴权，HTTP 层缓存键必须考虑鉴权维度），收益小、风险大。

**备选 B：直接缓存 ORM `items`（不推荐）。** ORM 实例绑定 Session，跨请求/跨线程复用会触发 detached/懒加载与连接泄漏；只缓存聚合函数产出的纯 dict，ORM 对象仍由每请求自己的 session 加载（134 行产品元数据是廉价查询，不是瓶颈）。

**范围排除**：`created` 分支 `include_metrics=True` 走的是旧版 `get_product_market_summaries`，且只取当前页 ≤20 只，不存在 400 臂硬解析问题，**本期不纳入缓存**（最小必要变更；见开放问题 Q4）。

---

## 2. 决策点 2：缓存键维度

**推荐键（逻辑结构，非最终字节串）：**

```text
("product_summary", SCHEMA_VERSION:int, data_version:int, product_set:tuple[(code, market), ...])
```

- `SCHEMA_VERSION`：代码内常量（建议 `=1`）。摘要 dict 结构、窗口口径、basis 规则（#1077/#1078）或缓存装配方式发生不兼容变化时 +1，发布后旧条目自动不可达，无需手工清缓存。
- `data_version`：来自版本表 `app_cache_version` 命名空间 `product_summary` 的单调版本号（见决策点 3），在当前请求的只读事务内主键读取。
- `product_set`：**传入聚合函数的全部产品**（即收益排序分支 `query.all()` 的结果，排序/分页发生之前），规范化为 `tuple(sorted((p.code, p.market) for p in products))`。排序后构造，保证不同 ORM 返回顺序/不同筛选写法只要最终产品集合相同就共享条目；只取 `code/market` 两个标量，不持有 ORM 引用。

**显式不进键的维度及理由：**

| 维度 | 不进键的理由 |
| --- | --- |
| `sort`（return_desc/asc） | 排序是缓存命中之后的 Python 操作，摘要含全部窗口收益 |
| `return_period` | `interval_returns` 一次算全 `SUMMARY_INTERVAL_KEYS`，取哪个键是排序 key 函数的事 |
| `include_metrics` | 收益排序无论该开关都全量算摘要；开关只决定路由是否把摘要放进响应（L247） |
| `page` / `page_size` | 内存切片在排序后进行，同集合共享整包 |
| 筛选条件（关键词/分类/状态/平台等任何 query 参数） | 筛选只决定 `query.all()` 的产品集合；**集合本身入键**即完整表达筛选结果。同集合不同筛选参数共享是正确且有益的 |
| 投资人/用户 | 产品目录与行情是全局共享数据，摘要不含投资人持仓；端点鉴权不变，缓存位于鉴权之后的 service 层，不跨权限边界返回 |

**产品集合与起始日期如何参与：**

- 产品集合：以 `(code, market)` 对精确入键。市场迁移会产生新的 `(code, market)` 对（见 [product_service.py L560](file:///workspace/investring-l55t60yr/backend/app/services/product_service.py#L560)），集合变化自然产生新键。
- 起始日期：**不单独入键**。摘要的窗口起点（m1/y1/y3 等）由 [app/constants/return_periods.py](file:///workspace/investring-l55t60yr/backend/app/constants/return_periods.py) 的 `window_start` 与行情数据共同推导，全部历史行情是聚合输入；行情任何变更（含回溯/更正历史净值）都由 `data_version` 单调推进覆盖，而不是用 `MAX(price_date)`（理由见决策点 3）。若未来出现"按请求指定 as-of 日期"的摘要入口，再把 as-of 加入键命名空间（本期无此参数）。

**键体积与哈希（实现备注）**：134 对字符串的有序 tuple 约 KB 级，直接作为 `OrderedDict` 的键可调试性最好（日志可直接打印前若干对与长度）。若基准显示键内存/比较成本敏感，可在实现时改为 `sha256` 定长摘要 + 保留可读前缀，属实现细节，不影响契约。

---

## 3. 决策点 3：失效策略 —— 推荐「共享版本号 + 写事务内 bump + TTL 兜底」

### 3.1 主失效机制：`app_cache_version` 版本表 + Alembic 0033

新增极简表（模型 `AppCacheVersion`，表名 `app_cache_version`）：

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `namespace` | `String(64)` PK | 本期固定 `product_summary`；表设计允许未来其他读模型命名空间，但**本期只实现这一个消费方**（不提前抽象通用框架） |
| `version` | `BigInteger NOT NULL DEFAULT 0` | 单调递增 |
| `updated_at` | `DateTime` server_default `now()` / `onupdate=now()` | 仅排查用，不作为缓存判据 |

迁移 `0033_app_cache_version.py`：`down_revision = "0032"`；建表带 `_has_table`/inspector 幂等守卫（仿 [0032](file:///workspace/investring-l55t60yr/backend/alembic/versions/0032_price_record_covering_index.py#L28-L59) 风格，兼容 `create_all` 已建目标态与 MySQL DDL 部分成功）；字符集遵循 `app/constants/db_charset.py` 与 `test_db_charset.py` 要求（utf8mb4）；`upgrade()` 在建表后 `INSERT INTO app_cache_version(namespace, version) VALUES ('product_summary', 0)` 并以"行不存在才插"守卫幂等；`downgrade()` 直接 `DROP TABLE app_cache_version`（**无损**：该表只是缓存协调状态，删除后旧镜像按无缓存/或重建表运行；须在 deploy-rollback 迁移登记表注明）。CI 会对最新迁移做 MySQL downgrade/upgrade 往返。

版本访问函数（建议置于独立模块 `backend/app/services/read_model_version_service.py`，理由见 §4 文件清单）：

```python
SUMMARY_VERSION_NAMESPACE = "product_summary"

def get_version(db: Session, namespace: str = SUMMARY_VERSION_NAMESPACE) -> int:
    """主键 SELECT；行缺失返回 0。只读，不写库（GET 处于 READ ONLY 事务）。"""

def bump_version(db: Session, namespace: str = SUMMARY_VERSION_NAMESPACE) -> None:
    """UPDATE app_cache_version SET version = version + 1 WHERE namespace = :ns；
    行不存在时在当前写事务内 INSERT version=1（生产由 0033 预置行，此分支仅
    SQLite create_all 测试/漏迁移兜底）。只 flush/执行 SQL，绝不 db.commit()。"""
```

**读路径一致性论证（RR + READ ONLY）**：收益排序请求的事务由 [`_consistent_read_session`](file:///workspace/investring-l55t60yr/backend/app/database.py#L56-L76) 建为 MySQL `REPEATABLE READ` 并 `SET TRANSACTION READ ONLY`。InnoDB RR 下事务内第一次一致性读建立 read view，此后版本行 SELECT、`count()`、产品 `SELECT`、（未命中时）S1/S2/S3 全部读同一快照。版本行与价格/产品数据在**同一个写事务**内原子提交（见 3.2），因此：

- 旧事务的 read view 同时看到旧版本号 + 旧数据 → 命中旧缓存条目，摘要与快照一致；
- 提交后的新事务看到新版本号 + 新数据 → 新键必然 miss 并重算；
- 不会出现"新版本号 + 旧数据"或反向错配（两者同事务原子落盘）。

命中缓存时不执行任何价格聚合 SQL，但版本读与产品/count 查询仍在该 READ ONLY 事务内，wiring 行为不变。

### 3.2 bump 埋点（与业务写入同事务，不独立 commit）

1. **价格写入总闸**：在 [`_bulk_upsert_prices`](file:///workspace/investring-l55t60yr/backend/app/services/market_data_service.py#L1242-L1372) 实际执行写入之后、L1372 `return` 之前调用 `bump_version(db)`。空输入 L1263–1264 提前返回不 bump（无写入）。该函数不 commit，bump 的 UPDATE 加入调用方事务：
   - 07:00 定时同步、手动同步、后台 `_run_price_sync_job_impl` 各 session 的多次 commit（约 L1463/L1493/L1550/L1612…）按"每次 commit 原子携带该批价格写入 + 版本 +1"推进；部分失败时已提交批次已 bump，失败批次随回滚不 bump，与"部分成功"语义一致。
   - 实现时需确认"rows 非空但全部被 `_usable_nav` 过滤"的分支是否仍走到 L1372：若该分支不执行任何写 SQL，应与空输入同等视为无写入、不 bump（在函数内按"是否实际执行 upsert"决定埋点位置，而不是只看函数出口）。
2. **产品写入**：在 `product_service.create_product`（L568）、`update_product`（L681，**覆盖 L560 市场迁移复制 `PriceRecord` 与 `product_type` 虚拟/实体切换**）、`delete_product`（L883）三条成功路径 return 前各调一次 `bump_summary_version(db)`（service 不 commit，由 router 或调用方提交）。
   - 严格说 create/delete 改变的是产品集合（键本身会变），并非必须 bump；统一 bump 的价值是覆盖 `product_type` 变更（同 `(code, market)` 但摘要计算分支 virtual/non-virtual 不同，见 [L445–458](file:///workspace/investring-l55t60yr/backend/app/services/market_data_service.py#L445-L458)），且产品写低频、一次版本推进成本可忽略。选择"三个写入口统一 bump"换取无遗漏的简单性。
3. **快照任务不 bump**：07:30 快照生成不写 `price_record`/`product`，产品摘要口径与快照表无关，无需失效；避免无意义的全缓存键换代。

### 3.3 为什么不用 `MAX(price_date)` / `MAX(updated_at)` / 现有 meta 表

- **`MAX(price_date)` 不可靠**：回溯补录或更正历史净值不会改变最大日期；而摘要的全历史计数、端点与累计净值口径会变，脏缓存最长可存活到 TTL。
- **`MAX(updated_at)` 不可靠**：[`PriceRecord.updated_at`](file:///workspace/investring-l55t60yr/backend/app/models/price_record.py#L25) 的 `onupdate=func.now()` 是 **ORM 层**机制；生产写入走 `_bulk_upsert_prices` 的原生 ODKU `text()` executemany，且 ODKU 冲突更新列显式列举为 `unit_price/pre_close/pct_change/source/[accumulated_nav]`，不含 `updated_at`，故该列在同步路径不会刷新（仅 `created_at` server_default 与 ORM 路径有效）。
- **现有 meta/幂等表不挪用**：`idempotency_cache` 表服务请求幂等语义，生命周期与 schema 都不适合做读模型版本；仓库无通用 meta KV 表。新建一张 3 列小表比改造既有表风险低。

### 3.4 TTL 兜底（允许，且推荐保留）

- 默认 **`PRODUCT_SUMMARY_CACHE_TTL_SECONDS=300`**（5 分钟）。TTL 不是主一致性机制（主机制是版本号），而是**未知写入路径/DBA 直改/漏埋点/未来新增写入口忘记 bump** 的脏读上限兜底。
- 条目存 `(expires_at, data)`，时钟可注入（测试用 fake clock；生产用 `time.monotonic()`，不受系统时间回拨影响）。同版本下 TTL 到期会重算一次；版本变化则键立即不可达，不必等 TTL。
- 取值权衡：TTL 越长，漏埋点时脏窗越长；越短，兜底重算越频繁。300s 与前端 react-query 30s staleTime、典型盘中操作节奏匹配，且正常路径几乎只由版本驱动。该值做成配置，上线后按 stats 与实际脏读反馈调整。

### 3.5 进程重启行为

- 缓存纯进程内，重启/重新部署后为空，属**预期行为**；版本表在 MySQL 持久化，版本号不回退。
- 每个 uvicorn worker 重启后各自经历至多一次冷重建（134 只全量聚合，即现状 2.64s 量级），不做启动预热（避免启动时雪崩与 Tushare/DB 压力；懒加载）。
- 可选：在 deploy-rollback runbook 增加"部署后用带鉴权的 `curl` 请求一次 `sort=return_desc` 预热"步骤（开放问题 Q8），不纳入自动化。

---

## 4. 决策点 4：多 worker —— 进程内缓存可接受，正确性靠共享版本号

**推荐：不引入 Redis 或任何新中间件；每 worker 一个进程内 LRU 单例，MySQL 版本表做跨进程一致性锚点。**

- 已核实生产形态：单容器、`uvicorn --workers 2`（[Dockerfile L101](file:///workspace/investring-l55t60yr/backend/Dockerfile#L101)），compose 单 backend 容器、2G 内存上限。进程内缓存每 worker 一份，全量 128 条上限时两 worker 合计估算 ≤约 128MB（见决策点 6），在 2G 限额内安全。
- **正确性不依赖跨进程失效投递**：worker A 执行 07:00 同步并 bump 版本（共享 MySQL）；worker B 内存里的旧条目仍在，但它下一次请求读到的是新版本号 → 键不同 → 自动 miss 重建。无需 pub/sub、无需 Redis。
- 代价：同一版本在每个 worker 各缓存一份（最多 2 份副本）、每次版本推进后每 worker 各冷重建一次（最多 2 次）。以 134 只产品、每日 1–2 次数据变更频率，成本可忽略。
- 若未来水平扩容为多容器/更多 worker：本方案**正确性仍成立**（版本表共享），但冷重建次数与内存副本随进程数线性增长，且进程内 LRU 命中率下降；届时再评估 Redis/共享缓存，本期不提前引入（仓库无 Redis 运维栈，新增中间件超出最小变更与维护者授权范围）。

---

## 5. 决策点 5：只读一致快照与守卫测试

**推荐：不改 `database.py`、不改 router 的快照接线；缓存只替换 L238 的重聚合调用。**

- 收益排序请求仍由 [`get_db` → `_consistent_read_session`](file:///workspace/investring-l55t60yr/backend/app/database.py#L86-L95) 包成 RR + `SET TRANSACTION READ ONLY`；[products.py L59–60](file:///workspace/investring-l55t60yr/backend/app/routers/products.py#L59-L60) 原样调用 `begin_products_read_snapshot`。
- 缓存模块与版本函数：GET 路径只允许 `SELECT`（版本读）与内存操作；**任何情况下不在 GET 路径 commit/rollback/flush 业务事务**（`bump_version` 只被写路径调用；其内部为兜底 INSERT 可执行 SQL/flush，但读路径绝不调用它）。
- 命中时：版本主键 SELECT（1 条）+ 路由既有的 `count()` 与产品 `query.all()`（廉价、134 行产品元数据）+ 0 条价格聚合 SQL；未命中时额外执行原 S1/S2/S3（仍满足 `_aggregated` 内部 ≤3 条守卫，因为版本读在包装器、不在聚合函数内）。

**需要新增/调整的测试：**

1. **wiring 启用变体（新增，放集成测试文件或扩展 wiring 文件）**：在 `PRODUCT_SUMMARY_CACHE_ENABLED=true` 下复用 `wired_app` 自包含模式（tmp sqlite + monkeypatch `database.engine/SessionLocal`，[L197–239](file:///workspace/investring-l55t60yr/backend/tests/integration/test_products_read_snapshot_wiring.py#L197-L239)）：
   - 连续两次 `GET /api/products?sort=return_desc...`，断言 `_consistent_read_session` 的 enter/exit 仍**每次恰好 `["enter","exit"]`**，`SET TRANSACTION READ ONLY` 仍执行（SQL 与次数不变）；
   - 第二次请求命中缓存（stats `hits>=1`、聚合 recorder 中价格表 SQL 为 0），但快照接线 spy 与首次完全一致；
   - 缓存命中路径不得出现 commit/rollback（可用 recorder/spy 守 `db.commit` 仅在 `begin_products_read_snapshot` 既有那次）。
2. **既有 wiring 测试零修改通过**：由 `db_isolation.py` 默认 `PRODUCT_SUMMARY_CACHE_ENABLED=false` 保证走旧路径，`calls == ["enter","exit"]`/`[]` 断言不受影响。
3. **缓存开/关响应 parity**：同一数据集，enabled 与 disabled 两次请求的 JSON（含排序、分页、`market_summary` 全字段、null 原因码）逐字段相等；用既有大样本三种净值形态做参数化。
4. **跨会话交错**：参考 `test_product_market_summary_aggregated.py` L721，新增"会话 A 填充缓存 → 会话 B 同版本命中/版本 bump 后 miss"的集成用例，证明不依赖同一 Session。

---

## 6. 决策点 6：内存、并发、命中率

### 6.1 单条大小与上限（估算，实施时实测校准，不得把估算当实测）

- 一条缓存条目 = **一个产品集合的整包摘要**（当前全量 134 只）。每只产品的摘要含 1 个外层 dict（约 8 键）、`interval_returns` 与 `return_reasons` 两个 n 键 dict（n = `SUMMARY_INTERVAL_KEYS` 数量，约 6–8）、若干 float/date/字符串；reason/basis 多为共享常量引用。粗估每只约 1.5–3KB，**单条目（134 只）约 0.2–0.5MB**（含键 tuple 约 KB 级）。
- `PRODUCT_SUMMARY_CACHE_MAX_ENTRIES=128`：每 worker 缓存上限约 **25–64MB**（按 0.2–0.5MB/条），两 worker ≤约 128MB；对 compose 的 2G mem limit 与 512M reservation 均安全。LRU 淘汰最久未访问条目，超限时先淘汰再插入。
- 实施 PR 必须用 `sys.getsizeof` 递归统计 + 压测后 RSS 增量给出**实测单条大小**，若显著超出 0.5MB 则按实测重设 max_entries（配置即可调，无需改代码）。

### 6.2 线程安全与防击穿

- uvicorn 2 worker 内每进程并发处理请求（线程池/事件循环中同步 SQLAlchemy 调用走 anyio worker thread），缓存必须线程安全：
  - 仅用标准库 `collections.OrderedDict` + `threading`（**不新增依赖**，requirements 无 cachetools）。
  - 一把全局 `Lock` 只保护 LRU 元数据操作（get/put/淘汰/统计），**锁内不得执行 loader 的 DB 查询**。
  - **同键 single-flight**：按键的锁/事件注册表保证同一 key 并发 miss 时只有一个线程执行 S1/S2/S3，其余线程等待后读缓存，防止缓存失效瞬间击穿到 RDS（400 臂硬解析尤其昂贵）。推荐"每键一把 `threading.Lock` + 锁注册表（全局 meta-lock 护注册表）"的简单形态：等待者在键锁上串行，leader 查 double-check 后加载、写缓存；不同键仍可并行。键锁数量随键空间增长，而键空间受 max_entries 与筛选组合数约束；实现时在释放路径回收无等待者的键锁。
  - loader 抛异常：**不缓存异常/空半成品**，清除 inflight 状态并原样抛出（由既有全局异常处理与 `report_unexpected` 链路处理，缓存模块不吞异常、不转 HTTPException）；等待者被唤醒后 double-check 无条目，自行成为新 leader 重试一次。
- 存纯 dict/标量/date/tuple（不可变或自包含），**不存 ORM/Session/Connection**；`get_or_load` 返回时做 `copy.deepcopy`，防止调用方（如 `items.sort` 之外的误写、序列化器）污染缓存。134 只小 dict 的 deepcopy 预估亚毫秒级，纳入基准；若实测不可忽略，再评估"约定只读 + 测试守不变量"替代，但默认安全优先。

### 6.3 命中率预期（不承诺高命中，上线后用 stats 实测）

- 必须吸取"请求高度唯一时缓存可能近乎无命中"的教训：真实命中率取决于筛选/排序/分页组合分布，**spec 不预设命中率数字**。
- 有利因素：①前端 react-query 已有 30s `staleTime` + `keepPreviousData`，翻页/切换排序在 30s 内多数不发到后端；②收益排序是用户主动切换的重交互，典型会话会连续翻页/切换 return_period，这些请求共享同一"全量集合 × 版本"条目；③默认无筛选的全量集合是稳定热点。
- 不确定因素：关键词/分类筛选组合可能产生大量只访问一次的集合键；这些条目由 TTL+LRU 自然回收，不影响热点。
- 缓存模块维护进程内计数器 `hits/misses/evictions/load_errors` 与 `load_seconds` 直方图（简单累计 count/total/max 即可，**本期不引 prometheus**），并以 DEBUG 级记录键维度摘要、INFO/WARNING 记录 bump/加载失败；上线后通过日志/可选管理脚本采样评估真实命中率，再决定是否需要 stats 端点或调参（开放问题 Q5）。

---

## 7. 决策点 7：配置、开关与文档同步

### 7.1 新增配置项（[config.py `Settings`](file:///workspace/investring-l55t60yr/backend/app/config.py#L8-L49)）

| 配置字段（snake_case） | 环境变量 | 类型/默认 | 说明 |
| --- | --- | --- | --- |
| `product_summary_cache_enabled` | `PRODUCT_SUMMARY_CACHE_ENABLED` | bool `True` | 总开关。False 时包装器**完全旁路**：不读版本表、不查缓存、不 deepcopy，直接调用 `get_product_market_summaries_aggregated`，调用栈/SQL/事务与当前生产逐字一致 |
| `product_summary_cache_ttl_seconds` | `PRODUCT_SUMMARY_CACHE_TTL_SECONDS` | int `300` | 条目 TTL 兜底秒数；`0` 可作为测试/应急"仅版本失效、立即过期"的边界（实现时明确 `<=0` 的语义为不缓存或立即过期，二选一并测试） |
| `product_summary_cache_max_entries` | `PRODUCT_SUMMARY_CACHE_MAX_ENTRIES` | int `128` | 每 worker LRU 条目上限；启动时读入，运行期不改（改后重启生效） |

bool 解析沿用 pydantic-settings 既有行为（`true/1/yes` 等）。`get_settings()` 的 `@lru_cache` 不变；测试通过 `monkeypatch.setattr` 缓存模块的 provider 或 `get_settings.cache_clear()` + 环境变量构造隔离实例，避免污染其他用例。

### 7.2 `.env.example`

在 [backend/.env.example](file:///workspace/investring-l55t60yr/backend/.env.example) 按现有中文注释风格新增一个"产品列表收益排序缓存（#1077 后续）"小块，列三项、默认值与"应急可设 `..._ENABLED=false`"说明。**compose 用 `env_file: .env` 注入，改 `.env` 后必须 `docker compose up -d backend` 重建容器才生效（`restart` 不重新读 env_file 注入）**——写入 runbook。

### 7.3 文档同步清单

1. [docs/rules/rule-product.md L31](file:///workspace/investring-l55t60yr/docs/rules/rule-product.md#L31) #1077 长段落末尾补充：收益排序摘要经 service 层结果缓存、键维度（产品集合+版本+schema）、版本表与 bump 时点、TTL/开关、"缓存只替代聚合执行，不改变排序/分页/窗口口径与响应字段"。业务口径（排序 null 末尾、basis、≤3 SQL 等）原文不删改。
2. [backend/AGENTS.md L95](file:///workspace/investring-l55t60yr/backend/AGENTS.md#L95) 影响面表 #1077 行的测试命令追加：`tests/unit/test_product_summary_cache.py tests/integration/test_products_summary_cache.py tests/unit/test_migration_0033.py`（版本服务若独立单测文件一并加入）。
3. [docs/runbooks/deploy-rollback.md](file:///workspace/investring-l55t60yr/docs/runbooks/deploy-rollback.md#L125-L140)：迁移登记表 0032 后加 0033 行（新表 `app_cache_version`，无损 drop）；回滚章节增加"缓存应急关闭：`.env` 设 `PRODUCT_SUMMARY_CACHE_ENABLED=false` → `docker compose up -d backend` 重建；0033 表保留对旧镜像无害；彻底回退代码后 downgrade 0033（drop 表，无损）"。
4. `docs/runbooks/server-init.md`：已核实不枚举环境变量（仅述人工维护 `.env`），**不改**。
5. **不改**：`backend/openapi.json`、CLI 手册/契约（响应形状与端点不变；CLI 无该排序入口）、前端代码、nginx/compose/Dockerfile（无新端口/服务/依赖）。
6. 按 [AI 文档规范](file:///workspace/investring-l55t60yr/docs/reference/documentation.md) 提交前跑 `scripts/check_context_docs.py` 相关检查；本 spec 文件本身是方案交付件，**是否/如何并入 issue 正文或 docs/ 由维护者决定**（本轮不擅自移动、不建 docs 提交）。

---

## 8. 决策点 8：测试与验收

### 8.1 新增测试文件与用例清单

**A. `backend/tests/unit/test_product_summary_cache.py`（纯进程内，SQLite 不需要）**

- 键构造：同集合不同输入顺序 → 同键；任一 `(code, market)` 不同/版本不同/schema 版本不同 → 不同键；键不含 sort/page 等参数（通过包装器层面验证共享）。
- hit/miss：首次 `get_or_load` 调 loader 一次并记 miss；二次命中不再调 loader、记 hit；返回值与存入值相等且为深拷贝（修改返回嵌套 dict/date 不污染后续命中）。
- TTL：注入 fake clock，未到期命中、到期后 miss 重算。
- LRU：`max_entries=N` 时插入 N+1 个键，最久未用被淘汰（`evictions` 计数），热点键不被淘汰。
- 开关旁路：`enabled=False` 时包装器每次直调 loader、不产生缓存条目、不读版本（可用 spy 断言版本函数零调用）。
- 并发 single-flight：N 线程（建议 16/32）同键 + Barrier 同时进入，loader 恰执行 1 次、所有线程拿到等值结果；不同键可并行（loader 调用次数=键数）。
- 异常路径：loader 抛 `ValueError`/自定义领域异常时原样传播、不缓存、inflight 释放（后续调用可再次进入 loader 并成功）、等待线程不挂死。
- stats：hits/misses/evictions/load_errors/load 耗时累计正确；`clear()` 后计数与条目复位语义明确。
- 分层守卫自动覆盖：新文件位于 `app/services/`，`test_service_no_commit.py` 的 AST 扫描会检查其不得 import fastapi/starlette `HTTPException`；测试本身遵循 service 不 commit（版本 bump 用例在集成层）。

**B. `backend/tests/integration/test_products_summary_cache.py`（function 级 `client`/`admin_headers` + `seed_base`，SQLite 与 MySQL 双跑）**

1. API 命中与 parity：`sort=return_desc&return_period=y1&include_metrics=true` 首次 200、二次 200；stats 二次命中；两次 JSON 完全一致；与 disabled 模式响应逐字段相等（含 null reason/basis、日期序列化）。
2. 维度共享：一次预热后，连续请求不同 `page/page_size`、`sort=return_asc`、`return_period=m3/y3/...`、`include_metrics=false`，均命中**同一缓存条目**（stats misses 不增），且各自响应正确：排序方向、null 末尾、平手次序、分页切片、`include_metrics=false` 无 `market_summary` 键，全部与 disabled 基线一致。
3. 筛选键区分：不同筛选（如关键词/分类）产生不同产品集合 → 各自 miss；构造"不同筛选参数但命中同一产品集合"的用例（如等价条件）断言共享；筛选结果为空时走空集合键（聚合函数 L459–460 提前返回空 summaries 的分支也要缓存/不报错）。
4. 版本失效（写路径）：
   - 直接调 `bump_version(db)` + `db.commit()` 模拟版本推进 → 下次请求 miss 重算、再下次命中；
   - 经 API 创建/更新/删除产品（用现有 `admin_headers` 与产品工厂）后断言 `app_cache_version.version` 推进且随后请求 miss；更新产品 `product_type`（虚拟↔实体）后摘要口径正确切换；
   - 调 `_bulk_upsert_prices`（SQLite 走 ORM fallback 公共返回路径）+ commit 后版本推进、缓存失效；空 rows 调用版本不变。
5. 快照守卫启用变体：见决策点 5.1（可放本文件，复用 wiring 自包含 fixture，避免改动既有守卫文件）。
6. 两 worker 模拟：实例化**两个独立 `ProductSummaryCache`**（模拟两进程）共享同一数据库版本表：A 请求填充 A 缓存；B 首次仍 miss（进程内不共享）并填充；`bump_version` 提交后，A、B 后续请求都因版本号变化而 miss 重建——证明跨 worker 正确性不依赖内存共享。
7. TTL 集成：`ttl_seconds=0`/fake 过期下，同版本也会重算；版本号未变但 TTL 到期的刷新结果与旧值一致。
8. 关闭开关：`monkeypatch` 关闭后，每次请求都执行聚合（recorder 计数恢复）、响应与开启一致；且**不查询 `app_cache_version`**（可通过 query 事件计数或 drop 表后关闭模式仍正常来证明——关闭模式不应依赖新表存在，这是回滚安全性的关键测试）。

**C. `backend/tests/unit/test_migration_0033.py`（新增，仿 `test_migration_0032.py` 形态）**

- upgrade 建表 + 预置 `product_summary=0` 行；重复 upgrade/幂等守卫不报错；downgrade drop 表后可重新 upgrade；MySQL 方言下字符集/表结构符合 `test_db_charset.py`；CI 自动做 downgrade/upgrade 往返。

**D. 既有守卫不受影响的论证与必跑子集**

- 缓存包装在 `_aggregated` **外层**：直接测 `_aggregated` 的 `test_product_market_summary_aggregated.py` 不经过包装器，`≤3 条 SQL / ≤10N 返回行 / 无 commit` 断言原样成立；`db_isolation.py` 默认关缓存后，经 `get_product_page` 的既有集成测试也不读版本表、不多 SQL。
- 必跑（实现 PR 至少执行）：

```bash
cd backend
pytest tests/unit/test_product_summary_cache.py \
       tests/integration/test_products_summary_cache.py \
       tests/unit/test_migration_0033.py \
       tests/unit/test_product_market_summary.py \
       tests/unit/test_product_market_summary_aggregated.py \
       tests/integration/test_products_list_filters.py \
       tests/integration/test_products_read_snapshot_wiring.py \
       tests/unit/test_migration_0032.py \
       tests/unit/test_service_no_commit.py \
       tests/unit/test_db_charset.py -q
```

  并按 backend/AGENTS.md §2 跑全量 `pytest tests -q`（CI 另有 SQLite + MySQL 双跑）；仓库根 `.venv/bin/python scripts/verify.py plan --base origin/main` 核对影响面，`run contract` 核对契约无漂移（预期 openapi 不变）。

### 8.2 可复现的性能验证与验收阈值

**环境要求**：必须在 **MySQL 8.4**（与生产同大版本；SQLite 复现不了 400 臂硬解析）+ 134 只产品 × 每只约 2500 个交易日净值（可复用 `test_product_market_summary_aggregated.py` 大样本的数据构造逻辑做 seed 脚本）的数据集上测量；预发 RDS 规格应与生产同规格或明确记录规格差异。数据量/臂数与生产实测口径对齐（约 400 臂）。

**工具（建议随实现 PR 新增 `backend/scripts/bench_product_sort_cache.py`，位于 `scripts/` 不受 app 覆盖率门禁约束）**：提供两层测量——

1. **服务/SQL 层（可重复冷场景）**：脚本直连 DB、构造 session 与 134 只全量产品，循环 N≥30：
   - hot：同一 `ProductSummaryCache` 连续调用 `get_cached_product_summaries`，计时并统计缓存 hits、聚合 SQL 条数（断言命中时价格聚合 SQL=0）；
   - cold：每轮 `cache.clear()` 并 `bump_version + commit`（或每轮新建缓存实例）后调用，模拟冷重建；记录 S1/S2/S3 与总耗时分布。
2. **HTTP 端到端层**：对运行中的 uvicorn（建议 `--workers 2`，与 Dockerfile 一致）用 httpx + 登录态调用 `GET /api/products?sort=return_desc&return_period=y1&page=1&page_size=20&include_metrics=true`：
   - hot：预热 1 次后连续 ≥30 次（建议 100 次更稳），输出 P50/P95/P99；
   - cold：重启进程后测首请求，重复 ≥10 轮（或每轮重建缓存+推进版本的受控方式）取分布；
   - 同时用 MySQL 慢查询/`performance_schema` 或 general log 佐证：hot 期间无 S2/S3 形态 SQL，cold 期间出现且仅出现未命中时的 ≤3 条聚合 SELECT + 1 条版本主键读。

**验收阈值（以下是建议的验收标准，不是已测结果；实测值必须在预发采集后回填 PR/spec，禁止编造）**：

| 场景 | 建议阈值 | 说明 |
| --- | --- | --- |
| 热缓存端到端 P50 | **≤ 100ms** | 含同 VPC/本机 HTTP、鉴权、count、134 行产品查询、序列化；命中时无聚合 SQL |
| 热缓存端到端 P95 | **≤ 200ms** | 同上，≥30（建议 100）样本 |
| 冷缓存 P50 | **不劣于现状基线 2.64s**，建议留 10% 非回归带 **≤ 2.9s** | 冷路径仍含 400 臂硬解析，本方案不优化它；冷启动每 worker 仅一次。若预发同规格实测基线与 2.64s 有出入，以实测基线 +10% 为准并回填 |
| 未命中聚合 SQL | `_aggregated` 内仍 **≤3 条**、返回行 **≤10N** | 现有守卫；版本读是包装器层额外 1 条主键 SELECT，不计入该守卫 |
| 命中聚合 SQL | 价格聚合 SQL **0 条**；每请求仅新增 1 条版本主键 SELECT | 用 recorder/general log 断言 |
| 内存 | 128 条目压满后单 worker RSS 增量 **≤ 按实测单条×128 + 20%**；上限不超过约 64MB/worker | 实测单条大小后收紧；两 worker 合计远低于 2G 限制 |
| 正确性 | 缓存开/关响应逐字段一致；全部新增与既有测试在 SQLite + MySQL 双跑通过 | CI 双 job |

若热缓存 P95 超阈值，优先排查 deepcopy、版本 SELECT 与 `query.all()`/`count()`、鉴权依赖与 RTT（跨 VPC），不得通过删减一致性校验或缩小缓存范围来"凑数"；排查结论回填 PR。

---

## 9. 决策点 9：风险与回滚

| 风险 | 说明与缓解 |
| --- | --- |
| 脏读窗口（漏 bump / DBA 直改 / 未来新写路径） | 版本号覆盖全部已知产品+行情写入口；TTL 300s 兜底把未知漏失效的脏窗限制在 5 分钟内；runbook 注明"DBA 直接改 `price_record`/`product` 后，执行 `UPDATE app_cache_version SET version=version+1 WHERE namespace='product_summary';` 或重启后端"。缓存只影响列表收益排序展示，不影响账务/快照/交易等任何写路径与权威数据。 |
| 同步部分失败 | bump 与价格写入同事务原子提交：成功提交的批次版本推进、缓存失效；失败回滚的批次不 bump、不产生"新版本+旧数据"；loader 异常不缓存，下次请求重试，行为与现状失败语义一致。 |
| 缓存击穿/并发 | 同键 single-flight，版本推进后瞬间同集合只放一个聚合查询到 RDS；TTL 到期同理。 |
| 内存增长 | 条目数硬上限 128/worker + TTL + LRU；不存 ORM/大结果集/连接；键与条目均有界。 |
| 跨线程/Session 误用 | 只缓存纯 dict/标量；取出处 deepcopy；禁止缓存 ORM 实例；代码评审与单测守此边界。 |
| GET 只读事务被破坏 | 版本读在 GET 仅 SELECT；bump 只在写 service；缓存模块不 commit；wiring 启用变体测试守 `SET TRANSACTION READ ONLY` 与 enter/exit。 |
| 迁移风险 | 0033 仅建 3 列小表 + 插 1 行，MySQL 瞬时元数据操作，不锁业务表、不搬数据；downgrade 无损 drop；生产执行仍走 `bootstrap prepare --expect-state <fingerprint>` 既有授权流程（部署 runbook §4.3）。 |
| 开关关闭不等于回滚代码 | `PRODUCT_SUMMARY_CACHE_ENABLED=false` 后包装器完全旁路（不读版本表），行为与 `756d744` 完全一致；配置改后需 `docker compose up -d backend` 重建容器。 |
| **回滚步骤（推荐顺序）** | ① 应急：改 `.env` 设 `PRODUCT_SUMMARY_CACHE_ENABLED=false` → `docker compose up -d backend`（秒级、无需回退镜像/迁移）；② 代码回退：按 deploy-rollback 回退到 `756d744` 对应镜像/release；0033 表保留对旧镜像无害（旧代码不读它）；③ 如需彻底清除：回退代码后 `alembic downgrade -1`（0033 downgrade 仅 drop `app_cache_version`，无损；按 runbook 登记与授权）。 |

---

## 10. 改动文件清单与要点（实施轮执行）

### 10.1 新增文件

| 文件 | 要点 |
| --- | --- |
| `backend/app/services/read_model_version_service.py` | 版本表读写：`SUMMARY_VERSION_NAMESPACE`、`get_version(db, namespace=...) -> int`（只读 SELECT，缺行返回 0）、`bump_version(db, namespace=...) -> None`（原子 `version=version+1`，缺行 INSERT 兜底；**不 import fastapi、不 commit**）。独立成模块以避免 `market_data_service → 缓存编排 → market_data_service` 的循环依赖。 |
| `backend/app/services/product_summary_cache.py` | ①`SCHEMA_VERSION=1`；②`build_summary_cache_key(version, products)`；③`ProductSummaryCache`（OrderedDict+Lock、TTL 可注入时钟、每键 single-flight、LRU、deepcopy、stats）；④进程单例 `get_summary_cache()`/`reset_summary_cache()`（从 settings 读配置）；⑤编排入口 `get_cached_product_summaries(db, products, *, cache=None, loader=None)`：读 settings，disabled 直接调默认 loader（函数内局部 import `get_product_market_summaries_aggregated`，避免循环导入）；enabled 则 `get_version` → 构键 → `get_or_load`。**不 commit、不抛 HTTPException**。 |
| `backend/app/models/app_cache_version.py` | `AppCacheVersion` 模型（`__tablename__="app_cache_version"`，三列见 §3.1；字符集遵循 db_charset 钩子约定）。 |
| `backend/alembic/versions/0033_app_cache_version.py` | `revision="0033"`, `down_revision="0032"`；幂等建表（inspector 守卫）+ 幂等预置 namespace 行；utf8mb4；downgrade drop 表（无损、幂等）；文件 docstring 写明用途与可逆性，风格对齐 0032。 |
| `backend/tests/unit/test_product_summary_cache.py` | §8.1-A 全部纯单测。 |
| `backend/tests/integration/test_products_summary_cache.py` | §8.1-B 全部 API/DB 集成测试（含 wiring 启用变体、双缓存实例模拟两 worker）。 |
| `backend/tests/unit/test_migration_0033.py` | §8.1-C 迁移往返/幂等/字符集。 |
| `backend/scripts/bench_product_sort_cache.py`（可选但建议） | §8.2 可复现基准：134×2500 数据 seed 指导 + 服务层 cold/hot 计时 + 可选 HTTP 模式；脚本只依赖标准库/httpx 与 app 可导入模块，输出 P50/P95。 |

### 10.2 修改文件

| 文件 | 改动要点 |
| --- | --- |
| [backend/app/config.py](file:///workspace/investring-l55t60yr/backend/app/config.py) | `Settings` 增加 `product_summary_cache_enabled: bool = True`、`product_summary_cache_ttl_seconds: int = 300`、`product_summary_cache_max_entries: int = 128`（含中文注释）。 |
| [backend/.env.example](file:///workspace/investring-l55t60yr/backend/.env.example) | 按现有注释风格增加三项示例与应急关闭说明。 |
| [backend/app/models/__init__.py](file:///workspace/investring-l55t60yr/backend/app/models/__init__.py) | `from app.models.app_cache_version import AppCacheVersion` 并加入 `__all__`（保证 `create_all` 与 metadata/字符集守卫纳管）。 |
| [backend/app/services/product_service.py](file:///workspace/investring-l55t60yr/backend/app/services/product_service.py#L222-L247) | ①L238 改为 `summaries = get_cached_product_summaries(db, items)`（其余排序/分页/L247 返回逻辑不动）；②`create_product`（L568）/`update_product`（L681，含 L560 市场迁移）/`delete_product`（L883）成功路径 return 前各加 `bump_summary_version(db)`（局部 import 防循环；不改变函数返回值与 commit 边界）。 |
| [backend/app/services/market_data_service.py](file:///workspace/investring-l55t60yr/backend/app/services/market_data_service.py#L1242-L1372) | 仅在 `_bulk_upsert_prices` **实际执行写 SQL 后的成功返回路径**（L1372 前；全 skip/空 rows 不写分支不 bump）加 `bump_version(db)`；不改 SQL 文本、列清单、返回值与重试逻辑。 |
| [backend/tests/db_isolation.py](file:///workspace/investring-l55t60yr/backend/tests/db_isolation.py#L168-L172) | 在 app 导入前的环境强制区 `os.environ.setdefault("PRODUCT_SUMMARY_CACHE_ENABLED", "false")`，保证既有测试默认旧路径。 |
| [backend/AGENTS.md](file:///workspace/investring-l55t60yr/backend/AGENTS.md#L95) | §2 影响面表 #1077 行追加三个新测试文件（命令行可直接复制）。 |
| [docs/rules/rule-product.md](file:///workspace/investring-l55t60yr/docs/rules/rule-product.md#L31) | L31 #1077 口径段补充缓存层说明（键/版本/失效/开关/口径不变）。 |
| [docs/runbooks/deploy-rollback.md](file:///workspace/investring-l55t60yr/docs/runbooks/deploy-rollback.md#L125-L140) | 迁移登记表加 0033；回滚章节加开关关闭+重建容器步骤与 0033 无损 downgrade 说明；如 runbook 有环境变量/配置清单则同步三项（已核实 server-init 无清单）。 |

**明确不改**：`backend/app/routers/products.py`、`backend/app/database.py`、前端任何文件、`ir-cli/`、`backend/openapi.json`、`docker-compose.yml`、`backend/Dockerfile`、nginx 配置、requirements.txt（仅标准库）。

### 10.3 依赖顺序（建议实施 PR 内的提交/自测顺序）

1. 维护者确认开放问题（§11），尤其 0033 迁移与验收阈值。
2. 模型 + 0033 迁移 + `test_migration_0033.py`：先验证 up/down/幂等/字符集（MySQL 往返）。
3. `read_model_version_service.py` + 版本读写集成用例（缺行 0、bump 递增、不 commit 守卫）。
4. `product_summary_cache.py` + 纯单测（键/TTL/LRU/并发/异常/deepcopy/stats）。
5. 读路径接线（product_service L238）+ db_isolation 默认关 + 集成测试（先在测试内显式开启）+ parity/wiring/双实例。
6. 写路径 bump（market_data_service 总闸 + 产品三入口）+ 失效集成测试。
7. config.py / .env.example 三项配置与 provider 接线。
8. 文档三处（rule-product / backend AGENTS / deploy-rollback）。
9. 跑 §8.1-D 测试子集 + 全量 backend pytest + `scripts/verify.py plan/run contract`；在 MySQL 预发跑基准，回填实测 P50/P95 与单条内存，按结果调默认值或排查。

### 10.4 预估工作量

约 **2–3 人日**（不含维护者评审与预发环境等待）：

- 版本表 + 迁移 + 迁移测试：0.5d
- 缓存模块 + 纯单测：0.5d
- 读路径接线 + 集成测试（含 parity、wiring 变体、双 worker 模拟）：0.5–1d
- 写路径 bump 与失效测试：0.5d
- 配置/.env/文档 + 全量验证 + MySQL 基准与数据回填：0.5–1d

---

## 11. 待维护者确认的开放问题

1. **迁移授权**：是否接受新增 0033 与 `app_cache_version` 表（推荐接受，优于无迁移纯 TTL 方案——后者在 2 worker 下未执行写任务的 worker 只能等 TTL，存在最长 5 分钟跨 worker 脏窗）。生产执行仍按 `bootstrap prepare` 指纹流程，需维护者安排窗口（建小表，预期秒级）。
2. **验收阈值**：热缓存 P50≤100ms / P95≤200ms、冷 P50 不劣于 2.64s（建议带 +10% 非回归带 ≤2.9s）是否认可？预发 MySQL/RDS 是否与生产同规格？若不同，以同规格实测基线为准。
3. **默认参数**：TTL 300s、max_entries 128、默认 enabled=True（测试环境强制 False）是否认可？是否要求上线首日默认 `False`、灰度观察后再打开（两种策略均可，开关已具备；推荐直接 True + 应急关闭预案，因为有版本号与 TTL 双保险且响应 parity 有测试）。
4. **范围**：`created` 排序 + `include_metrics=true` 的旧版摘要路径（每页 ≤20 只，无 400 臂问题）本期确认**不纳入**？产品详情页/组合绩效的同窗口摘要是否复用本缓存（推荐不复用：装配与键口径不同，避免本期扩围；#1078 窗口常量已同源，未来可另开 issue）。
5. **可观测性**：本期 stats 仅进程内计数 + 日志、不新增 `/api/system` 端点与 Prometheus 依赖，是否认可？上线后由谁、用什么方式采样真实命中率（日志关键字或临时脚本），多久后据此评估参数/是否上共享缓存。
6. **部署形态假设**：确认生产在本方案生命周期内保持单容器 2 uvicorn worker（compose 已核实）；若近期计划多容器水平扩容，需要重新评估是否直接上 Redis/共享缓存（版本表方案正确性不受影响，仅命中率/副本成本变化）。
7. **预热**：是否把"发布后 curl 一次收益排序请求预热两 worker"写入 deploy-rollback 作为可选步骤？
8. **spec 载体**：本文件目前是工作区根的未跟踪交付件 `product-list-return-sort-cache-spec.md`（未 git add）。是否需要实施工程师将其要点回填 #1077（或新建 follow-up issue）正文、或移入 `docs/` 某处——按仓库规则，issue/PR 评论与正文回填需维护者明确授权，本轮未执行。

---

## 12. 调研边界声明

本轮仅执行只读操作（Read/Grep/Glob、`git log`/`git status` 只读核对）与写入本 spec 文件；**未修改任何代码或既有文档、未创建分支/提交/PR、未在 GitHub issue/PR 发表评论、未运行迁移或触碰数据库**。调研基准为 `756d744`，工作区除本 spec 外保持干净。文中生产性能数字（约 400 臂、EXPLAIN 0.94s/0.77s、P50 2.64s、134 只产品、134×2500 测试样本）来自任务背景与现有测试/代码；§8.2 的热/冷阈值是**建议验收标准**，新方案的实际性能数据须在实施/预发阶段实测采集，不以估算冒充结果。
