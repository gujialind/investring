# InvestRing 日志规范

> 「健全日志系统」总纲 issue #403 的规范正文：跨端用法、事务边界与必要实现约束统一在此维护，模块指南只保留摘要和入口。改日志相关代码前先读对应章节；文档维护遵循 [AI 文档规范](documentation.md)。

| 子项 | 范围 | 落地位置 |
| --- | --- | --- |
| A #404 | 运行日志基建（stdout 单行 JSON + request_id 贯通） | `backend/app/logging_config.py`、`context.py`、`request_context.py` |
| B #405 | 审计与系统错误日志落地（写入点 + 迁移 0013） | `backend/app/services/audit_service.py` |
| C #406 | 调度可观测性（任务执行记录 + 自动运行落库） | `backend/app/services/task_runner.py::run_task` |
| D #407 | 前端日志基建（logger + 错误边界 + console 护栏） | `frontend/src/lib/logger.ts`、`frontend/src/app/{error,global-error}.tsx` |

---

<a id="logging-runtime"></a>
## 1. 后端运行日志

**形态**：只写 stdout、单行 JSON；**不落文件**——轮转交给 docker `json-file` driver，
具体 `max-size` / `max-file` 以 [`docker-compose.yml`](../../docker-compose.yml) 与
[`docker-compose.override.yml`](../../docker-compose.override.yml) 的 `logging.options`
为准，本文不复制现值；修改时按实际部署入口核对，不要求文档与配置双写。配置入口
`backend/app/logging_config.py::setup_logging`，`main.py` 模块级调用、**幂等**（多入口
重复配置不得一行变两行）。

**固定字段**：`timestamp` / `level` / `logger` / `message`；`extra=` 传入的其他键原样进
JSON；异常折进 `exception` 字段（**不拼进 `message`**，否则换行会撕开单行 JSON）。

**级别口径**：`LOG_LEVEL` 优先；为空时如何由 `debug` 推导及支持的级别以
`backend/app/logging_config.py::resolve_log_level` 为准。选级别的唯一判据是「这条日志在
生产默认级别下要不要出现」：

| 级别 | 用在 | 反例 |
| --- | --- | --- |
| DEBUG | 单次请求/单条记录的中间态、SQL 详略 | 任务失败（那是 ERROR） |
| INFO | 生命周期节点：启动、任务完成一句摘要、登录成功 | 循环体内逐条（会淹没 stdout） |
| WARNING | 可自愈的异常路径、以及一次**业务拒绝**（口径见下方「业务拒绝（`BusinessError`）记 WARNING」） | 未预期异常（那要带堆栈记 ERROR） |
| ERROR | 需要人工介入：未预期异常、审计写失败、任务失败 | 用户输入非法 |

**业务拒绝（`BusinessError`）记 WARNING**——`main.py` 的全局 handler 是单点，带
`code` / `reason` / `method` / `path` / `status_code` 五个 `extra` 键。这条**刻意不加堆栈**
（拒绝是预期内结果，不是崩溃），量级由 code 维度控制：若某个 code 刷屏，说明前端校验
漏了而不是该降级日志。**业务代码不要自行再记一条**——handler 已覆盖所有 REST 入口，
重复记录会让同一拒绝出现两行、`request_id` 排查时误导。

未预期异常由同一个 `main.py` 的 `Exception` handler 记 ERROR（**带堆栈**），并同时落一条
`system_error_log`；`request_path` 在写入侧按列宽截断，完整 path 只在 stdout 行里。

**5xx 兜底必须有日志出口**（#553）：router 里「`except Exception` → 抛 `HTTPException(5xx)`」
的分支**到不了上面那个全局 handler**——`HTTPException` 由中间件链内侧的
`ExceptionHandlerMiddleware` 就地渲染，永远冒不到装着 `Exception` handler 的最外层，
原始异常类型与堆栈因此被丢掉（只剩响应体里 `str(e)` 一句，事后查不到为什么 500）。这类
分支必须自己留痕：抛之前调 `app/error_reporting.py::report_unexpected(e, operation=...)`
（一条 ERROR 带 `operation` / `method` / `path` + 落一条 `system_error_log`，
`error_type` 取**原始异常类名**；raise 与 rollback 仍归调用点）。**只给 catch-all 用**——
`BusinessError` / `ValueError` 这类预期内拒绝仍是 WARNING 口径（见上方「业务拒绝（`BusinessError`）记 WARNING」），刷成 ERROR 就是
噪音。守门：`backend/tests/unit/test_catchall_logging_guard.py`（AST 扫 `app/routers/**`，
块内无出口即判红并点名 `文件:行`；带下限棘轮与合成反例的自检，探针自身有判红能力）。

