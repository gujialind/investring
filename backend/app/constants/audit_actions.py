"""审计日志 action / resource_type 枚举常量（issue #405）。

单一事实来源：`audit_service.record_audit` 与各 service 埋点均引用本模块，
禁止在埋点处写字面量。列宽约束（`audit_log.action` String(20)、
`resource_type` String(50)、`investor_code` String(20)）由
`tests/unit/test_audit_service.py` 守门。

命名约定：
- action 用动词原形，≤20 字符；
- resource_type 用蛇形名词，≤50 字符；
- 后台执行体（调度器、线程池）无请求上下文时 actor 落 `SYSTEM_ACTOR`。
"""

# ---- actions (≤20 chars) ----

ACTION_CREATE = "create"
ACTION_UPDATE = "update"
ACTION_CONFIRM = "confirm"
ACTION_UNCONFIRM = "unconfirm"
ACTION_CANCEL = "cancel"
ACTION_DELETE = "delete"
ACTION_GENERATE = "generate"
ACTION_RECALCULATE = "recalculate"
ACTION_CASCADE_UNCONFIRM = "cascade_unconfirm"
ACTION_REVOKE = "revoke"
# issue #1198：产品级非披露日取价例外的状态流转（confirm / reject / revoke）。
ACTION_REJECT = "reject"
# issue #893：管理员重置他人密码（仅 admin 重置他人分支埋点，自助改密不埋）。
ACTION_RESET_PASSWORD = "reset_password"
# issue #905：台账型组合手动激活（draft→active，绕开申购激活路径）。
ACTION_ACTIVATE = "activate"

# ---- resource types (≤50 chars) ----

RESOURCE_SUBSCRIPTION = "subscription"
RESOURCE_TRADE = "trade"
RESOURCE_CASH_TRANSFER = "cash_transfer"
RESOURCE_SHARE_CHANGE_EVENT = "share_change_event"
RESOURCE_SNAPSHOT = "snapshot"
RESOURCE_MANUAL_MARKET_VALUE = "manual_market_value"
RESOURCE_API_KEY = "api_key"
RESOURCE_PORTFOLIO = "portfolio"
# issue #880：产品数据源变更审计（仅 data_source 实际变化埋点，其余产品 CRUD 仍不埋，
# 见 docs/reference/logging.md 必埋范围）。列宽 String(50)，"product" 远小于上限。
RESOURCE_PRODUCT = "product"
# issue #887：分红方式配置写入审计（create/update/delete，提升替换记 update）。
# 列宽 String(50)，"dividend_config" 远小于上限。
RESOURCE_DIVIDEND_CONFIG = "dividend_config"
# issue #1198：产品级非披露日取价例外登记与状态流转。
RESOURCE_NAV_PRICE_EXCEPTION = "nav_price_exception"
# issue #893：管理员重置他人密码，resource_id 落目标投资人 code，载荷不含密码。
RESOURCE_INVESTOR = "investor"
# issue #905：台账型组合市值台账与本金进出写入审计（create/update/delete，D5 可改可删留痕）。
# 列宽 String(50)，"ledger_entry"/"ledger_flow" 远小于上限。
RESOURCE_LEDGER_ENTRY = "ledger_entry"
RESOURCE_LEDGER_FLOW = "ledger_flow"

# ---- sentinel ----

SYSTEM_ACTOR = "SYSTEM"
