# 服务切片：后端通用保护（跨任务约束）

> 本切片持有 `backend/AGENTS.md` §1.1 的跨任务分层保护与 §1.5 的认证与代理凭证条目（#1071）。
> 入口仍在 [backend/AGENTS.md](../AGENTS.md)，业务规则正文仍在 [business-constraints.md](../../docs/reference/business-constraints.md)；
> `rule-auth` 等规则入口链接**刻意保留在入口指南内**（`scripts/impact.py` 只扫描入口指南、不递归本切片，迁走会缩减机器规则集）。
> 本文件不复制业务规则，只持跨任务都成立的约束、条件、理由与例外。

## 适用范围

下列约束**跨任务成立**：即使只做只读分析也必须知道，改 `app/services/` 与 `app/routers/` 前必读。
原位置（`backend/AGENTS.md` §1.1 与 §1.5）保留标题锚点与一行入口，正文以本切片为准。

## 分层约定（router 为 service 薄适配器）

业务逻辑单一实现于 service，REST 共用，杜绝并行实现漂移。

## 事务边界属于 session 拥有者

service 收到调用方注入的 session，不 `commit`/`rollback`（可 `flush`）；REST 在 router `db.commit()`（部分失败语义的端点如 recalculate 按 errors 决定 rollback/commit）。**合理例外**：自持 `SessionLocal` 的后台执行体（sync job 线程、scheduler 触发体）与 `task_runner` 的 checkpoint 提交（逐日快照回补、逐产品远程同步，需保留部分成功；**含任务执行记录的多段 commit**——`running` 先落库、终态再落库，见[任务执行规范](../../docs/reference/logging.md#logging-tasks)）可自行 commit。

守门见 [test_service_no_commit.py](../tests/unit/test_service_no_commit.py)：递归 AST 检查服务的 HTTPException 依赖（含别名、模块限定和嵌套导入）；既有普通 service 动态用例同时禁止注入会话 commit/rollback，保留 savepoint。**任务投递入口**（`submit_price_sync_job`、`submit_snapshot_recalc_job`、`submit_task`）方向相反——它**必须** commit（后台线程另开会话按 job_id 取任务，只 flush 会丢任务），正因如此一律自持 `SessionLocal`、**不接受注入会话**（注入形态下的 commit 会连带提交调用方未提交的写入且 rollback 撤不回，#592 方案 A）；`test_service_no_commit.py::TestTaskSubmissionSessionOwnership` 同时钉住签名（不得重新出现 db/session 形参）、跨会话可见性与投递失败不留 pending 孤儿三条。

## 领域异常统一

service 抛 `app/services/exceptions.py::BusinessError`（携 `code`/`message`/`http_status`/`details`）；`main.py` 全局 handler 映射为 `JSONResponse{"detail": {"error": code, "message": message}}`（保持前端契约；默认 422、重复创建类 400、NOT\_FOUND 404）。service 内**禁止** import/抛 `HTTPException`。

## 面向用户的 `detail` 文案一律中文

（口径由 #664 定、#679 改鉴权与 500 兜底、#680 收尾 router 层 45 处）：`app/routers/**` 的裸字符串 `detail` 与结构化 `detail.message` 都是用户可见文案——前端 `frontend/src/lib/api/client.ts` 的 `detailMessage` 对裸字符串**原样透传**（刻意不建码→文案映射表：那是「哪些文案要翻译」这份清单的又一处不可见维护面），`ir-cli` 亦直出，所以后端写英文就等于界面写英文。新增端点不得写英文文案；404 用 `f"{对象} {code} 不存在"` 与 service 层 `NotFoundError` 逐字同形（标识符是用户输入的业务码时回显，DB 自增 id 用短形，如 `交易不存在`）；403 分两种语义不得混写——纯角色门槛是 `需要管理员权限`（`dependencies.py`），资源归属门是 `无权查看/操作该 X`。残余自查（从仓库根；两条各管一种右值形态，右值是变量调用时都不成立）：`grep -rn 'detail="' backend/app/routers/ | grep -vP 'detail="[^"]*[一-鿿]'` 与 `grep -rn 'detail=f"' backend/app/routers/ | grep -vP 'detail=f"[^"]*[一-鿿]'` 均应为空——#680 起 routers 有 26 处 `detail=f"`，只跑第一条会对其完全失明并给出假绿。守门：`tests/integration/test_router_error_locale.py`（表驱动逐站点断**整体响应体相等**；它一半是契约、一半是门禁——#680 实测只改文案时 45 处改动行仅 22% 被既有测试执行，`diff-cover --fail-under=80` 必红）。

## 200 成功回执的 `message` 同样一律中文

（口径由 #687 收尾 router 层 21 处）：它与 `detail` **同病不同表**——前端不消费这批字段（各 mutation 的 `onSuccess` 忽略 payload、toast 标题是前端硬编码中文；唯一读成功体 `.message` 的 `useSnapshot.ts` 对应文案本就是中文），但 `ir-cli/ir_cli/output.py` 的 `success()` 把后端 data **直出**，且 `commands/trades.py`、`commands/subscriptions.py` 的 `--quiet` 对 cancel/unconfirm 只投影 `message` 这一个键，所以 `ir trade cancel <id>` 用户看到的实质内容就是这句话——后端写英文等于 CLI 上屏英文。文案三条规则与 #680 同源：对象名沿用**同文件相邻 404 的名词**（交易 / 申赎记录 / 份额变动事件 / 组合 / 产品 / 平台 / 投资人 / 任务 / 通知），动作名沿用**前端同一动作的 toast 用词**（`确认成功`/`取消成功`/`取消确认成功`/`关闭成功`/`激活成功`），标识符按来源分档（用户输入的业务码回显，DB 自增 id 用短形）。**只改值、不改键**：删 `message` 键会同时打断 `--quiet` 投影与 `test_response_model_guard.py` 里「仅 `{'message'}`」那批白名单理由，属响应契约变更，不在文案口径内。残余自查（从仓库根；两条各管一种右值形态，右值是变量或 `str(e)` 时都不成立——那两类按 #680 定为另一条线）：`grep -rn '"message": "' backend/app/routers/ | grep -vP '"message": "[^"]*[一-鿿]'` 与 `grep -rn '"message": f"' backend/app/routers/ | grep -vP '"message": f"[^"]*[一-鿿]'` 均应为空；#687 的原始计数 19 即因只跑第一条、漏掉 `tasks.py` 两处 `f"Task {code} enabled|disabled"` 而失真。守门：`tests/integration/test_router_success_message_locale.py`（与上一份同族不同面，一份管 4xx `detail`、一份管 200 `message`；补测同样是验收前提而非加固——本批实测只改文案时 19 行改动行有 7 行从未被执行，diff-cover 63% 判红）。

## 认证与代理凭证

登录失败锁定、持久化会话撤销与滚动续期、独立代理 API Key。改密撤销目标用户的密码会话，不撤销 Key；生命周期与权限边界见[认证规则](../../docs/reference/business-constraints.md#rule-auth)，参数见 `config.py`。