**采集侧须容忍非 JSON 行**：uvicorn 多 worker（生产）与 `--reload`（dev）下 **父进程
不 import 应用**，每次启停有少量明文启动行（行数随启动方式而异，不是 JSON 日志）。解析用 `jq -R 'fromjson? // empty'`。

**关联一次请求**：`RequestContextMiddleware` 给每请求分配 `request_id`（沿用入站
`X-Request-ID`，否则 uuid4 hex），回写同名响应头，并在 JSON 里带 `request_id`；actor /
client_ip 由 `get_current_user` 在认证成功后写入。排查时先按 `request_id` 串同一请求的
多条日志。**只记 path 不记 query**（查询串可能带凭据），`/health` 跳过。

**程序化启动必须传 `log_config=None`**（#417，uvicorn 会无条件重装 handler 并设 propagate=False，覆盖 import 应用时的 JSON 配置）；命令行形态（生产 Dockerfile CMD）先配日志、后 import 应用，无需处理。不用 `--log-config` 收编父进程，避免应用内与命令行双源。

### 初始化与上下文边界

- `main.py` 中 `setup_logging()` 必须早于建表与调度初始化的 import 期副作用，但晚于 engine 创建。SQL 详略只由 `echo=settings.debug` 控制；dictConfig 不钉 `sqlalchemy.engine` / `sqlalchemy.engine.Engine` 级别，**显式清掉 echo 自挂的明文 handler**，否则 SQL 双写、多行 DDL 撕行。`uvicorn.access` 关闭（中间件单点记录），uvicorn/error 冒泡 root。
- `extra=` 禁用 LogRecord 保留键 `message`，否则 KeyError。每条访问记录带 method/path/status_code/duration_ms；入站 request_id 先过正则白名单，防响应头注入。
- 上下文必须是**中间件派发前创建的可变对象 + 依赖改字段**，不能在同步依赖里 `var.set()`：FastAPI 将依赖与 endpoint 分别交 threadpool，anyio 每次 copy_context，依赖那份 set 不会传到 service。
- Starlette 的 Exception handler 在最外层 ServerErrorMiddleware；调用时中间件 finally 已解绑上下文，故 request_id/actor/client_ip 从 scope 的 `SCOPE_REQUEST_ID_KEY` / `SCOPE_ACTOR_KEY` / `SCOPE_CLIENT_IP_KEY` 取回（认证成功时暂存）。响应经原始 send，handler 自补 X-Request-ID；中间件没见 response.start，访问日志按 500 记。handler 后仍重抛，测试用 `TestClient(app, raise_server_exceptions=False)`。
- 异常落库经 `run_in_threadpool`，不阻塞 async handler；request_params 刻意不记。stdout 与传给 record_system_error 的 path 均保持完整，只有唯一写入侧按列宽截断（#422c）。

---

<a id="logging-audit"></a>
## 2. 审计日志（`audit_log`）与系统错误日志（`system_error_log`）

两者都只经 `audit_service.record_audit` / `record_system_error` 写入——**不要直接
`db.add(AuditLog(...))`**，否则拿不到 savepoint 隔离与失败响亮（写不进去时会记 stdout
ERROR 并落一条 `system_error_log`，绝不静默）。

