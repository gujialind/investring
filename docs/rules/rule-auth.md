---
rule_id: rule-auth
authority: docs/reference/business-constraints.md#rule-auth
load_when: backend/app/services/auth_service.py, backend/app/routers/auth.py, backend/app/constants/api_key_scopes.py, backend/tests/integration/test_auth.py, backend/tests/integration/test_auth_lifecycle.py
invariants_test: backend/tests/integration/test_auth.py::TestAdminResetPassword, backend/tests/integration/test_auth_lifecycle.py::test_rolling_session_has_no_absolute_age_cap, backend/tests/integration/test_auth_lifecycle.py::test_snapshot_ops_key_full_backfill_loop, backend/tests/integration/test_auth_lifecycle.py::test_key_route_matrix_defaults_to_deny
---

# 规则单元：认证与代理凭证（rule-auth）

> 入口锚点：[business-constraints.md](../reference/business-constraints.md#rule-auth)。

* **人类与代理身份解耦**（#797）：密码登录使用短期 JWT（默认 7 天），持久化会话为撤销权威；到期前可滚动续期，**无 30 天绝对寿命上限**。单个 JWT 仍受自身到期时间约束，续期不能复活过期 token。CLI 本地凭证及浏览器在剩余不足 24 小时的业务请求前续期，不重发金融写入；长期未续期到期须重新登录。
* 登出仅撤销当前密码会话家族；改密撤销目标账户的全部密码会话，不误伤执行重置的其他管理员会话。撤销存数据库，无进程内缓存；重启、多实例共享同一权威。**管理员重置他人密码**（#893）：`PUT /api/auth/password` 带 `target_code`（admin 且目标≠自己）免旧密码，并联动清除目标的登录失败锁定（`login_failure_tracker` 为进程内存态，清除只影响当前实例）；审计记操作者（`action=reset_password`、`resource_type=investor`，载荷不含密码）。改自己密码（含 admin）仍需旧密码；「自己/他人」按库内规范 code 判定——排序规则大小写不敏感，请求 code 的大小写变体命中同一人即视为改自己，不得经变体绕过旧密码门（#893 L2）。投资人编辑入口不接受 password 字段。
* **代理 Key 默认永不过期**，可指定带时区的未来到期时间（含 `snapshot:ops` 时例外：到期时间必填且 ≤90 天，见下条）。只存随机秘密摘要、常量时间校验；明文只在创建时返回。管理员密码会话可创建、列出、撤销 Key，Key 不可管理凭证。Key 不受密码修改或人类登出影响；删除账户同时删除其凭证，防同 code 重建后旧身份复活。
* Key 权限 = 所属用户现有权限 ∩ 显式路由/方法白名单；`ledger:read` 允许账本查询及只读确认预览，`ledger:write` 追加账务创建/编辑/确认/回退/取消，不追加删除、快照改写、系统管理。新增路由默认拒绝，完整范围由 [api_key_scopes.py](../../backend/app/constants/api_key_scopes.py) 持有。
* **历史补录专用 scope `snapshot:ops`**（#855）：只放行「批量删除快照 + 同步重算」两个端点（由 api_key_scopes.py 的 SNAPSHOT_OPS_OPERATIONS 持有）；单日删除、`generate` / `generate-next` / `catch-up`、异步重算与 `sync-jobs` 一律拒绝，也不追加任何 GET 读权限——补录闭环须再叠加 `ledger:read` 或 `ledger:write`（读净值/余额、建并确认记录）。含该 scope 的 Key 创建时到期时间必填且 ≤90 天；`expires_at` 是其**闲置截止时间**，每次成功认证顺延至 `now + 90 天`（剩余 >89 天时跳过，即 24h 节流），`NULL` 视为需补设、优先顺延。同步重算对代理 Key 强制 `portfolio_code`（不允许一把 Key 全量重建），且所有人（含管理员会话）都须显式 `confirm=true`，否则 422 + 区间预览（不改写快照与账务数据；代理 Key 的滑动续期会顺延 `expires_at`）。**补录操作顺序**：批量删除只级联申赎与份额事件、调仓不级联，故先确认交易再重算；申赎的删除起点是 `confirm_date`（申请日下一交易日），不能从 `apply_date` 删（T 日快照是确认计价依据）。
* 永久 Key 必须通过密钥管理器安全保存及注入，按代理独立命名、最小授权，泄漏时立即撤销并新建；不在日志、文档或普通聊天中传播。环境注入的 IR_TOKEN 由外部管理，CLI 不持久化或自动续期它。密码登录不使用明文命令参数。
* **失效凭证按保留期回收**（#802）：已过期或已撤销的密码会话、已撤销或已过期的代理 Key，在失效满 90 天后由 `log_cleanup` 周期删除（与审计日志保留期对齐）。保留期内的 `revoked_at` 仍是撤销权威；活跃会话，以及到期日与撤销时间均为空的永久 Key，永不删除。手工提前删除撤销记录仍属于绕过 0025 降级保护，见[回滚手册](../runbooks/deploy-rollback.md#43-现有迁移可逆性速查downgrade-风险)。
* 凭证标签/ID 属于访问日志及真实写入的审计元数据，用户身份仍为投资人代码；**preview 保持只读，不为认证新增业务审计行**，见[日志规范](../reference/logging.md#logging-audit)。