**audit_log 的必埋范围**（高风险子集，非全量）：申赎、调仓、跨平台现金转移、份额变动
事件、快照 generate / recalculate / delete（含级联回退）、现金更新（`manual_market_value` 的 create/update/delete，创建/修改载荷 `new_value` 含提交时参照 `reference_cash`；`computed_value` 已退役 #976）、代理 API Key 创建/撤销（#797），
以及**产品数据源实际变更**（#880 单只 / #882 批量逐产品，`resource_type=product`、`action=update`，diff-only 记 old/new `data_source`；换源影响估值与分红检测，属高风险配置变更。批量不新增专用 action，逐产品行与单只同形；批量关联经 job 台账 `params["results"]` 的 old_source 清单，审计载荷不加 batch_job_id——audit_log 无 details 列，保持 diff-only 单一形状；批量后台执行体 actor 恒 SYSTEM）、
**分红方式配置写入**（#887，`resource_type=dividend_config`、`action=create/update/delete`，载荷键四元组 + old/new method + effective_from + source；default 提升替换记 update，配置驱动分红落地属高风险配置变更）、
**产品级非披露日取价例外写入**（#1198，`resource_type=nav_price_exception`、`action=create/confirm/reject/revoke`，载荷含 product_code / market / price_date / treatment / status / source / reason / source_ref，状态流转记 old/new；例外决定快照估值是否沿用最近已入库净值，属高风险配置变更；PR2 起候选自动发现同样埋 `create`，后台编排层无请求上下文时 actor 落 SYSTEM 哨兵）、
**管理员重置他人密码**（#893，`resource_type=investor`、`action=reset_password`，载荷不含密码；自助改密不埋）。
**批量产品分类实际变更**同样必埋（#942，`resource_type=product`、`action=update`，逐产品仅记录实际变化的五维 old/new；同值不记，actor 为当前请求用户，审计随整批分类事务提交或回滚，不沿用数据源后台任务的 SYSTEM / checkpoint 口径）。
成功预览只记访问日志，不产生业务审计或业务写入。
产品 / 平台 /
投资人 / 组合的**其余** CRUD 与任务手动触发**不埋**（YAGNI，需要时另开 issue）；产品创建不埋数据源审计（无旧值可比，创建结果在响应与同步明细可见）。

**action / resource_type 取值**以 `backend/app/constants/audit_actions.py` 为单一事实来源，
埋点禁止写字面量。`action` / `resource_type` / `investor_code` 等落库字段必须服从
[`audit_log` 模型](../../backend/app/models/audit_log.py)的列宽；具体宽度不在本文复制。
`backend/tests/unit/test_audit_service.py::TestConstantWidths` 校验常量与 `SYSTEM_ACTOR`
不超过既有宽度，新增/改宽字段时仍须对照模型，不能把该测试理解为全字段自动比对。

**actor 口径**：取请求上下文，**无请求上下文时落 `SYSTEM` 哨兵**——`investor_code` 是
NOT NULL 列，缺哨兵则后台路径（调度器、线程池）整条写不进去。认证请求额外记录 `credential_id` / `credential_label`（会话标签为空，Key 标签用于区分代理），访问日志与业务审计共用请求上下文；不以代理标签替代账户 actor。密码、Token、Key 明文及摘要不得写入日志或审计载荷。数据库引擎启用 `hide_parameters=True`（`backend/app/database.py`），调试 SQL 与 SQL 异常也不输出绑定参数，避免泄露凭证摘要和密码哈希。

**载荷口径**：diff-only（无变化则两侧皆 None，原样重提交不留痕）、`ensure_ascii=False`、
数值统一转 Decimal 再比（避免 `Decimal("1234.5600") != 1234.56` 恒真的假变更）。
副作用一律不另开记录。

读侧：`GET /api/system/logs/audit`（#976 起支持可选 `resource_type` / `resource_id` 过滤，供更新记录详情取单条历史；不传时行为不变）、`/error`，CLI `ir log audit` / `ir log error`。

### 事务与失败隔离

- 埋点在 service，REST/CLI 共用。`record_audit` 不 commit，审计随业务事务提交或回滚。写入使用 **Core INSERT + 连接级 savepoint**（`db.connection().begin_nested()`），不用 ORM add/flush：ORM flush 失败会把根因挂到 `SessionTransaction._rollback_exception`、令 session DEACTIVE，连接级回滚无法修复 ORM 状态（#419）。Core execute 失败不留该状态，连接级足够。
- 不把审计换成 session 级 savepoint；需要 ORM 状态复位的是失败后继续循环的 auto_confirm。`sync_transfer_group` / `_confirm_fund_level_event` 失败即 rollback/raise、不承诺继续，同样保留连接级。auto_confirm 的显式 session savepoint 与禁止 with 的原因见[后端事务说明](../../backend/AGENTS.md#backend-auto-confirm)。
- savepoint 前先 flush 调用方业务改动到外层，否则 ROLLBACK TO SAVEPOINT 会一并撤销它们而调用方收到成功；**flush 和建 savepoint 都在 try 内**，`sp = None` 哨兵（#422a），否则重算收尾埋点可能把承诺的 `200 + results[].errors` 变成 500。
- 审计失败不外抛：回滚 savepoint、stdout ERROR，再用独立 SessionLocal 写 `error_type=AuditWriteFailure` 的 system_error_log；后者自身 best-effort，失败只记 stdout。守护覆盖 flush、建 savepoint、Core INSERT、回滚四段（#422）；回滚失败另记带 exc_info 的 ERROR，文案须按结果分支，不能宣称业务事务不受影响。
- **`system_error_log` 的写入点有三类**，一律 best-effort 且走独立 session（业务事务不可信，写不进去只记 stdout，绝不掩盖原始异常）：① 审计写入失败；② **router 把未预期异常翻成 5xx 的兜底分支**（#553，统一入口 `app/error_reporting.py::report_unexpected`——那些分支抛的是 `HTTPException`，全局 handler 接不到，见[第 1 节](#logging-runtime)）；③ `main.py` 的全局未预期异常 handler。新加写入点走 `report_unexpected`，不要在各 router 里各写一套 `logger.error`。
- request_path 在唯一写入路径按 `backend/app/services/audit_service.py::SYSTEM_ERROR_PATH_MAX` 截断；该常量与 [`system_error_log` 模型](../../backend/app/models/system_error_log.py)的 `request_path` 列宽由测试保持一致，具体数值不在本文复制。完整值保留在 stdout，避免 MySQL 严格模式超宽丢整条记录。自由文本的 4 字节字符由全库 utf8mb4 解决（#427/#433），不采用写入侧转义清单；迁移兼容约束见[数据模型切片](../../backend/agents/data_model.md)。

### 载荷与去重边界

- `snapshot_recalc_job` / `data_source_switch_job`（#882）跨线程只传 request_id、不传 actor（共用线程池不复制 contextvars），后台审计恒为 SYSTEM，stdout 仍能关联请求。批量切换逐产品 checkpoint 提交（产品行 + 审计行 + job 计数/台账同一事务），台账写独立副本防 JSON 列共享引用漏 UPDATE。
- JSON 用 `default=str` 保存 Decimal/date，create 无 old_value、delete 无 new_value；副作用仅申赎确认的 cash_transfer_group 与交易创建的 transfer_group 折进 new_value，组合激活及确认配对腿镜像不另入载荷。
- 快照 generate 数值载荷用保标度字符串（#421）：ORM 构造点保留量化后的 Decimal（估值 4 位、份额 2 位），不转 float；同函数 API 返回 dict 的 float **刻意保留**，那是 JSON 数字契约。投资人成本价构造点同样保留 Decimal。
- 级联委派给既有 unconfirm 实现时只由被委派方留痕；事件级联就地改字段才记 cascade_unconfirm。不为 generate 前的空删除记 delete；申赎/交易/事件 update 仅 diff 非空才记审计，原样提交不产生两侧皆 NULL 的空行。

---

<a id="logging-tasks"></a>
## 3. 任务执行记录（`task_execution_log`）

**唯一编排点**是 `task_runner.run_task(db, task_code, trigger_type)`：手动触发
（`POST /api/system/tasks/{code}/run`）与调度触发（`scheduler_service`）共用它，
两条路径不会漂移。读侧 `GET /api/system/tasks/executions`、
`GET /api/system/tasks/executions/{id}`、CLI `ir task logs <code>`。

`GET /api/system/tasks/executions`（admin 权限，协议见 backend/app/routers/tasks.py）
支持可选 `status` 查询参数：单个标量、逗号分隔多值（OR），与 `task_code` 叠加取交集（AND）；
合法值仅 6 个小写字面量 `pending` / `running` / `success` / `failed` / `partial_success` / `interrupted`
（大小写敏感，不做大小写归一；合法值集中无 `skipped`，分红明细中的 `skipped` 不写入本表 `status`）。每段 `strip()` 并忽略空段，
参数缺省、空串、纯空白或全逗号段（如 `status=,,,`）归一为「未筛选」，不报错也不加过滤条件；分段值重复不影响结果。
任一非空分段非法（含大小写不符）或 query 出现重复同名 `status` 键，均返回 422 `INVALID_PARAM`，多值须合并为单个逗号分隔参数。
不传 `status` 时结果集、`created_at DESC, id DESC` 排序、`total` 与默认分页（`page=1`、`page_size=20`）保持不变。

**手动触发是异步提交**（#714）：`task_runner.submit_task(code)` 自持会话建一条
`pending` 记录并投线程池后立即返回 `{execution_id, ...}` 受理回执，执行体接管该行
（`run_task(..., execution_id=...)`）才改 `running`。旧形态在请求内同步跑完任务，
长任务会被 nginx 读取超时切成 504——任务实际成功而入口显示失败；具体超时以 [`nginx.conf`](../../nginx/nginx.conf) 的 `proxy_read_timeout` 为准。同一任务已有
`pending`/`running` 行时提交报 `ConflictError` → 409 `TASK_ALREADY_RUNNING`；进程
重启遗留的未终态行由 `main.py` lifespan 的 `recover_orphan_task_executions()` 标
`interrupted`（与 `sync_job` 的对偶回收同批落地，否则残留行会让该任务永久 409）。

**单 active 锁不区分触发来源**：`submit_task` 的锁按 `task_code` + `status ∈
(pending, running)` 计数，不带 `trigger_type` 过滤。因此**每日定时（cron）任务正在跑时，
运维在页面/CLI 手动点「执行」同样会拿到 409 `TASK_ALREADY_RUNNING`**——这是防重的预期
行为，不是故障。反方向仍有残留：手动任务跑着时 cron 到点仍会起第二条（调度侧只做
MySQL `GET_LOCK` 挡调度器自身重入，不读本表），待单独评估。

**锁是尽力而为、不是互斥量**：`submit_task` 的「查 count → 建 pending → commit」三步之间
没有 DB 级互斥，毫秒级并发（双击、两个终端同时提交）理论上仍可能各起一份；生产
多 worker 下单个 worker 重启跑的 `recover_orphan_task_executions()` 也会误标另一
worker 正在跑的行、提前松锁；实际进程数以后端启动命令为准。两者都比 #714 之前（完全无保护）好，收紧需要 DB 级归属
标记或唯一约束，暂沿用 `recover_orphan_jobs`（#592）的既有取舍。

**手动任务与价格同步共享后台线程池**（`backend/app/services/market_data_service.py::_get_executor`，
worker 数取 `backend/app/config.py::Settings.sync_worker_count`）：长回补 job 占满线程时，手动提交会停在 `pending`（前端「排队中」、
CLI 持续轮询）——`pending` 不等于卡死。线程名前缀仍是 `price-sync-*`，排障时勿被误导。


**状态取值**：`pending` → `running` → `success` / `failed` / `partial_success` /
`interrupted`。前两个是进行中，后四个是终态；`interrupted` 表示「未被执行体接管或
进程重启打断」，不是任务自身失败，可重新触发。

**触发来源**（`trigger_type`，前端执行历史「触发方式」列取它）：

| 取值 | 来源 |
| --- | --- |
| `manual` | 手动触发（`routers/tasks.py`） |
| `scheduled` | 调度器按 cron 定时首跑（`scheduler_service`） |
| `retry` | 定时首跑终态非 success 后的自动重试（`scheduler_service`，#715） |
| `cascade` | 有新净值落库时的当日快照联动（`scheduler_service`，#715/#747） |

**定时失败的有界自动重试（#715）**：`nav_sync` 按 cron 定时首跑（`scheduled`，cron 以 `backend/app/config.py::Settings.scheduler_cron_daily` 为准）终态
为 `partial_success` / `failed` 时，`backend/app/services/scheduler_service.py` 注册一个一次性 date job
（`nav_sync_retry_<日期>_<序号>`，`replace_existing`）；延迟与次数上限分别取
`backend/app/services/scheduler_service.py::NAV_RETRY_INTERVAL` / `backend/app/services/scheduler_service.py::NAV_RETRY_MAX_ATTEMPTS`，本文不复述默认值；重试运行的 `trigger_type=retry`。重试直调 `run_task`
（不经 `submit_task`），仍走 `_should_run_today` 的 MySQL `GET_LOCK` 闸门，多 worker 下
只有抢到锁的那个执行——与 cron job 同一套互斥。job 存共享 jobstore 且
`misfire_grace_time=None`，故进程重启跨过触发时刻后重试仍会发生。序号耗尽即停手、留记录
交人工处置。**手动触发（`manual`）不重试**：终态检查只挂在 scheduled/retry 触发体上。

**nav_sync 的闸门锚定业务昨天（#747）**：首跑与重试都以 `business_today() - 1` 判交易日
（`_should_run_today(..., gate_date=...)`），语义是「昨天收盘后是否有待同步的新净值」——
周六放行（昨天周五）、周日/周一拦截（昨天非交易日）且不建记录；快照与 cascade 复查
仍按业务今天判定（快照日序列严格交易日连续）。分红检测在 nav_sync 末尾执行，其「必须
早于除息日快照」的时序前提、错过窗口的后果与人工补救见[分红检测时序 runbook](../runbooks/dividend-detection.md)（#838）。

**有新净值时的快照联动补跑（#715/#747）**：nav 终态为 `success` / `partial_success`
**且** `new_nav_count > 0` 时，查当日 `snapshot_generate` 是否已有任一触发来源的
`success` 记录——没有则持 `SNAPSHOT_GENERATE_LOCK` 调 `run_task(..., TRIGGER_CASCADE)`
补跑一次当日快照（`trigger_type=cascade`），已成功则跳过。联动自身失败不再追（交次日自愈）。
`new_nav_count` 是本次真正新增的 `price_record` 日期数（写前差集，不含回看段的幂等重写）——
只看 `synced_count` 会让「是否有新净值」恒真、快照退化回无条件重算。**首跑与重试同一判据**：
首跑 partial_success 也联动（与 #715「仅重试成功」的旧口径不同，维护者 #747 决策）；手动触发
不经调度触发体，因而不联动。联动执行体不过交易日闸门：周六由 nav 首跑生成周五快照是正常形态。
**锁被占不是联动终态**（#715 复核 Blocker）：补跑前 `SNAPSHOT_GENERATE_LOCK` 被别的进程
（当日定时快照首跑）持有时，不当场丢弃联动，而是登记一次性有界延迟复查
（`snapshot_cascade_recheck_<日期>_<序号>`，间隔与上限取
`backend/app/services/scheduler_service.py::SNAPSHOT_CASCADE_RECHECK_INTERVAL` / `backend/app/services/scheduler_service.py::SNAPSHOT_CASCADE_RECHECK_MAX_ATTEMPTS`，`replace_existing` +
持久化 jobstore + `misfire_grace_time=None`，与重试 job 同手法）；复查时重查当日成功记录——
持锁者最终成功则跳过、否则补跑。复查链由 `SNAPSHOT_GENERATE_LOCK` 跨进程互斥 + 当日成功
记录判据收敛为**同日最多补跑一次**。

**快照定时首跑的兜底去重（#747，触发 cron 以 `backend/app/config.py::Settings.scheduler_cron_snapshot` 为准）**：`snapshot_generate` 定时触发体在闸门后先查当日是否已有
`success` 记录（含 nav 联动的 cascade），有则跳过且不建第二条记录——否则同一份快照会被
连续生成两次。**到期补确认**：`_generate_snapshots_for_date` 无日可补（最新快照已追平
目标日）时，仍对最新快照日调一次 `auto_confirm_after_snapshot`；结果经
`_route_auto_confirm_results` 并入既有通道（与逐日路径同源）——失败进
`auto_confirm_failed`（附组合身份、参与 `records_failed`），`auto_confirm_skipped`
进 `warnings`，确认成功只落运行日志。有结果的组合计入 `portfolios_processed`（保证
失败有同单位分母），补确认本身不计 `snapshots_generated`；单组合补确认抛错按
`failed_portfolios` fail-fast 记录，不中断其余组合。例如周一处理周末到期事项、目标日回退到
周五时，由此完成补确认；实际触发时刻以 `scheduler_cron_snapshot` 为准。

**跳过不是执行**：GET_LOCK 被别的进程持有、判定日非交易日、当日快照已成功（仅
`snapshot_generate`）这几类跳过**不建记录**——否则每个非交易日为每条 job 各积一行
无信息量的「未执行」噪音。

**业务时钟（#746）**：调度触发时区与业务日期计算的单一来源是 `settings.timezone`
（默认值以 `backend/app/config.py::Settings.timezone` 为准，APScheduler 与 `app/utils/business_time.py` 共用）。闸门判断日
（快照按业务今天、nav 按业务昨天，#747；统一经 `business_today()` / `business_yesterday()`）、
`nav_sync`/`snapshot_generate` 的「业务昨天」目标日、上表 job id 中的 `<日期>`、
「当日成功记录」窗口全部按**业务日**计，与进程/容器
时区解耦——进程为 UTC、调度时区为 CST 时，CST 定时触发瞬间的进程日期可能仍是前一日，用
`date.today()` 算目标日会落 T-2、交易日闸门会方向反转（周一被当周日跳过、周六被当
周五误跑）。「当日成功记录」窗口起点 `business_day_start()` 是业务午夜换算到**进程墙钟**
的 naive 值：`TaskExecutionLog.started_at` 由进程 naive 钟写入，跨钟比较会把 CST 凌晨
落库的当日记录判出窗外。测试冻结经唯一取数点 `business_time._utcnow`（不引 freezegun；
既有用例中「断言时重算 `date.today()`」的写法与被测代码同源、换钟不会翻红，须改冻结
+ 字面量）。`cron_expr` 列同理：生效源是 `scheduler_cron_*` 设置，DB 行仅展示、
启动时由 `init_scheduled_tasks` 同步为生效值（无 settings 映射的任务不重置）。

**字段口径**：

| 字段 | 口径 |
| --- | --- |
| `duration_ms` | `finished_at − started_at`（毫秒） |
| `records_total` / `success` / `failed` | 按 task_code 归一，见表下「`records_*` 逐任务」段 |
| `error_message` | 失败摘要；写入侧按 `backend/app/services/task_runner.py::ERROR_MESSAGE_MAX` 截断；`snapshot_generate` 的 #305 告警文案也走它 |
| `error_stack` | 异常路径的 traceback |

`records_*` 逐任务：`nav_sync` = 产品数 / 差额 / 失败产品数；`snapshot_generate` =
处理组合数 / 差额 / **出现失败的唯一组合数**（`auto_confirm_failed` 与 `failed_portfolios`
按 `portfolio_code` 去重，#715 复核：三计数同单位，杜绝多日回补 × 每日多条自动确认失败、
或同一组合既 `auto_confirm_failed` 又 `failed_portfolios` 时把 success 算成负数；逐条明细
仍留在 `error_message`。fail-fast 中断回补的组合此前只落运行日志、终态仍 success，现计入
失败并落 `partial_success`，快照联动补跑据此判断「当日快照未成功」）；`trading_calendar_sync`、
`log_cleanup` 只填 total 与 success。

`nav_sync` 的 `error_message` 还承载**非失败留痕**（不改 status/records，与 `snapshot_generate`
用 `error_message` 承载 warnings 同一手法）：**分红检测取数失败**（`dividends_fetch_failed`，
#1066：源级取数异常，不建事件、不改 status/records，格式为 `分红检测取数失败: 产品[市场]（原因）`，
逐产品隔离不影响同批其他产品；#1125 起该段前置在段首，避免长前段在 `ERROR_MESSAGE_MAX` 截断下把它挤出）、
累计净值降级（`degraded_products`，#704）、分红公告跳过
（`dividends_skipped`，`div_cash` 缺失/非正而**不建事件**，#771；#1066 起含产品级留痕：akshare 场内、
场内缺 `.SH`/`.SZ` 后缀，格式为 `产品[市场]（原因）`）、**分红回退待定**（`dividends_degraded`，
#887 PR2：explicit 配置命中但 pay_date/市场/滞后守卫不满足，**建了 pending 但未按配置落地**；
#1066 起含场内强制现金回退，`config_method="cash_dividend"`，reason 与
A5/A5b 判据见[分红检测 runbook](../runbooks/dividend-detection.md)；与 `dividends_skipped`「不建事件」语义分立）。
`dividends_skipped` / `dividends_degraded` / `dividends_fetch_failed` 条目带 `market`，前两者中途去重键
含市场（#1125：同 code 双市场留痕不互相覆盖，标签 `产品[市场]` 可区分）。

> **`records_failed` 为 NULL 表示「未度量」，不是「零失败」**。读侧（含前端与 CLI）不得
> 把 NULL 折算成 0——本表的初衷就是消灭「恒 null 的摆设列」，那要求空值能表达「不知道」、
> 有值必须是真的。

### 执行与事务边界

- run_task 先建 running 行并 commit，再经 `_TASK_DISPATCH` 执行，按 `_derive_log_fields` 落终态并 commit。复用调用方 session、不 close；异常路径不 rollback（running 已落库），任务未提交业务由自身编排收口：run_nav_sync 逐产品 checkpoint、`_generate_snapshots_for_date` 逐日 rollback/commit。
- trigger_type 使用 `TRIGGER_MANUAL` / `TRIGGER_SCHEDULED` / `TRIGGER_RETRY` / `TRIGGER_CASCADE` 常量，不写字面量；跳过判定统一在 `scheduler_service._should_run_today`，两条 job 及重试触发体共用（`gate_date` 缺省业务今天，nav 传业务昨天，#747）。nav 重试与快照锁占用复查的间隔/上限均为 `scheduler_service` 模块常量，不做环境变量旋钮（#715），具体值见上述常量。
- 归一的输入分别为 products_count/failed_products、portfolios_processed/auto_confirm_failed、synced_count、删除行数求和。#305 的 warnings / auto_confirm_failed 归并及 `ERROR_MESSAGE_MAX` 截断口径不改变。
- 任务异常写 failed、str(e) 摘要与 traceback 后**原样上抛**，HTTP 映射留给 router/global handler；未知 task_code 抛 NotFoundError，不建执行行。
- `run_nav_sync(db, log_id)` 的 log_id 必填，逐产品 NavSyncDetail 要挂父行；`run_snapshot_generate(db)` 没有逐日明细表，不添加无消费者的 log_id。

---

<a id="logging-frontend"></a>
## 4. 前端日志

**统一入口 `@/lib/logger`**，业务代码**禁止直调 `console.*`**：

```ts
import { createLogger } from "@/lib/logger";

const log = createLogger("tradePairs");   // 模块 tag 进统一前缀

log.debug("结对数不匹配", { buy, sell }); // 生产构建下自动 no-op
log.error("提交失败", err);                // Error 的 message + stack 都保留
```

**输出前缀**统一为 `[InvestRing][<tag>][<LEVEL>]`，四级逐级对应
`console.debug/info/warn/error`。**`debug` 在生产构建下不产生输出**（判定用
`process.env.NODE_ENV === "production"`，Next 构建期静态替换，不需要构建插件）。

**meta 处理**：字符串原样拼接、对象走 `JSON.stringify`、**`Error` 单独取 message + stack**
（`JSON.stringify(new Error("x"))` 得到 `{}`，直接序列化等于丢堆栈）；不可序列化值
（循环引用等）退化为 `String()`，绝不因日志本身抛错。

**级别口径**与后端一致（第 1 节的表）：用户可见的操作失败记 `error`，可恢复的降级记
`warn`，排查用的中间态记 `debug`。

**渲染期异常**由 App Router 约定文件兜底：`src/app/error.tsx`（根）、
`src/app/m/error.tsx`（移动端）、`src/app/global-error.tsx`（根 layout 自身抛错时，
自带 `<html>`/`<body>` 与 `globals.css`）。三者共用
`src/components/shared/ErrorFallback.tsx`，异常经 logger 留痕并带 Next 的 `error.digest`
（它在浏览器与 Next 服务端日志里同时出现，是两条记录之间唯一的关联键）。
**刻意不自造 `<ErrorBoundary>` 组件**——Next 的约定文件即边界，再包一层不增加覆盖。

**客户端错误上报明确不做**（总纲 #403 决策 3）：避免改动 openapi 契约与引入上报端点的
滥用/限流问题。需要时另开 issue。

**护栏**：`frontend/eslint.config.mjs` 在 `files: ["src/**"]` 上禁裸 `console.*`
（`no-console: error`）；作用域限定是因为 `frontend/scripts/visual-shot.mjs` 属于脚本目录、不在 `src/**` 范围内，
其脚本文本的 `console.*` 不受该规则约束；数量以文件实际内容为准，本文不复述。唯一豁免是 `src/lib/logger.ts` 与其单测（前者是唯一封装层、
后者需对 console 做 spy）——豁免在 `docs/design/visual-spec.md` §1.5 登记。

---

## 5. 运维：日志落在哪、怎么查

| 环境 | 去向 | 轮转 |
| --- | --- | --- |
| 生产（`docker-compose.yml`） | backend / frontend / nginx 三服务的 docker stdout | 各服务 `logging` 段，driver 与 options 以 Compose 为准 |
| 本地 override（`docker-compose.override.yml`） | backend 容器 stdout | backend 显式覆盖的 `logging` 段，以该文件为准 |

`nginx/nginx.conf` 的 `error_log` 级别与 `access_log` 目标以该配置为准；日志走镜像
stdout 符号链接，同样由 docker driver 轮转（未挂载 `/var/log/nginx`）。

```bash
# 只看某个组合相关的 JSON 行（容忍 uvicorn 父进程的明文行）
docker compose logs --since 1h backend | jq -R 'fromjson? // empty' | jq 'select(.request_id=="<id>")'

# 任务执行历史（REST）
curl -s -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/api/system/tasks/executions?task_code=nav_sync" | jq

# 按状态筛选任务执行历史（逗号分隔多值 OR，与 task_code 取 AND）
curl -s -H "Authorization: Bearer $TOKEN" \
  "http://localhost:8000/api/system/tasks/executions?task_code=nav_sync&status=failed,partial_success" | jq
```

**应用侧不写日志文件**：`logs/` 与 `*.log` 已在 `.gitignore` 中忽略，仓库内不该出现日志残留；
需要落盘时由 docker driver 决定，不要在应用里再开一套文件 handler。
