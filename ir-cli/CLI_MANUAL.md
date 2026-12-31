# InvestRing CLI 使用说明书

## 1. 概述

`ir` 是 InvestRing 的轻量 HTTP 客户端命令行工具，通过 REST API 调用运行中的后端服务，所有输出为结构化 JSON，适合 AI agent 和脚本自动化调用。

**特点**：仅需 `typer` + `httpx` 两个依赖，可在任意设备上安装使用，不依赖后端代码库。

## 2. 安装与环境

### 2.1 安装

**方式一：一键脚本（推荐）**

```bash
# 从 GitHub 安装（默认）
./ir-cli/install.sh

# 从 Gitee 安装（国内设备）
./ir-cli/install.sh --repo gitee

# 指定分支 + 顺便配置服务端地址
./ir-cli/install.sh --ref dev --base-url https://ir.example.com

# curl 一键安装
curl -LsSf https://raw.githubusercontent.com/gujialind/investring/main/ir-cli/install.sh | bash -s -- --repo gitee --base-url https://ir.example.com
```

**方式二：pip / uv 手动安装**

```bash
# uv（推荐）
uv tool install "git+ssh://git@github.com/gujialind/investring.git#subdirectory=ir-cli"

# pip
pip install "git+ssh://git@github.com/gujialind/investring.git#subdirectory=ir-cli"
```

安装后 `ir` 命令注册到 PATH 中。升级 = 重跑安装脚本（`--force --reinstall`）。

### 2.2 运行前提

- 后端服务已启动且可访问（默认地址 `http://localhost:8000`）
- 已通过 `ir auth login` 登录获取 token（token 存储在 `~/.ir/token.json`，权限 0600）
- 服务端地址可通过以下方式配置（优先级从高到低）：
  - 环境变量 `IR_BASE_URL`
  - `~/.ir/config` 文件中的 `base_url=` 行
  - 默认 `http://localhost:8000`

```bash
# 配置服务端地址
ir config set base_url https://ir.example.com

# 或通过环境变量
export IR_BASE_URL=https://ir.example.com
```

**代理与 TLS 环境变量**：CLI **不读取任何代理环境变量**（`HTTP_PROXY` / `HTTPS_PROXY` / `NO_PROXY` 及其小写形式均被忽略），始终直连 `base_url`（#798，与 #661 CD 探活"关键出站路径不继承主机代理环境"口径一致）。httpx 的 `trust_env` 关闭，其门控的 `SSL_CERT_FILE` / `SSL_CERT_DIR` 等不再生效（`REQUESTS_CA_BUNDLE` 本就不在 httpx 读取范围，与 `trust_env` 无关）；确需经代理或自定义 CA 访问服务端时，请在系统/网络层（如透明代理）解决或向维护者反馈需求。

### 2.3 获取帮助

```bash
ir --help                    # 查看所有命令组
ir portfolio --help          # 查看命令组下的子命令
ir portfolio create --help   # 查看具体命令的参数帮助
ir schema                    # 一次性输出全 CLI 机读 JSON 结构
ir schema --index            # 极简命令索引
ir schema trade              # 仅输出指定命令组
```

## 3. 输出格式

### 3.1 成功响应（exit code 0）

```json
{
  "ok": true,
  "data": { ... },
  "meta": { "total": 100, "page": 1, "page_size": 20 }
}
```

- `data`：主要数据，可以是对象或数组
- `meta`：分页元数据（仅列表命令返回），包含 `total`（总数）、`page`（当前页）、`page_size`（每页大小）、`has_more`（是否还有下一页）
- `meta` 的 `total` / `page_size` 一律是**行**口径；`trade list` 的**单页**响应另带 `total_groups`
  （组数）与 `total_pages`（后端按组边界折算的总页数）——它按组分页、同组两腿恒同页，故一页可能比
  `page_size` **多带同组剩余腿**（两腿组即最多 +1 行），总页数不再等于
  `ceil(total / page_size)`，判页数用 `total_pages`（筛选后无匹配行、或 `page_size <= 0` 时为
  `0`）。`has_more` 在响应带 `total_pages` 时按 `page < total_pages` 判，其余列表仍按行口径
  `page * page_size < total`；按行口径判会在「末页多带同组腿」时误报还有下一页。
  `--all` 不走上述单页 meta：CLI 自行翻页合并后重建 meta，只含 `total`（合并到的**行**数）与
  `has_more`（恒 `false`），**不带** `page` / `page_size` / `total_groups` / `total_pages`；其翻页
  收尾条件仍按每页 `total`（行数）判，语义未变。详见 [`ir trade list`](#ir-trade-list)
- `hints`：可选的顶层提示数组（如 create 返回 pending 时提示 confirm）

### 3.2 错误响应（exit code 1=业务错误或未预期内部错误 / 2=认证错误 / 3=连接错误 / 64=用法错误）

未知选项、未知子命令、缺必填参数也走同一份 JSON（`code="USAGE_ERROR"`，exit 64），
不再只往 stderr 打一行人读文本——脚本与 agent 只需读 stdout 即可判定全部失败类别。

```json
{
  "ok": false,
  "error": {
    "code": "NOT_FOUND",
    "message": "组合 PORT999 不存在",
    "hints": ["下一步补救命令"]
  }
}
```

### 3.3 错误码一览

`error.code` 有两个来源：**后端业务码**（响应体 `detail.error` 的结构化 code，绝大部分场景）与 **CLI 客户端码**（后端未带结构化 code 时由 CLI 生成）。后端码全量清单（触发条件 + HTTP 状态）见 [`docs/reference/error-codes.md`](../docs/reference/error-codes.md#错误码总表)「错误码总表」，由后端 AST 守门测试保证与代码同步；一般 CLI 报错先查总表，CLI 客户端生成的码见下表，与后端同名时以实际响应来源为准。

**CLI 客户端码**（来源 `ir_cli/`：HTTP 状态兜底映射、本地参数校验、网络层；后端带码时一律优先后端码，`FORBIDDEN`/`NOT_FOUND` 等与后端同名）：

| 错误码 | 触发 |
|--------|------|
| `AUTH_REQUIRED` | 401 兜底；或本地无 token 时不发请求直接拒绝（后端 401 为纯文本 detail，不带结构化码） |
| `FORBIDDEN` | 403 兜底（后端权限门 403 也用此码） |
| `NOT_FOUND` | 404 兜底（后端 `NotFoundError` 也用此码） |
| `CONFLICT` | 409 兜底（后端带码时用专用码，如 `RECALC_JOB_CONFLICT`；价格同步的 409 为纯文本 detail，落此兜底） |
| `VALIDATION_ERROR` | 422 兜底（FastAPI 请求体校验失败的 422 不带结构化码）；或 CLI 本地校验（日期格式、必填/更新字段缺失等） |
| `SERVER_ERROR` | ≥500 兜底 |
| `HTTP_ERROR` | 其余非 2xx 兜底 |
| `CONNECTION_ERROR` / `TIMEOUT_ERROR` / `NETWORK_ERROR` | 网络层失败：连接失败 / 超时 / 传输中断 |
| `INVALID_JSON` | 本地校验：`--json` 不是合法 JSON 对象 |
| `USAGE_ERROR` | Click 层用法错误：未知选项 / 未知子命令 / 缺必填参数。由入口统一收敛（`ir_cli/main.py::IrTyperGroup`），**exit 64**、命令未执行（#520）；#808 起命令内参数语义冲突（`--scope all` 与 `--products` 并存、`--scope by_product` 缺 `--products`、`--products` 条目全部非法）同样收敛为此码，均为 exit 64 且不下发任务 |
| `SELF_REVOKE_FORBIDDEN` | CLI 本地拒绝：当前生效凭证（`IR_TOKEN` 或本地 token 文件中的 `ir_key_<key_id>.<secret>`）就是待撤销的 Key；**exit 1、零请求**。先清除 `IR_TOKEN` 或改用管理员密码会话登录（#850） |
| `CLIENT_INIT_ERROR` | HTTP 客户端构造失败（构造期异常，含第三方库内部错误），**exit 3**；CLI 不读取代理环境变量（见 §2.2），排查方向为 `IR_BASE_URL` 合法性（#798） |
| `INTERNAL_ERROR` | 未预期异常的全局兜底：任何未经专用错误出口收敛的异常由入口转为此码，**exit 1**，stdout 恒 JSON、不漏 raw traceback（#798）；设 `IR_DEBUG=1` 时完整异常栈写入 stderr（stdout 契约不变），报障复现时建议带上 |

后端业务码不在本手册另设摘选，避免与总表形成第二份副本；错误响应的 `error.hints` 由 `ir_cli/hints.py` 按码附加 CLI 侧下一步建议，命令特有的恢复步骤以 §4 对应命令为准。

同名 `CONFIRM_REQUIRED` 需区分来源：CLI 本地 `--yes` 闸门在发出写请求前拒绝；除 `auth key-revoke` 会先只读查询待撤销 Key 并展示影响面外，本地确认拒绝不请求后端。后端也可返回该码（如快照区间重算或 REST 批量删除缺少确认参数），是否产生预览、是否执行写操作以对应命令章节和总表为准。

### 3.4 数据类型说明

- **日期参数**：所有日期参数使用 `YYYY-MM-DD` 格式字符串，如 `--apply-date 2025-01-06`
- **金额/份额**：使用浮点数输入，内部以 Decimal 运算；金额输出保留 2 位小数，份额统一 2 位小数（ROUND_HALF_UP，四舍五入）
- **ID 参数**：数值型主键，直接作为位置参数传入

### 3.5 AI Agent 友好特性

以下特性用于降低 AI agent 的学习成本与 token 消耗：

- **`ir schema [命令组]`**：一次性输出全 CLI 机读 JSON 结构，含命令树/参数/枚举取值/错误码补救指引/端到端业务配方（workflows）/输出协议，替代逐个 `--help` 探索；传命令组名（如 `ir schema trade`）仅输出单组。
- **`ir portfolio context <code>`**：操作前侦察聚合命令，一次返回组合详情/快照状态/实时可用现金/pending 申赎交易，替代 4-5 次分步查询。
- **`hints` 字段**：错误响应按错误码自动附加 `error.hints`（下一步补救命令，如 `SNAPSHOT_DEPENDENCY` → 先 `ir snapshot delete-bulk`）；关键写操作成功后输出顶层 `hints`（如 create 返回 pending 时提示 confirm、confirm 后提示生成快照）。映射表见 `ir_cli/hints.py`。
- **摘要字段默认输出**：带摘要预设的列表命令（`trade list` / `sub list` / `position list` / `nav-exception list` / `log login|audit|error` 等，见 `ir_cli/utils.py::SUMMARY_FIELDS`）默认仅输出摘要字段，`--full` 输出全字段；优先级：显式 `--fields` > `--full` > 摘要预设。
- **`--quiet`**：`trade` / `sub` 的 create/confirm 仅输出 `{id, status, confirm_date}`；cancel/unconfirm 的后端响应本身只有 `{message}`，故这两类命令 `--quiet` 输出 `{message}`（不臆造后端未返回的 id/status，#520）。
- **`--json`**：所有 create/update 命令支持 `--json` 传完整 JSON 请求体，优先于逐项参数，适合复杂请求。
- **`--all`**：列表命令自动翻页获取全部记录。
- **plain help**：全部 `--help` 为无框线/无 ANSI 的纯文本输出，顶层 `ir --help` 含输出协议与退出码速览。

## 4. 命令详解

---

### 4.1 `ir auth` — 认证管理

#### `ir auth login`

登录获取 token（存储到 `~/.ir/token.json`，0600 权限）。

```bash
ir auth login --code <用户代码>
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--code` | 是 | 用户代码（管理员或投资人） |
| `--password-stdin` | 否 | 从标准输入读取一行密码，否则读取安全注入的 IR_PASSWORD 或隐藏交互输入 |

不再接受明文 `--password` 参数。不要将密码写入命令历史；自动化应由密钥管理器注入环境变量或管道。登录成功不向 stdout 输出 token。

本地密码会话在剩余不足 24 小时时，于业务请求前自动续期；无 30 天总寿命上限。续期诊断只写 stderr，不污染 JSON stdout。网络/5xx 续期失败可用尚未到期的 token 继续本次请求，401 则停止；金融写入绝不自动重发。未续期直至 token 到期仍需重新登录。

#### `ir auth logout`

撤销当前密码会话的全部续期 token 并清理本地凭证，不影响其他登录会话或代理 Key。

```bash
ir auth logout
```

#### `ir auth change-password`

```bash
ir auth change-password
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--password-stdin` | 否 | 从标准输入依次读取旧密码、新密码两行 |

缺省隐藏输入，或读取安全注入的 IR_OLD_PASSWORD / IR_NEW_PASSWORD；不再接受明文旧/新密码参数。改密撤销本账户的全部密码会话，需重登录，但代理 Key 不受影响。

#### `ir auth reset-password`

管理员重置他人密码（#893）。重置后目标用户的全部密码会话立即失效（代理 Key 不受影响），操作者自己的会话与本地凭证不受影响；被登录失败锁定的账户经重置立即解锁。

```bash
ir auth reset-password --code <目标用户代码>
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--code` | 是 | 目标用户代码；指向自己时后端按「改自己」分支要求旧密码（400 OLD_PASSWORD_REQUIRED），重置自己请用 change-password |
| `--password-stdin` | 否 | 从标准输入读取一行新密码，否则读取安全注入的 IR_NEW_PASSWORD 或隐藏交互输入 |

不接受明文密码参数。viewer 执行返回 FORBIDDEN（exit 1）。与 change-password 的差异：无需旧密码、只撤销目标用户会话、成功后不清理本地凭证。

#### `ir auth status`

向服务端验证当前凭证，返回用户、凭证 ID、类型、标签、权限范围及实际到期时间；不返回秘密。

```bash
ir auth status
```

IR_TOKEN 优先于本地文件。它由外部管理，CLI 不自动续期、不覆盖环境变量或本地文件。Key 无到期日时 expires_at 为 null；无效/过期/撤销返回 `AUTH_REQUIRED`（exit code 2），服务不可达不是“已登录”。

#### `ir auth key-create`

管理员创建代理 Key，默认永不过期，秘密仅本次返回。将输出直接交给密钥管理器，禁止进入共享日志、Git 或普通聊天记录。

```bash
ir auth key-create --label Analyst --scope ledger:write

# 历史补录闭环：读写 + 快照批删/重算，必须设到期时间（≤90 天）
ir auth key-create --label Recorder --scope ledger:write --scope snapshot:ops --expires-at 2026-12-31T00:00:00+08:00
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--label` | 是 | 凭证标签 |
| `--scope` | 否 | 默认 ledger:read；ledger:write 包含白名单读操作及账务写操作；snapshot:ops 只放行快照批量删除与同步重算，可重复 |
| `--investor` | 否 | 所属用户，默认当前管理员；仍受该用户角色与资源权限约束 |
| `--expires-at` | 否 | 含时区的 ISO 时间；省略即无到期日。含 snapshot:ops 时必填且不超过 90 天 |

代理通过安全注入 IR_TOKEN 使用 Key。读权限包含确认预览；写权限覆盖申赎、调仓、份额事件及现金转移生命周期，不含删除、快照修改、系统管理或凭证管理。`snapshot:ops` 只放行 `ir snapshot delete-bulk` 与同步 `ir snapshot recalculate`，不追加任何 GET 读权限；补录闭环须与 `ledger:read` / `ledger:write` 同持。含该 scope 的 Key 每次成功认证把到期时间顺延至 90 天后（剩余超过 89 天时跳过，即 24h 节流）。完整白名单见 [api_key_scopes.py](../backend/app/constants/api_key_scopes.py)，工作流中的行情管理等其余步骤仍需管理员会话。

#### `ir auth key-list`

```bash
ir auth key-list
```

管理员查看全部 Key 元数据（包括已撤销记录），不返回秘密或摘要。

#### `ir auth key-revoke`

```bash
ir auth key-revoke <KEY_ID> [--yes]
```

管理员持久化撤销指定 Key；已撤销 Key 再撤销不重复记审计。代理 Key 自身不能管理凭证。

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--yes` | false | 必传。不带 `--yes` 时先只读查询一次目标 Key（`GET /api/auth/keys`）并在 stderr 展示 `label`、`scopes`、`expires_at`（空为永久）、`created_at` 与不可逆提示，随后返回 `CONFIRM_REQUIRED`（exit 1），不发出撤销写请求 |

撤销前先做本地防呆：当前生效凭证（含 `IR_TOKEN`）就是目标 Key 时直接拒绝（`SELF_REVOKE_FORBIDDEN`，exit 1、零请求）；目标不在 Key 列表中返回 `NOT_FOUND`，同样不发撤销请求。

---

### 4.2 `ir investor` — 投资人管理

#### `ir investor list`

获取投资人列表（分页）。

```bash
ir investor list [--page N] [--page-size N] [--all]
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--page` | 1 | 页码 |
| `--page-size` | 20 | 每页数量 |
| `--all` | false | 获取全部记录 |

#### `ir investor create`

创建投资人。

```bash
ir investor create --code <代码> --name <姓名> --password <密码> [--phone <手机>] [--email <邮箱>] [--role <角色>]
```

| 参数 | 必填 | 默认值 | 说明 |
|------|:----:|:------:|------|
| `--code` | 是 | — | 投资人代码（唯一标识） |
| `--name` | 是 | — | 投资人姓名 |
| `--password` | 是 | — | 登录密码 |
| `--phone` | 否 | — | 手机号 |
| `--email` | 否 | — | 邮箱 |
| `--role` | 否 | viewer | 角色：`admin` / `viewer` |

#### `ir investor get`

查看投资人详情。

```bash
ir investor get <CODE>
```

#### `ir investor update`

更新投资人信息。

```bash
ir investor update <CODE> [--name <姓名>] [--role <角色>] [--phone <手机>] [--email <邮箱>] [--password <新密码>]
```

所有选项参数均可选，仅更新传入的字段。

#### `ir investor delete`

删除投资人。

```bash
ir investor delete <CODE> --yes
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--yes` | false | 必传。不带 `--yes` 时拒绝执行（`CONFIRM_REQUIRED`，退出码 1，不调用后端接口） |

> **约束**：投资人仍持有份额（`InvestorHolding.shares > 0`）时禁止删除。

---

### 4.3 `ir portfolio` — 组合管理

#### `ir portfolio list`

获取组合列表。

```bash
ir portfolio list [--status <状态>] [--page N] [--page-size N] [--all]
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--status` | — | 按状态过滤：`draft` / `active` / `closed` |
| `--page` | 1 | 页码 |
| `--page-size` | 20 | 每页数量 |
| `--all` | false | 获取全部 |

#### `ir portfolio create`

创建组合（初始状态为 `draft`）。

```bash
ir portfolio create --code <代码> --name <名称> [--description <描述>] [--display-config <JSON>] [--kind <nav|ledger>] [--owner-investor-code <投资人代码>]
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--display-config` | — | 持仓明细二级组合键维度子集 JSON 对象，值为逗号分隔维度名，如 `'{"ASSET_STOCK": "region,segment"}'`（单值=单元素子集，如 `'{"ASSET_STOCK": "style"}'`；不配该键=默认子集；issue #144/#915） |
| `--kind` | nav | 组合类型：`nav`=净值型（默认）/ `ledger`=平台市值台账型（issue #905）；创建后不可改 |
| `--owner-investor-code` | — | 台账型归属投资人代码（`ledger` 必填、`nav` 禁填；issue #905）；创建后不可改 |

#### `ir portfolio get`

查看组合详情。

```bash
ir portfolio get <CODE>
```

#### `ir portfolio update`

更新组合信息。

```bash
ir portfolio update <CODE> [--name <名称>] [--description <描述>] [--display-config <JSON>]
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--display-config` | — | 持仓明细二级组合键维度子集 JSON 对象，值为逗号分隔维度名，如 `'{"ASSET_STOCK": "region,segment"}'`（单值=单元素子集；不配该键=默认子集；issue #144/#915）；清空配置请用 `--json '{"display_config": null}'` |

#### `ir portfolio close`

关闭组合。

```bash
ir portfolio close <CODE> --yes
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--yes` | false | 必传。不带 `--yes` 时拒绝执行（`CONFIRM_REQUIRED`，退出码 1，不调用后端接口） |

> **约束**：只有 `active` 组合可关闭（#820 收紧：`draft` 关闭返回 422 `PORTFOLIO_NOT_ACTIVE`，误建空壳应直接 `ir portfolio delete` 而非经 close 绕行）；存在 pending 状态的申购/赎回或调仓交易时禁止关闭。关闭可经 `ir portfolio reactivate` 回退，但仍纳入确认门槛以统一破坏性命令口径（#629）。

#### `ir portfolio reactivate`

重新激活已关闭的组合。

```bash
ir portfolio reactivate <CODE>
```

> **约束**：仅 `closed` 状态可激活。

#### `ir portfolio activate`

手动激活台账型组合（`draft`→`active`，绕开申购激活路径；issue #905）。

```bash
ir portfolio activate <CODE>
```

> **约束**：仅台账型（`kind=ledger`）`draft` 组合可激活；净值型调用返回 422 `PORTFOLIO_KIND_NOT_ALLOWED`（净值型激活仍由首笔申购确认驱动），非 `draft` 态返回 422 `INVALID_STATUS`。

#### `ir portfolio delete`

删除空壳组合（`draft` 或 `closed`，不可恢复）。

```bash
ir portfolio delete <CODE> --yes
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--yes` | false | 必传。不带 `--yes` 时拒绝执行（`CONFIRM_REQUIRED`，退出码 1，不调用后端接口） |

> **约束**（issue #820，扩围口径由维护者 2026-11-05 定案）：放行条件是「状态为 `draft` 或 `closed` **且** 没有任何关联记录（申赎、调仓、持仓/市值快照、投资人份额、手动市值、份额事件）」。两个条件都不满足时分别返回 409 `PORTFOLIO_NOT_DELETABLE`（状态不对，即 `active`）与 409 `PORTFOLIO_HAS_DEPENDENT_DATA`（`details.dependencies` 点名的表仍有行）；不级联删除，`active` 组合一律先走生命周期（清账后 `close`）而不是删除。撤销首笔申购确认会把组合退回 `draft` 而申赎行仍在，因此「是草稿」不等于「是误建空壳」——删除前用 `ir portfolio context <CODE>` 侦察。删除成功后同一 code 可立即重建。

#### `ir portfolio nav-history`

查看组合净值历史。

```bash
ir portfolio nav-history <CODE> [--start-date YYYY-MM-DD] [--end-date YYYY-MM-DD]
```

返回单层数组，每行包含：`snapshot_date`、`unit_price`（单位净值）、`total_value`（总资产）、`total_shares`（总份额），按日期升序。

```json
{
  "ok": true,
  "data": [
    {"snapshot_date": "2025-01-06", "unit_price": 1.0, "total_value": 100000.0, "total_shares": 100000.0},
    {"snapshot_date": "2025-01-07", "unit_price": 1.01, "total_value": 101000.0, "total_shares": 100000.0}
  ]
}
```

#### `ir portfolio returns`

查看组合收益率。

```bash
ir portfolio returns <CODE>
```

返回数据包含：`cumulative_return`（累计收益率 %）、`annualized_return`（年化收益率 %）、`initial_nav`、`current_nav`、`holding_days`。

> **前提**：需要至少 2 条快照记录。

#### `ir portfolio cash-flow`

查看组合资金流。

```bash
ir portfolio cash-flow <CODE>
```

返回数据包含：`total_inflow`（总申购金额）、`total_outflow`（总赎回金额）、`net_inflow`（净流入）。

#### `ir portfolio context`

操作前侦察聚合命令，一次返回组合详情/快照状态/实时可用现金/pending 申赎交易。

```bash
ir portfolio context <CODE>
```

---

### 4.4 `ir position` — 持仓管理

#### `ir position list`

查看持仓（默认取每只产品的最新快照）。

```bash
ir position list --portfolio-code <组合代码> [--snapshot-date YYYY-MM-DD] [--page N] [--page-size N]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--portfolio-code` | 是 | 组合代码 |
| `--snapshot-date` | 否 | 指定快照日期，不传则取最新 |

#### `ir position available-cash`

查看组合可用现金（实时计算，非快照数据）。

```bash
ir position available-cash --portfolio-code <组合代码> [--platform-code <平台代码>]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--portfolio-code` | 是 | 组合代码 |
| `--platform-code` | 否 | 只统计该现金平台（缺省为组合合计）。用于核对买入扣款/卖看到账平台的现金是否够（#526） |

> 口径固定为**今日**（后端 `as_of_date = today`），不能查历史某日的可用现金；在途资金计市值不计可用现金，见 `docs/reference/business-constraints.md`「现金账本」。

#### `ir position available-shares`

查看产品可用份额（实时计算）。

```bash
ir position available-shares --portfolio-code <组合代码> --product-code <产品代码> [--market <市场>]
```

#### `ir position update-cash`

更新非净值类现金的当日可用现金：写入 `manual_market_value`（按 (组合, 平台, 日期) 绝对替换），**不直接写快照表 `portfolio_position`**。更新日 ≤ 最新快照日（已写入快照）时拒绝 `SNAPSHOT_DEPENDENCY`（422），须先在快照管理删除该日及之后的快照；响应字段 `requires_snapshot_regen` 仅为兼容保留、恒为 false（#976；原「写入后重算」形态已退役）。更新日晚于最新快照日仅表示**待生效**，不保证必然生效——该平台当日需已有 CASH 持仓行、且更新日与最新快照日之间能逐交易日连续生成，语义见 `docs/reference/business-constraints.md#rule-cash`。金额闸门：`0 ≤ --cash-amount ≤ 99999999999.9999`（列 Numeric(15,4) 只有 11 位整数；**可接受的最大值按分为 `99999999999.99`**——填到列容量本身会被「量化到分后超界」那道拒；0 = 清空当日现金；负值、非有限数或超上限拒绝 `INVALID_AMOUNT`，#644）。

```bash
ir position update-cash <PORTFOLIO_CODE> --platform-code <平台代码> --cash-amount <金额> [--update-date YYYY-MM-DD]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--platform-code` | 是 | 所属平台代码 |
| `--cash-amount` | 是 | 现金金额（绝对值，作为当日该平台可用现金） |
| `--update-date` | 否 | 更新日期（默认今天，必须是交易日） |

> 同日该平台存在已确认 CASH 交易时，响应 `warnings` 非空（覆盖层优先级高于当日交易，会压制其效果，不阻断写入）。

#### `ir position list-cash-overrides`

查询现金更新记录（`manual_market_value` 的 CASH 行，issue #88），返回 `market_value` / `created_by` / `created_at` / `updated_at`（`computed_value` 已随迁移 0030 退役）。

```bash
ir position list-cash-overrides --portfolio-code <组合代码> [--platform-code <平台>] [--start-date YYYY-MM-DD] [--end-date YYYY-MM-DD]
```

#### `ir position delete-cash`

撤销（删除）现金更新记录（issue #88 / #976）：硬删除该行 + 留 `ACTION_DELETE` 审计，不可恢复；该日可用现金回退到更新前值。更新日 ≤ 最新快照日（已写入快照）时拒绝 `SNAPSHOT_DEPENDENCY`（422），须先删除该日及之后的快照。无对应记录返回 `MANUAL_OVERRIDE_NOT_FOUND`。

```bash
ir position delete-cash --portfolio-code <组合代码> --platform-code <平台> --update-date YYYY-MM-DD
```

---

### 4.5 `ir sub` — 申购赎回管理

#### `ir sub list`

获取申购赎回列表。

```bash
ir sub list [--portfolio-code <组合>] [--investor-code <投资人>] [--status <状态>] [--type <类型>] \
  [--platform-code <平台>] [--apply-date-start YYYY-MM-DD] [--apply-date-end YYYY-MM-DD] \
  [--confirm-date-start YYYY-MM-DD] [--confirm-date-end YYYY-MM-DD] [--page N] [--page-size N] [--all]
```

| 参数 | 说明 |
|------|------|
| `--status` | 状态过滤（`pending`/`confirmed`/`cancelled`） |
| `--type` | 类型过滤（`subscribe`/`redeem`） |
| `--platform-code` | 交易平台过滤 |
| `--apply-date-start` / `--apply-date-end` | 申请日期区间（闭区间；`start > end` 返回 422） |
| `--confirm-date-start` / `--confirm-date-end` | 确认日期区间（闭区间；对 pending 记录命中**预计确认日**） |

#### `ir sub create`

创建申购或赎回。

```bash
# 申购（按金额）
ir sub create --portfolio-code <组合> --investor-code <投资人> --type subscribe --amount <金额> --apply-date YYYY-MM-DD [--notes <备注>]

# 赎回（按份额）
ir sub create --portfolio-code <组合> --investor-code <投资人> --type redeem --shares <份额> --apply-date YYYY-MM-DD [--notes <备注>]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--portfolio-code` | 是 | 组合代码 |
| `--investor-code` | 是 | 投资人代码 |
| `--type` | 是 | `subscribe`（申购）或 `redeem`（赎回） |
| `--amount` | 申购时必填 | 申购金额（必须 > 0） |
| `--shares` | 赎回时必填 | 赎回份额（必须 > 0；先量化到 2 位小数再校验，不可超过可用份额） |
| `--apply-date` | 是 | 申请日期（必须是交易日） |
| `--notes` | 否 | 备注 |
| `--allow-duplicate` | 否 | 跳过重复申赎检测；后端报 `DUPLICATE_SUBSCRIPTION` 且确需重复录入时使用 |

> **业务规则**：
> - 申请日期必须是交易日
> - 组合状态必须为 `active` 或 `draft`
> - 赎回份额先量化到 2 位小数（四舍五入），再与投资人可用份额精确比较，超出则拒绝

#### `ir sub get`

查看申购赎回详情。

```bash
ir sub get <ID>
```

#### `ir sub confirm`

确认申购赎回。

```bash
ir sub confirm <ID> [--confirm-date YYYY-MM-DD] [--unit-price <净值>]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--confirm-date` | 否 | 确认日期（默认自动计算下一交易日） |
| `--unit-price` | 视情况 | 确认净值 |

> **业务规则**：
> - 仅 `pending` 状态可确认
> - **首次申购**：净值固定为 `1.0000`，无需提供 `--unit-price`，同时自动将组合从 `draft` 激活为 `active`
> - **首窗申购**（issue #179）：申请日无快照且当日无任何已到账申购资金时同样按 `1.0000` 计价（覆盖首日多平台/分笔申购）；已有资金到账则需先生成申请日快照，否则报 `NAV_NOT_AVAILABLE`
> - **乱序补录闸门**（issue #179）：确认日早于组合首笔到账日（`started_at`）报 `CONFIRM_BEFORE_STARTED`，需先 unconfirm 首笔申购后依序重录
> - **非首次申购/赎回**：净值取申请日组合快照，快照未生成时报 `NAV_NOT_AVAILABLE`

#### `ir sub cancel`

取消申购赎回（仅 `pending` 状态可操作）。

```bash
ir sub cancel <ID>
```

#### `ir sub unconfirm`

取消确认，将 `confirmed` 状态回退为 `pending`。

```bash
ir sub unconfirm <ID>
```

> - 确认日及之后已有快照时报 `SNAPSHOT_DEPENDENCY`，需先删除对应快照
> - **负现金防护**（issue #203）：unconfirm 不再因平台现金已被消耗而拦截（原 #180 守卫已移除）；负现金改在消费点拦截——赎回确认时平台可用现金不足报 `INSUFFICIENT_CASH`，快照生成时现金为负报 `NEGATIVE_CASH`
> - **状态回退**（issue #180）：回退后组合 `started_at` 重算为现存最小确认日；无任何确认申购时组合回退 `draft`（`closed` 组合保持 `closed`）

#### `ir sub update`

编辑申赎（仅 `pending` 可改，`confirmed` 需先 `unconfirm`）。

```bash
ir sub update <ID> [--amount <金额>] [--shares <份额>] [--unit-price <净值>] \
  [--platform-code <平台>] [--apply-date YYYY-MM-DD] [--notes <备注>]
```

> - 改 `--apply-date` 时后端校验交易日 + 确认日晚于最新快照日（#495 起申请日 == 最新快照日当天放行），并自动重算预计确认日（T+1，issue #202）
> - 字段按类型收口（与创建同口径）：申购仅可改 `--amount`、赎回仅可改 `--shares`，错位报 `INVALID_PARAM`（PR #204 评审）
> - 赎回改份额与创建同口径：先量化 2 位再与可用份额精确比较（加回本条自身 pending 旧份额）

---

### 4.6 `ir trade` — 调仓交易管理

#### `ir trade list`

获取调仓交易列表。

```bash
ir trade list [--portfolio-code <组合>] [--status <状态>] [--type <类型>] \
  [--product-code <产品>] [--market <市场>] [--platform-code <平台>] \
  [--trade-date-start YYYY-MM-DD] [--trade-date-end YYYY-MM-DD] \
  [--confirm-date-start YYYY-MM-DD] [--confirm-date-end YYYY-MM-DD] [--page N] [--page-size N] [--all]
```

| 参数 | 说明 |
|------|------|
| `--status` | 状态过滤（`pending`/`confirmed`/`cancelled`） |
| `--type` | 类型过滤（`buy`/`sell`） |
| `--product-code` | 产品过滤（单独使用时跨市场全匹配，LOF 一码多市场均命中） |
| `--market` | 市场过滤（与 `--product-code` 组合为精确过滤） |
| `--platform-code` | 交易平台过滤 |
| `--trade-date-start` / `--trade-date-end` | 交易日期区间（闭区间；`start > end` 返回 422） |
| `--confirm-date-start` / `--confirm-date-end` | 确认日期区间（闭区间；对 pending 记录命中**预计确认日**） |

> **说明**：基金腿响应带只读派生字段 `cash_platform_code` / `cash_confirm_date`（买入=扣款平台/现金日 T；卖出=CASH 到账腿的到账平台/到账日 A）。无配对现金腿时（如待确认卖出）为 `null`，CASH 腿自身不回填。
>
> 列表另带只读派生对象 `paired_leg`（issue #719，非 DB 列）：同一 `transfer_group` 内的**对手腿**快照（`id`/`product_code`/`market`/`product_name`/`display_code`/`platform_code`/`trade_type`/`shares`/`amount`/`price`/`fee`/`confirm_date`/`status`），方向不限（基金腿↔现金腿、平台间转移的两条现金腿互指）。它与 `cash_*` 的分工：`cash_*` 只讲基金腿→现金腿的平台与日期（#493 历史契约），`paired_leg` 给**任意锚点行**补对手腿的完整读侧信息，两者并存不互写。
>
> **它是「补信息」不是「补行」**：对手腿被本页筛选条件（`--product-code` / `--market` / `--products` / `--platform-code` / `--status`）挡掉时仍会回填，但**不并入 `items`**，因此 `total`、页数、排序键与不加该字段时逐字一致（排序键 = `组锚点日期 desc, transfer_group, id desc`，2026-10-20 起 #734；锚点定义、按组分页下同组两腿恒同页、与筛选区间解耦的代价等完整口径由[业务规则·调仓交易读侧](../docs/reference/business-constraints.md#rule-trade-read)单点持有，此处不复述）。`paired_leg.id` 就是真实 trade 行 id，同组对手腿恰好也在本页时，消费方应以此识别「真实行优先、派生兜底」，勿重复渲染。以下三种情况恒为 `null`：申赎配对的 `sub_` 组现金腿（对手方是 subscription 记录而非 trade 行）、`transfer_group` 为空串的行（列 NOT NULL、历史 NULL 已由迁移回填为 `legacy_{id}`，正常写入路径不产生，读侧仍作防御）、组内行数不等于 2 的异常组。
>
> **分页按组切（2026-10-22 起 #752）**：`--page` / `--page-size` 语义不变（`page_size` 仍是**行**数、`total` 仍是**行**数，故 `--all` 的收尾条件不变），但页边界不再落进组内——装满 `page_size` 行时若下一行是同组剩余腿，**整组一起带上**，下一页从该组之后开始。因此一页可能比 `page_size` 多出行（两腿组最多 +1 行），末页也可能短于 `page_size`；同组两腿恒同页 ⇒ 消费方不必再靠 `paired_leg` 跨页拼一笔卖出（它退为筛选把对手腿挡掉时的兜底）。判页数用 `meta.total_pages`（后端按组边界折算，**不等于** `ceil(total / page_size)`；`0` = 筛选后无匹配行），`meta.total_groups` 是过滤后的组数（`transfer_group` 为空串的行各自独立成组），`meta.has_more` 同样按 `page < total_pages` 判——末页即使多带了同组剩余腿也是 `false`。

#### `ir trade create`

创建买入/卖出交易（#493 起两条腿的状态与生效日**可以不同步**）。

```bash
# 买入：创建即扣款（配对 CASH sell 腿直接 confirmed，现金日 = 下单日 T），基金份额待确认
ir trade create --portfolio-code <组合> --product-code <产品> [--market <市场>] \
  --type buy --actual-amount <实际金额> --fee <手续费> --price <价格> \
  --trade-date YYYY-MM-DD --platform-code <平台> [--cash-platform-code <扣款平台>] [--shares <份额>] [--notes <备注>]

# 卖出：只建基金腿，创建期不接受到账信息
ir trade create --portfolio-code <组合> --product-code <产品> [--market <市场>] \
  --type sell --shares <份额> --trade-date YYYY-MM-DD [--actual-amount <实际金额>] \
  [--fee <手续费>] --platform-code <平台> [--notes <备注>]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--portfolio-code` | 是 | 组合代码（必须为 `active` 状态） |
| `--product-code` | 是 | 产品代码 |
| `--market` | 否 | 市场类型：`CN_OTC` / `CN_EXCHANGE` / `HK_MUTUAL`；省略时自动解析，一码多市场（如 LOF）返回 `MARKET_AMBIGUOUS`，需显式指定 |
| `--type` | 是 | `buy`（买入）或 `sell`（卖出） |
| `--actual-amount` | 买入时必填、卖出可选 | 实际金额（方向敏感）：买入=含费现金支出（必须 > 0，不超过扣款平台可用现金）；卖出=到手净额（#190 起为纯派生量，有价格时按 `shares×price−fee` 推导，显式传入仅作对账校验，对不上报 `AMOUNT_MISMATCH`） |
| `--amount` | 否 | 与 `--actual-amount` 同义（`--actual-amount` 优先）；卖出时仅作对账校验 |
| `--fee` | 否（默认0） | 手续费 |
| `--price` | 场内必填 | 交易价格；场内（CN_EXCHANGE）必填；任意市场显式传价均须为正数（`MISSING_OR_INVALID_PRICE`）；卖出传价将按 `shares×price` 推导金额（场内对账超差报 `AMOUNT_MISMATCH`，场外仅推导展示不强对账，确认时仅与 T 日净值做一致性校验，不覆盖净值） |
| `--shares` | 卖出时必填 | 卖出份额（必须 > 0；先量化到 2 位小数再校验，不超过可用份额） |
| `--platform-code` | 是 | 平台代码（必须已存在，缺失报 `PLATFORM_REQUIRED`、不存在报 `PLATFORM_NOT_FOUND`） |
| `--cash-platform-code` | 否 | **仅买入**：扣款平台（issue #91），缺省同基金腿平台；买入可用现金按扣款平台校验。卖出创建时传它会被 CLI 前置拒绝（`CASH_PLATFORM_NOT_ALLOWED`），到账平台改在 `confirm` 传入 |
| `--trade-date` | 是 | 交易日期（必须是交易日） |
| `--notes` | 否 | 备注 |

> **业务规则**（#493 单腿确认）：
> - **买入创建即扣款**：配对 CASH sell 腿直接 `confirmed`、现金日 = 下单日 T；基金腿仍 `pending` 等 T+1/T+2 确认。创建当日的快照不再被 pending 交易阻断——现金已实扣，等额记在途（`IN_TRANSIT_BUY`），基金份额未入账。
> - **卖出创建只建基金腿**：到账平台与到账日在 `confirm` 录入，创建期不保存「未来到账意图」。传入 `--cash-platform-code` / `cash_confirm_date` 分别返回 `CASH_PLATFORM_NOT_ALLOWED` / `CASH_CONFIRM_DATE_NOT_ALLOWED`。
> - **`--confirm` 快捷链**：创建成功后立即确认。卖出不需要「C = T」，缺省 **A = C、到账平台同基金腿平台**；要自定义到账信息时走「先 `create` 再 `confirm`」两步。确认**返回业务错误**（exit 1）时，错误 JSON 携带 `error.details.created_trade_id`——买入创建即扣款，**切勿因为确认失败而重建**，用该 id 修复问题后重新 `confirm`。**该逃生口只覆盖「创建成功 + 确认被后端拒绝」**：若确认在网络上超时/断连（exit 3），CLI 拿不到任何响应、自然也没有 `created_trade_id`，此时**先 `ir trade list --portfolio-code X` 查明这笔是否已创建**再决定动作，不要直接重跑 `create`。
> - 买入的 `cash_confirm_date` 固定为下单日 T，创建期显式传其他值返回 `CASH_CONFIRM_DATE_NOT_ALLOWED`。

#### `ir trade get`

查看交易详情。

```bash
ir trade get <ID> --portfolio-code <组合>
```

> 须带 `--portfolio-code` 做归属校验（#789）：按 `(id, portfolio_code)` 查询，跨组合与不存在的 id 同返 404。响应与 `ir trade list` 同形——含只读派生 `product_name` / `display_code` / `paired_leg`（#719 对手腿只读快照）与基金腿的 `cash_platform_code` / `cash_confirm_date`；无配对现金腿或无对手 trade 行（`sub_` 申赎腿等）时相应字段为 `null`。

#### `ir trade preview`

确认前预览：返回真实确认将写入的净值/份额/金额与有效现金平台/日期，不落库（与 `confirm` 共用同一计算实现，预览 == 真实确认）。

```bash
ir trade preview <ID> [--confirm-date YYYY-MM-DD] [--price <价格>] \
  [--cash-platform-code <到账平台>] [--cash-confirm-date <到账日>]
```

> **说明**：
> - 仅 `pending` 状态可预览，否则返回 `INVALID_STATUS`
> - 输出 `trade`（当前交易）+ `preview`（将写入的 price/shares/amount/actual_amount/fee/confirm_date/nav_date/is_otc_nav_fund/**cash_platform_code/cash_confirm_date**）+ `paired_cash_amount`（配对 CASH 腿将同步/新建的金额）
> - `preview.cash_platform_code` / `preview.cash_confirm_date` 是**本次有效**的现金平台/现金日（买 = 扣款平台/T；卖 = 到账平台/A 缺省 C），与 `trade` 内已经存在的现金腿信息区分；`trade.paired_leg` 在预览响应里恒为 `null`（只 list 端点填充）
> - **零写入**：预览不构腿、不改 ORM、不写审计
> - 场外基金 T 日净值缺失返回 `MISSING_NAV`；传入 `--price` 与净值不一致返回 `PRICE_NAV_MISMATCH`
> - 预览为时点快照，核对无误后执行 `ir trade confirm <ID>`

#### `ir trade confirm`

确认交易（自动获取净值；确认间隔取产品落库的 `confirm_days`）。卖出的到账平台/到账日在**此**录入。

```bash
ir trade confirm <ID> [--confirm-date YYYY-MM-DD] [--price <价格>] [--sync-nav] \
  [--cash-platform-code <到账平台>] [--cash-confirm-date <到账日>]
```

| 参数 | 说明 |
|------|------|
| `--cash-platform-code` | **仅卖出**：到账平台，缺省同基金腿平台；买入传它且与创建时扣款平台不一致返回 `CASH_PLATFORM_NOT_ALLOWED` |
| `--cash-confirm-date` | **仅卖出**：到账日 A，缺省 = 基金确认日 C（即确认当天到账）；必须晚于最新快照日对应的校验随组级快照保护执行。买入传它且 ≠ 下单日 T 返回 `CASH_CONFIRM_DATE_NOT_ALLOWED` |

> **业务规则**：
> - 仅 `pending` 状态可确认
> - 确认日期根据产品落库的 `confirm_days` 自动计算（普通场外基金 T+1，场外 QDII 通常 T+2），不在确认时按 `is_qdii` 二次推断
> - 场外净值型产品（OEF/LOF + CN_OTC/HK_MUTUAL）**一律**从 `PriceRecord` 获取交易日（T 日）净值重算 shares/amount，缺失报 `MISSING_NAV`——QDII / 互认基金也不例外
> - issue #228：快照估值侧的滞后取价（`nav_lag_days`）与确认侧正交，确认恒取 T 日净值
> - `--price`：场外基金仅用于与 T 日净值一致性校验（不一致报 `PRICE_NAV_MISMATCH`，不覆盖净值）；场内基金作为覆盖成交价
> - `--sync-nav`（issue #90）：命中 `MISSING_NAV` 时自动回填该标的历史净值后重试一次（会访问外部数据源），同步后仍缺失则照常报 `MISSING_NAV`
> - **卖出确认时新建 CASH buy 到账腿**：`status=confirmed`（即使到账日在未来）、`trade_date` = 基金确认日 C、`confirm_date` = 到账日 A；C 起到账日前的快照该笔记 `IN_TRANSIT_SELL`（不计入可用现金），到账日快照起转为 CASH
> - **买入确认**核验既有扣款腿的状态与金额：不一致且扣款日未被快照消费时才校正，已消费则阻断（提示先删快照）
> - **confirmed ≠ 现金当天可用**：`confirmed` 只表示已记账；买入扣款当日即减少可用现金，卖出到账在 A 日（含未来日）才增加可用现金
> - **调仓不参与快照自动确认**（#493 决策 6 / #471）：到期未确认会阻断快照推进（`PENDING_TRANSACTIONS_EXIST`），须人工 `confirm`

#### `ir trade cancel`

取消交易。

```bash
ir trade cancel <ID>
```

> **约束**：仅 `pending` 状态且非场内交易（`CN_EXCHANGE`）可取消；整组回退（含配对 CASH 腿）；组内任一腿确认日及之后已有快照返回 `SNAPSHOT_DEPENDENCY`，需先删快照。

#### `ir trade unconfirm`

取消确认，将 `confirmed` 状态回退为 `pending`。

```bash
ir trade unconfirm <ID>
```

> **约束**：仅 `confirmed` 状态可取消确认；组内任一腿确认日及之后已有快照返回 `SNAPSHOT_DEPENDENCY`，需先删快照。
> **分组差异（#493）**：买入组——基金腿回 `pending`，配对 CASH 扣款腿**保持 `confirmed`**（扣款既成事实，日期金额不动）；卖出组——基金腿回 `pending`，配对 CASH 到账腿**被删除**，回到「未创建」态，再次确认时按新的到账平台/到账日重建。

#### `ir trade update`

编辑交易（仅 `pending` 状态可改，`confirmed` 需先 `unconfirm`；`cancelled` 不可改）。

```bash
ir trade update <ID> [--shares <份额>] [--amount <金额>] [--price <价格>] \
  [--fee <手续费>] [--actual-amount <实际金额>] [--trade-date YYYY-MM-DD] [--notes <备注>]

# 已确认卖出的窄例外：只改到账日（可配合 --notes）
ir trade update <ID> --cash-confirm-date YYYY-MM-DD [--notes <备注>]
```

| 参数 | 说明 |
|------|------|
| `--amount` / `--actual-amount` | 实际金额，两参同义（`--actual-amount` 优先）：buy=含费现金支出（联动 `actual_amount=X`、`amount=X−fee`、CASH 腿=X）；sell 有价格时与创建同口径（#190）：按 shares×price 重推导、显式金额仅作对账（场内超差报 `AMOUNT_MISMATCH`），无价格占位单仍输入为准（联动 `actual_amount=X`、`amount=X+fee`、CASH 腿=X） |
| `--shares` | 卖出份额（先量化到 2 位小数再校验，不超过可用份额） |
| `--price` / `--fee` / `--notes` | 直改字段；仅改这些字段不触发可用量校验 |
| `--trade-date` | 新交易日期（必须是交易日且晚于最新快照日，非交易日直接报错不静默滚交易日；联动重算 confirm_date 并同步 CASH 腿） |
| `--cash-confirm-date` | **仅已确认卖出**：修正到账日（同步配对 CASH 到账腿的 `confirm_date`），可同时传 `--notes`；混入任何其他字段整体拒绝、不部分应用；显式传 null 拒绝；组内任一腿确认日及之后已有快照返回 `SNAPSHOT_DEPENDENCY`；无配对 CASH 腿返回 `CASH_LEG_MISSING`（先 `unconfirm` 再重新确认并录入到账信息）。**pending 交易传它返回 `INVALID_PARAM`**（买入扣款日固定下单日、卖出到账日在确认时录入） |

> **业务规则**（issue #182，与创建同口径校验）：
> - 改金额/份额/日期时实时校验可用量：buy 按扣款平台可用现金、sell 按可用份额（均加回自身旧值，买入扣款腿含已 confirmed 的自身扣款），不足返回 `INSUFFICIENT_CASH` / `INSUFFICIENT_SHARES`
> - 编辑成与另一笔交易撞自然键（同组合/产品/市场/平台/方向/交易日且金额或份额相同）返回 `DUPLICATE_TRADE`，无 `allow_duplicate` 逃生口
> - CASH 腿（配对现金腿）仅允许改 `--notes`，其余字段返回 `CASH_TRADE_FORBIDDEN`；调仓 CASH 腿的财务字段只能由基金腿驱动
> - **组级快照保护（#493）**：组内任一腿确认日及之后已有快照时，pending 交易的财务修改、cancel/delete/unconfirm 一律拒绝（`SNAPSHOT_DEPENDENCY`），提示先删该日及之后快照；`--notes` 等非会计更新不受保护约束
> - 校验失败零部分写入，交易保持原值

---

### 4.7 `ir share-event` — 份额变动事件管理

管理分红、再投资、拆合股等份额变动事件。自动发现的 `dividend_pending` 表示“分红方式待定”，用 `preview` / `confirm` 的候选参数选择现金或再投资（#775）；人工 `create` 仍使用下表六种类型。完整业务规则见[份额变动事件切片](../docs/rules/rule-event.md)（入口锚点 [business-constraints.md#rule-event](../docs/reference/business-constraints.md#rule-event)；日期与同日形态另见[事件日期规则](../docs/rules/rule-event-dates.md)）。

#### `ir share-event list`

获取事件列表。默认原样输出响应字段，含可空 `cash_pay_date` 与 `share_confirm_date`；可用 `--fields id,ex_date,cash_pay_date,share_confirm_date` 筛选输出。

```bash
ir share-event list [--portfolio-code <组合>] [--page N] [--page-size N] [--all]
```

#### `ir share-event create`

创建份额变动事件。

```bash
ir share-event create \
  --portfolio-code <组合> --product-code <产品> --market <市场> \
  --event-type <事件类型> \
  --ex-date YYYY-MM-DD --entitlement-date YYYY-MM-DD \
  [--platform-code <平台>] [--cash-pay-date YYYY-MM-DD] [--share-confirm-date YYYY-MM-DD] \
  [--entitlement-shares N] [--shares-before N] [--shares-change N] [--shares-after N] \
  [--ratio N] [--div-cash N] [--reinvest-nav N] [--cash-change N] \
  [--event-source <来源>] [--notes <备注>] [--force-cover] [--allow-duplicate]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--portfolio-code` | 是 | 组合代码 |
| `--product-code` | 是 | 产品代码 |
| `--market` | 是 | 市场类型 |
| `--event-type` | 是 | 事件类型（见下表） |
| `--ex-date` | 是 | 除息日（**必须是产品市场日历的交易日**：HK_MUTUAL 按 HKEX，其余按 SSE，#784；默认须 > 权益登记日；`reinvest_dividend` 设了 `--share-confirm-date`、或 `cash_dividend` 时允许等于权益登记日（同日登记/除息，#743/#765）。`dividend_pending` 仍要求严格大于——方式未定无适用日期可作闸门/派生键，同日待定分红留给 #766）。不再兼任再投资份额应用日：份额按 `share_effective_date`（设了确认日取确认日，否则取除息日）应用 |
| `--entitlement-date` | 是 | 权益登记日（基数日，**必须是产品市场日历的交易日**：HK_MUTUAL 按 HKEX，其余按 SSE，#784） |
| `--cash-pay-date` | 否 | 现金分红到账日（YYYY-MM-DD），仅 `cash_dividend` 可设；须不早于除息日，允许非交易日；省略或 JSON `null` 时按除息日到账。**同日登记/除息（`--entitlement-date == --ex-date`）时必填且须严格晚于除息日**（#765）——否则「确认需除息日快照做基数、快照又被闸门按到账日放行」互等死锁；缺失报 `INVALID_PARAM`、等于除息日报 `INVALID_DATE_ORDER`。ex_date 起至到账日前一日的快照计该笔分红在途（IN_TRANSIT_DIVIDEND，pending 与 confirmed 同口径派生，不计可用现金） |
| `--share-confirm-date` | 否 | 再投资份额确认日（YYYY-MM-DD），仅 `reinvest_dividend` 可设（其他类型传入报 `INVALID_PARAM`）；**必须是产品市场日历的交易日**（HK_MUTUAL 按 HKEX，其余按 SSE，#784；否则 `INVALID_SHARE_CONFIRM_DATE`）且**晚于除息日**（否则 `INVALID_DATE_ORDER`）；设置后才允许权益登记日 = 除息日（同日登记/除息），ex_date 起至确认日前一交易日的快照计该笔再投资应收（IN_TRANSIT_DIVIDEND 在途，不计可用现金）；未设时份额仍在除息日应用 |
| `--platform-code` | 视类型 | 平台级事件（cash_dividend/reinvest_dividend/forced_adjustment）必填 |
| `--entitlement-shares` | 否 | 权益登记日份额 |
| `--shares-before` | 否 | 变动前份额 |
| `--shares-change` | 否 | 变动份额 |
| `--shares-after` | 否 | 变动后份额 |
| `--ratio` | 否 | 比例（拆合股用） |
| `--div-cash` | 否 | 每份分红金额（> 0，仅 `cash_dividend` / `reinvest_dividend`；其他类型不校验）；0/负数 `INVALID_PARAM`（`details.field = "div_cash"`）；省略（NULL）放行，但折算侧按 0 处理 ⇒ 会产出「0 现金 / 0 份额」的空事件，见[业务规则·分红计算与免成本份额](../docs/rules/rule-event-dividend.md) |
| `--reinvest-nav` | 否 | 再投资净值（> 0，仅 `reinvest_dividend`）；省略则确认时取除息日数据源净值，填写仅作一致性校验（不一致 `PRICE_NAV_MISMATCH`）；0/负数 `INVALID_PARAM` |
| `--cash-change` | 否 | 现金变动 |
| `--event-source` | 否 | 事件来源 |
| `--notes` | 否 | 备注 |
| `--force-cover` | 否 | 平台覆盖不全时降为 warning（默认阻断） |
| `--allow-duplicate` | 否 | 跳过重复份额事件检测（后端报 `DUPLICATE_SHARE_EVENT` 且确需重复录入时使用；与 `--force-cover` 可同时使用） |

**事件类型：**

| 类型 | 说明 |
|------|------|
| `cash_dividend` | 现金分红 |
| `reinvest_dividend` | 红利再投资（仅场外份额：`market` 为 `CN_OTC` / `HK_MUTUAL`；场内份额只能现金分红，录入报 `INVALID_PARAM`） |
| `share_split` | 份额拆分 |
| `share_merge` | 份额合并 |
| `bonus_share` | 送股 |
| `forced_adjustment` | 强制调整 |

#### `ir share-event get`

查看事件详情，原样输出 `cash_pay_date` 与 `share_confirm_date`；未设置时保留 `null`，不将默认除息日填回响应字段。`confirmed_at`（确认时间）为已存在的 DB 列（#754 仅首次暴露到响应；未确认 / 已取消的事件为 `null`）；`dividend_amount`（红利金额）为读侧派生字段（非 DB 列）：仅 confirmed 的现金分红 / 红利再投资有值，其余（未确认、非分红类）为 `null`。

```bash
ir share-event get <ID>
```

#### `ir share-event update`

更新事件信息，不支持修改 `event_type`（也不要通过 `--json` 传入该字段）。待定分红只编辑公告公共字段（权益登记日、除息日、每份红利、备注），分红方式及适用日期通过 `preview` / `confirm` 候选参数提交。

```bash
ir share-event update <ID> [--ex-date YYYY-MM-DD] [--entitlement-shares N] [--ratio N] \
  [--div-cash N] [--reinvest-nav N] [--cash-change N] [--cash-pay-date YYYY-MM-DD] \
  [--share-confirm-date YYYY-MM-DD] [--notes <备注>]

# 清空到账日，恢复按除息日到账（同日登记/除息的现金分红不可清空——到账日必须严格晚于除息日，#765）
ir share-event update <ID> --json '{"cash_pay_date":null}'

# 清空再投资份额确认日，份额改按除息日应用（同日登记/除息的事件清空后须先把权益登记日改到除息日之前）
ir share-event update <ID> --json '{"share_confirm_date":null}'

# 清空再投资净值，确认时改取除息日数据源净值（存量 0 值须先清空才能确认）
ir share-event update <ID> --json '{"reinvest_nav":null}'

# 清空每份分红金额（存量 0/负值须改为正数或清空；界面编辑弹窗没有清空通道，只有这里能发显式 null）
ir share-event update <ID> --json '{"div_cash":null}'
```

> `--cash-pay-date` 仅用于现金分红，允许非交易日，须不早于除息日；省略不修改原值。`--share-confirm-date` 仅用于红利再投资，**必须为产品市场日历的交易日**（HK_MUTUAL 按 HKEX，其余按 SSE，#784）且晚于除息日，设置后才允许权益登记日 = 除息日；省略不修改原值，清空同样走 `--json` 显式 `null`，没有专用清空选项。`--div-cash` 省略不修改原值，按**合并后值**校验（> 0，仅 `cash_dividend` / `reinvest_dividend`），清空同样只能走 `--json` 显式 `null`；清空后确认会折出「0 现金 / 0 份额」的空事件，NULL 放行的后果边界见[分红规则](../docs/rules/rule-event-dividend.md)。pending 事件的再投资应收若已计入 ex_date 及之后的快照，修改（仅改备注除外）、取消、删除会被拒绝（`SNAPSHOT_DEPENDENCY`，须先删除该日及之后快照）。两者均无逐命令清空参数；已确认事件仍禁止直接修改，须先按原有快照保护规则取消确认。完整日期与现金生效规则见[事件日期规则](../docs/rules/rule-event-dates.md)。

#### `ir share-event delete`

删除事件。

```bash
ir share-event delete <ID> --yes
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--yes` | false | 必传。不带 `--yes` 时拒绝执行（`CONFIRM_REQUIRED`，退出码 1，不调用后端接口） |

> **破坏性操作**：物理删除该事件及其子记录；已确认事件删除后还须重算其生效日及之后的快照。

#### `ir share-event preview`

只读预览确认结果，不保存分红选择，也不同步外部净值。

```bash
ir share-event preview <ID> [--event-type <方式>] \
  [--cash-pay-date YYYY-MM-DD] [--share-confirm-date YYYY-MM-DD]
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--event-type` | 不传 | 仅 `cash_dividend` / `reinvest_dividend`；提供即提交完整候选；不传则沿用当前记录 |
| `--cash-pay-date` | 不传 | 现金分红到账日（YYYY-MM-DD），仅 `cash_dividend`；须与 `--event-type` 同传 |
| `--share-confirm-date` | 不传 | 再投资份额确认日（YYYY-MM-DD），仅 `reinvest_dividend`；须与 `--event-type` 同传 |

**preview / confirm 共用候选语义**：带 `--event-type` 就是完整候选，两个日期省略或 API `null` 均默认除息日，**不是局部修改**，不会保留旧日期；如需保留，必须显式传入适用日期。CLI 通过省略日期表达默认，不提供 `--json` 候选入口。不带类型不能单给日期，CLI 会中文报错且不发请求；非空的不适用日期交由后端拒绝。无候选时沿用当前记录，`dividend_pending` 无方式由后端报 `DIVIDEND_METHOD_REQUIRED`。

成功输出保留 `data.preview` 外壳与原计算字段；其中所有事件类型均含 `event_type`（string）、`cash_effective_date` / `share_effective_date`（YYYY-MM-DD），表示**本次预览**的类型和实际生效日，不从旧记录推断。预览是可选步骤，若先预览，确认时须携带相同候选参数。

#### `ir share-event confirm`

确认事件；可直接确认，无需先 preview，也不会先 GET 探测状态。

```bash
ir share-event confirm <ID> [--event-type <方式>] \
  [--cash-pay-date YYYY-MM-DD] [--share-confirm-date YYYY-MM-DD] [--sync-nav]
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--event-type` | 不传 | 仅 `cash_dividend` / `reinvest_dividend`；完整候选语义同上方 preview；待定分红必须选择 |
| `--cash-pay-date` | 不传 | 现金分红到账日（YYYY-MM-DD），仅 `cash_dividend`；须与 `--event-type` 同传，候选省略默认除息日。**例外（#765）**：事件为同日登记/除息时默认除息日非法，必须显式传严格晚于除息日的到账日（否则 `INVALID_PARAM` / `INVALID_DATE_ORDER`） |
| `--share-confirm-date` | 不传 | 再投资份额确认日（YYYY-MM-DD），仅 `reinvest_dividend`；须与 `--event-type` 同传，候选省略默认除息日 |
| `--sync-nav` | false | 红利再投资的除息日净值缺失（`MISSING_NAV`）时自动同步该产品自除息日起的净值并重试一次（会访问外部数据源）；同步失败或仍缺失照常报 `MISSING_NAV` |

不带候选保持原来的无 body POST；带候选以 JSON body 提交，`--sync-nav` 仍为 query 参数。选择仅在确认成功时保存。发生 `MISSING_NAV` 后，在原确认命令上追加 `--sync-nav`，或按错误中的产品与日期执行 `ir market sync` 回补；重试须保留原 `--event-type` 及日期参数，不能把待定分红改成无方式重试。

仅 `pending` 可确认，已确认事件改选须先按快照保护规则 `unconfirm`；日期、净值、在途及快照校验均由后端处理，详见[事件日期规则](../docs/rules/rule-event-dates.md)与[分红规则](../docs/rules/rule-event-dividend.md)。

#### `ir share-event cancel`

取消事件（仅 `pending` 状态可操作）。

```bash
ir share-event cancel <ID>
```

#### `ir share-event unconfirm`

取消确认事件（`confirmed` → `pending`）。

```bash
ir share-event unconfirm <ID>
```

> **约束**：仅 `confirmed` 状态可取消确认；`ex_date` 及之后已有快照则返回 `SNAPSHOT_DEPENDENCY`（需先删除对应快照）。基金级父记录会级联删除其拆分子记录后置 `pending`；子记录单独 unconfirm 会被拒绝（`CANNOT_UNCONFIRM_CHILD`）。

---

### 4.8 `ir market` — 市场数据

#### `ir market price`

查询产品价格数据。

```bash
ir market price <PRODUCT_CODE> <MARKET> [--start-date YYYY-MM-DD] [--end-date YYYY-MM-DD] [--limit N]
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--start-date` | — | 起始日期 |
| `--end-date` | — | 截止日期 |
| `--limit` | 50 | 最大返回条数（按日期降序） |

#### `ir market nav-coverage`

校验区间内净值同步覆盖情况（以交易日历为基准，列出缺失日期）。

```bash
ir market nav-coverage <PRODUCT_CODE> <MARKET> --start-date YYYY-MM-DD [--end-date YYYY-MM-DD]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--start-date` | 是 | 开始日期 |
| `--end-date` | 否 | 结束日期，默认今天 |

返回示例：

```json
{
  "ok": true,
  "data": {
    "product_code": "000300.OF",
    "market": "CN_OTC",
    "start_date": "2025-01-06",
    "end_date": "2025-01-10",
    "total_trading_days": 5,
    "synced_days": 4,
    "coverage": 0.8,
    "missing_dates": ["2025-01-08"],
    "registered_non_disclosure_dates": []
  }
}
```

> `coverage` = `synced_days / total_trading_days`；当 `total_trading_days` 为 0（区间内无交易日，或区间交易日全部被 `registered_non_disclosure_dates` 排除）时为 `null`。
>
> `registered_non_disclosure_dates`（#1198）：该产品已确认的**产品级非披露日取价例外**中，
> 落在本区间、落在盘点分母内（SSE 交易日）且该日仍无净值的日期——这些日期已同时从
> `missing_dates` 与 `total_trading_days` 中扣除，故恒满足
> `synced_days + len(missing_dates) == total_trading_days`；无例外时为空列表。
> 例外日已有净值的不排除也不列出（真实净值优先），候选 / 已驳回 / 已撤销的例外不生效，
> 未登记的缺口照报。

#### `ir market sync`

同步产品价格数据。**#856 起改调 `sync-history` 端点**（请求体可空）：不传日期即成立以来全量（上界为今天），传 `--start-date` / `--end-date` 限定区间，`end-date` 缺省为今天；`start-date` 晚于 `end-date` 时后端返回 400。此前无日期/单日期会命中 `PriceDataSyncRequest` 必填校验 422，现已修复。与 `ir market sync-history`（始终全量、不带请求体）的区别仅在于本命令可带区间。

```bash
ir market sync <PRODUCT_CODE> <MARKET> [--start-date YYYY-MM-DD] [--end-date YYYY-MM-DD]
```

#### `ir market sync-history`

同步产品全部历史数据（不设下界，上界为今天；原文误作「近 90 天」，实现自始传 `start_date=None`）。需限定区间改用 `ir market sync --start-date/--end-date`；单日/少数日期缺失的定点回补也用它（#698），不要拿本命令治单日缺口。港互认自 #651 起按 `TotalCount` 分页取净，历史不再封顶在最近 1000 行。

```bash
ir market sync-history <PRODUCT_CODE> <MARKET>
```

#### `ir market sync-all`

批量同步价格数据（异步任务，POST `/api/sync-jobs/price`；单 active 任务锁，已有 pending/running 任务时 409）。**#808 起 `--products` 真正限定范围**：此前缺省 scope 或按旧帮助写 `by-product` 都静默退化为全量同步。**#821 起 `scope=all` 携带清单在直连 API 层也 422**；`by_product` 清单在库内全部未命中时任务终态为 `failed`（`total=0`、`error_message` 说明未命中），不再记 `success`——用 `ir sync-job status <id>` 查看终态。**#831 起部分命中不再静默丢弃未命中条目**：未命中条目落明细（`ir sync-job details <id>` 可见 `status="miss"` 行）、计入任务 `skipped_count`，`error_message` 汇总「N 个条目库内未命中已跳过」（超长条目超出列宽时不落明细行，仅计数与汇总可见）；`total` 仍为命中数、终态仍按同步结果判定（命中部分全成功即 `success` 带上述留痕），miss 不计 `failed_count`。

```bash
ir market sync-all [--start-date YYYY-MM-DD] [--end-date YYYY-MM-DD] [--scope all|by_product] [--products code|market,...] [--data-source tushare|akshare]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--start-date` | 否 | 开始日期；不传为增量同步（回看最近 10 个交易日，#698） |
| `--end-date` | 否 | 结束日期 |
| `--scope` | 否 | 范围 `all` / `by_product`（旧写法 `by-product` 后端自动归一，未知值 422）；传 `--products` 且缺省时自动 `by_product`；显式 `--scope all` 与 `--products` 冲突、或显式 `by_product` 未带有效 `--products`，均报 `USAGE_ERROR`（exit 64）；直连 API 传 `scope=all` + 非空 `products` 同样 422（#821） |
| `--products` | 否 | 产品清单 `code|market,code|market`；条目须恰为两段且 code/market 去空格后非空，非法条目逐个 warning（stderr）跳过，**全部非法时报 `USAGE_ERROR`（exit 64）且不下发任务**；直连 API 时后端同样要求条目格式合法、`scope=by_product` 的 products 非空（否则 422）；条目合法但库内全部未命中时任务终态 `failed`（`total=0`，不再记 `success`，#821）；部分命中时未命中条目落 `miss` 明细并计入 `skipped_count`，`error_message` 汇总提示（#831） |
| `--data-source` | 否 | 数据源过滤（`tushare`/`akshare`，仅 `scope=all` 生效） |

---

### 4.9 `ir product` — 产品管理

> **代码口径（issue #705）**：库内 `code` 是**上游机器码**（tushare 带 `.SH`/`.SZ`/`.OF` 后缀，港互认为 10 位香港基金代码），它同时是全部接口的标识符。响应另带只读派生字段 `display_code`（人眼口径标准码：去后缀；港互认为 6 位内地销售码 `hk_sale_code`，映射不可得时回落原始码），产品行还带 `hk_sale_code`。**CLI 入参一律不归一化**：`--product-code` / `ir product get <CODE>` 等只认库内原始码——界面显示 `510300` 后照抄 `510300` 过滤会静默 0 命中，请从 `ir product list` 的 `code` 字段（或 `--fields code,display_code`）取值，不要用 `display_code` 当入参。唯一例外是**创建**港互认产品时可填 6 位内地销售码（见下）。

#### `ir product list`

获取产品列表。

```bash
ir product list [--product-type <类型>] [--include-virtual] [--page N] [--page-size N] [--all]
```

| 参数 | 说明 |
|------|------|
| `--product-type` | 按类型过滤：`ETF` / `OEF` / `LOF` / `CASH` / `IN_TRANSIT` |
| `--include-virtual` | 包含虚拟产品（CASH/IN_TRANSIT*）；#327 起后端默认排除虚拟产品，本旗标显式包含 |

#### `ir product create`

创建产品（`confirm_days` 显式传入优先；不传由后端按市场 + QDII 属性自动推导）。

```bash
ir product create --code <代码> --market <市场> --name <名称> --product-type <类型> \
  [--asset-class-code <资产类别>] [--confirm-days N] [--nav-lag-days N] [--is-qdii] [--data-source <数据源>] [--sync]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--code` | 是 | 产品代码（如 `000051.OF`）。`--market HK_MUTUAL` 时可填 6 位内地销售码（如 `968050`），后端按东财港基排名表解析为 10 位香港基金代码入库并回填 `hk_sale_code`；填 10 位码时反查销售码（反查失败不阻断创建，`hk_sale_code` 留空）。解析不到（不在排名表内，或排名表暂不可得——上游不可达 / akshare 未安装）返回 422 `HK_CODE_UNMAPPED`，不落库（#705） |
| `--market` | 是 | 市场：`CN_EXCHANGE` / `CN_OTC` / `HK_MUTUAL` |
| `--name` | 是 | 产品名称 |
| `--product-type` | 是 | 类型：`ETF` / `OEF` / `LOF` / `CASH` / `IN_TRANSIT` |
| `--asset-class-code` | 否 | 资产类别代码 |
| `--confirm-days` | 否 | 确认天数（#231/#236/#241）：显式传入优先（>=0；场内 `CN_EXCHANGE` 必须 0，否则 422 `INVALID_CONFIRM_DAYS`）；不传按下表推导 |
| `--nav-lag-days` | 否 | 快照估值取价滞后交易日数（issue #228）：默认 `0` 取当日净值，`N` 取前第 N 个交易日净值；场外 QDII / 香港互认基金填 `1` |
| `--is-qdii` | 否 | 是否为 QDII 产品（默认 false）；**纯展示标签**，仅在创建时参与 `confirm_days` 默认值推导，不影响快照取价 |
| `--data-source` | 否 | 数据源：`tushare` / `akshare`（默认 `tushare`）。港互认（`HK_MUTUAL`）只 `akshare`（tushare 不支持，422 `INVALID_DATA_SOURCE`）。**创建前置连通检测**（#880）：对目标源取一条真实净值，取不到拒绝创建（422 `DATA_SOURCE_PROBE_FAILED`）；切 tushare 需已配置 token |
| `--sync` | 否 | 创建后立即回填历史净值（issue #90）；同步结果在响应 `sync_result`，失败不阻断创建 |

**未传 `--confirm-days` 时的自动推导规则（创建后需要其它值用 `ir product update --confirm-days`）：**

| 市场 | QDII | confirm_days |
|------|:----:|:------------:|
| `CN_EXCHANGE` | — | 0 |
| `CN_OTC` | 否 | 1 |
| `CN_OTC` | 是 | 2 |
| 其他（含 `HK_MUTUAL` / 空市场） | — | 1 |

#### `ir product get`

查看产品详情（复合主键：代码 + 市场）。

```bash
ir product get <CODE> [MARKET]
```

> `MARKET` 可省略：一码一市场时自动解析；一码多市场（如 LOF 同时存在 `CN_EXCHANGE`/`CN_OTC`）返回 `MARKET_AMBIGUOUS`，需显式指定。对应 REST 新增端点 `GET /api/products/{code}`（不带 market）。

#### `ir product update`

更新产品信息。

```bash
ir product update <CODE> <MARKET> [--name <名称>] [--product-type <类型>] [--is-qdii/--no-qdii] \
  [--is-active/--no-is-active] [--confirm-days N] [--nav-lag-days N] [--asset-class-code <类别>] [--data-source <数据源>]
```

> **issue #228 语义**：
> - `--is-qdii` 为**纯展示标签**，更新它**不再**联动重算 `confirm_days`
> - `--confirm-days` / `--nav-lag-days` 纯显式更新：不传不改，传什么就是什么（唯一例外：`market` 变更时未传 `--confirm-days` 按新市场重推导，见下方 #232）。取值经服务端统一校验（422，错误码 `INVALID_CONFIRM_DAYS` / `INVALID_NAV_LAG_DAYS`）：必须 `>=0`；场内（`CN_EXCHANGE`）必须为 `0`；显式传 null 拒绝
> - `--nav-lag-days 1` 用于香港互认基金等 T-1 披露净值的产品（快照按前一个交易日净值估值）；迁移 `0012` 仅回填场外 QDII，互认基金需手工设置
>
> **issue #232 语义**：
> - `--product-type` 可纠错产品类型（合法值 `ETF`/`OEF`/`LOF`/`CASH`/`IN_TRANSIT`，非法值 422）；存在 pending 交易/事件时拒绝修改
> - `market` 变更须用 `--json '{"market": "CN_OTC"}'`：**仅限无交易/事件/持仓引用的产品**（有引用返回 `MARKET_CHANGE_REFERENCED` 及各表计数）；已有行情随行迁移并提示重新 `sync-history`；未显式传 `--confirm-days` 时按新市场重推导默认值
> - 请求体含未声明字段一律 422（此前会被静默忽略、返回 ok 却不生效）
>
> **issue #856 语义**：
> - `--is-active` / `--no-is-active` 启用/停用产品（不传不改）。停用后不可再新建该产品的买入/卖出记录（`create_trade` → 422 `PRODUCT_INACTIVE`，买/卖同挡），存量待确认记录的确认/取消/编辑与份额变动事件不受影响；清盘分配等持仓了结走份额变动事件。重新启用（`--is-active`）后创建恢复
> - 虚拟产品（`CASH`/`IN_TRANSIT`）禁止停用：`--no-is-active` → 422 `SYSTEM_PRODUCT_PROTECTED`；显式传 null（`--json '{"is_active": null}'`）→ 422 `INVALID_PARAM`
>
> **issue #880 语义（数据源切换）**：
> - `--data-source` 切换数据源（`tushare` / `akshare`，不传不改）。港互认只 `akshare`；非法值/虚拟产品 → 422 `INVALID_DATA_SOURCE`；显式传 null → 422 `INVALID_PARAM`
> - **创建/换源净值型必须指定 `--market`**：省略 market 创建净值型 → 422 `INVALID_DATA_SOURCE`（reason=market_missing，契约收紧；旧版曾允许落 market="" 的净值型，现拒绝）
> - **切换前置连通检测**：仅值实际变化时对目标源取一条真实净值，取不到 → 422 `DATA_SOURCE_PROBE_FAILED` 且零写入；无强制保存。切 tushare 需已配置 token（无 token → 422 `INVALID_DATA_SOURCE`，reason=token_missing）
> - 切换成功后产品数据源状态置「待验证」（`data_source_status=pending`）、清错误信息，最后同步时间保留；下次净值同步按新源路由。日涨跌列口径随源变化仅适用场外（CN_OTC）（tushare 累计净值总收益口径 / akshare 单位净值口径）；场内两源均用上游收盘价涨跌幅、港互认只 akshare，无此差异。属展示口径差异非账务变化
> - **分红后果**：切到 `akshare` 的场外产品经东财「分红送配详情」检测分红（#881）：若该 (组合, 产品, 市场, 平台) 已有显式分红方式配置，按公告发放日自动建带类型事件（#887 PR2）；未配置时仍建「分红方式待定」事件（事件源标 `akshare`）、确认时人工选方式（A3）。akshare 缺发放日由取数层归一后跳过并留痕（与 tushare 的 pending+degraded 存在差异，统一口径另见 #892）；预案/无效行跳过留痕、结构漂移响亮失败，详见 `docs/runbooks/dividend-detection.md`。场内（CN_EXCHANGE）仅 tushare 经 `fund_div` 自动检测且强制现金（#1066，不读分红方式配置）；切到 `akshare` 的场内产品暂不检测、按产品级 skipped 留痕
> - **硬拦例外**：「港互认只 akshare」仅作用于显式传 `--data-source` 的创建/换源；仅改 market（`--json '{"market":...}'`）不带 data_source 不触发源组合校验（已披露取舍）

#### `ir product delete`

删除产品。

```bash
ir product delete <CODE> <MARKET> --yes
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--yes` | false | 必传。不带 `--yes` 时拒绝执行（`CONFIRM_REQUIRED`，退出码 1，不调用后端接口） |

#### `ir product batch-set-data-source`

批量切换数据源（异步任务，#882，POST `/api/products/batch-data-source`；admin）。显式清单 ≤50，整批预校验 fail-fast 零写入；源级快检失败整批早拒；单只探测失败该只跳过不写、其余继续。受理返回 `job_id`，终态 `success`/`partial`/`failed` 经 `ir sync-job status <id>` 轮询，逐产品台账（`code/market/old_source/new_source/status/reason`）经 `ir sync-job details <id>`。

```bash
ir product batch-set-data-source --products <CODE|MARKET,CODE|MARKET,...> --data-source <数据源> --yes
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--products` | 无 | 必传。显式清单，格式 `code|market,code|market`（#808 口径：恰好两段、去空格后非空）；任一条目格式错误 → `USAGE_ERROR`（退出码 64，不下发）；上限 50 只、重复条目/不存在/虚拟产品/市场不兼容由后端整批拒绝（422，零写入） |
| `--data-source` | 无 | 必传。目标源 `tushare`/`akshare`；港互认只 `akshare`；非法值 422 `INVALID_DATA_SOURCE` |
| `--yes` | false | 必传。不带 `--yes` 时拒绝执行（`CONFIRM_REQUIRED`，退出码 1，不调用后端接口） |

> **语义**：
> - 单 active 锁（仅 `data_source_switch` 类型）：已有 pending/running 批量切换任务 → 409；与价格同步/快照重算互不阻塞
> - 逐产品写入同单只切换口径：`data_source_status=pending`（待验证）、清 `sync_error`、`last_sync_at` 保留；diff-only 审计（后台 actor=SYSTEM）；同值条目 no-op（不探/不写/不审计）计成功
> - **不支持运行中取消**；误操作恢复 = 反向批量切回（台账 `old_source` 清单）+ 必要时 `ir market sync-history`；已烘焙进快照的历史价格需手动重算（不自动触发）
> - 切换后果与单只一致（日涨跌口径差仅场外；分红检测：场外按源切换 tushare/akshare，场内 tushare 走 `fund_div` 强制现金检测、akshare 场内暂不覆盖按 skipped 留痕，见 `ir product update` #880/#1066 语义）

---

### 4.10 `ir platform` — 平台管理

#### `ir platform list`

获取平台列表。

```bash
ir platform list [--page N] [--page-size N] [--all]
```

#### `ir platform create`

创建平台。

```bash
ir platform create --code <代码> --name <名称> [--platform-type <类型>]
```

#### `ir platform get`

查看平台详情。

```bash
ir platform get <CODE>
```

#### `ir platform update`

更新平台信息。

```bash
ir platform update <CODE> [--name <名称>] [--platform-type <类型>]
```

#### `ir platform delete`

删除平台。

```bash
ir platform delete <CODE> --yes
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--yes` | false | 必传。不带 `--yes` 时拒绝执行（`CONFIRM_REQUIRED`，退出码 1，不调用后端接口） |

---

### 4.11 `ir snapshot` — 快照管理

#### `ir snapshot generate`

生成单日快照。

```bash
ir snapshot generate --portfolio-code <组合> --target-date YYYY-MM-DD
```

> - 净值严格匹配（issue #96/#178，#228 起由产品 `nav_lag_days` 驱动）：取价日 = `nav_lag_days=0` 时的 target_date 当日净值，`nav_lag_days=N` 时的前第 N 个交易日净值（场外 QDII / 香港互认基金为 1，即 T-1）；禁止向前回退，任一持仓缺失即失败并返回 `MISSING_NAV`（错误信息按取价规则分组列出缺失产品与所需日期，形如 `[T=2025-06-10]` / `[T-1=2025-06-09]`）。净值增量窗口自 #698 起含 10 个交易日回看，上游迟披露的缺口会在下一次 `ir task run nav_sync` 后自动回补；缺口更早或需即刻处理时，按错误信息点名的日期定点回补 `ir market sync <product_code> <market> --start-date <缺失日> --end-date <缺失日>` 后重试——不要用 `ir market sync-history` 治单日缺口，它不设下界、重刷全部历史
> - `is_qdii` 不参与取价判断（纯展示标签）；交易确认侧仍恒取 T 日净值，不受 `nav_lag_days` 影响
> - 生成失败不产生任何快照数据（目标日仍缺失，可修复数据后安全重试）
> - **零快照防呆**（issue #180）：组合尚无任何快照且目标日之前已有确认交易时报 `SNAPSHOT_REQUIRES_RECALCULATE`（单日生成会漏掉早期到账记录），改用 `ir snapshot recalculate` 从最早确认日起逐日重建

#### `ir snapshot recalculate`

区间重算快照。大区间重算耗时长，建议加 `--async` 提交后台任务，避免客户端超时后无法判定终态（issue #89）。

同步路径须显式 `--yes`：未带时后端返回 422 `CONFIRM_REQUIRED` 与区间预览（`details` 含各组合实际改写终点与交易日张数上界；不改写快照与账务数据，代理 Key 的滑动续期会顺延 `expires_at`），CLI 原样透传，核对后带 `--yes` 重跑。异步路径不校验 `--yes`。

```bash
ir snapshot recalculate --start-date YYYY-MM-DD --end-date YYYY-MM-DD [--portfolio-code <组合>] [--yes]

# 异步模式（issue #89）
ir snapshot recalculate --start-date YYYY-MM-DD --end-date YYYY-MM-DD [--portfolio-code <组合>] --async
ir snapshot recalculate ... --wait [--poll-interval 5]   # 提交后轮询至终态再返回
```

| 参数 | 说明 |
|------|------|
| `--portfolio-code` | 指定组合（不传则重算所有活跃组合；代理 Key 必填） |
| `--start-date` | 起始日期（必填） |
| `--end-date` | 截止日期（必填） |
| `--yes` | 确认执行同步重算；缺省 false 时只取后端影响面预览，不改写快照 |
| `--force` | 跳过校验强制重算 |
| `--async` | 提交后台任务立即返回 job_id，用 `ir sync-job status <id>` 轮询终态（success=已提交 / failed=已整体回滚） |
| `--wait` | 隐含 `--async`，提交后轮询至终态再返回；每次轮询都是短请求，不受长事务超时影响 |

> 代理 Key 须持 `snapshot:ops` 且必须指定 `--portfolio-code`（禁止一把 Key 全量重建）。`end_date` 之后已有快照时实际重算终点自动扩展到最新快照日，响应逐组合回显 `end_date_extended_to`。代理 Key 不能走 `--async`（对异步端点 403），同步重算又受 nginx 60s 上限约束，深区间补录须按区间分段执行。

> 异步模式事务语义与同步一致：后台按 errors 统一 commit/rollback，对外仍是「要么完整成功，要么无变化」；已有重算任务在跑时返回 409 `RECALC_JOB_CONFLICT`。

#### `ir snapshot catch-up`

快照追平：从最新快照日的次一交易日逐日生成到目标日期。

```bash
ir snapshot catch-up --portfolio-code <组合> --to-date YYYY-MM-DD
```

返回 `generated_count`（生成数）、`generated_dates`（升序日期列表）、`latest_snapshot_date`；逐日 checkpoint 语义，失败时已成功的日子已落库，`failed_date`/`error` 标记中断点。

> 组合无任何快照时返回 `NO_SNAPSHOT_BASELINE`，需先用 `ir snapshot generate` 建首日基线。

#### `ir snapshot generate-next`

生成下一交易日快照（只推进一天，日期由服务端自动推算）。

```bash
ir snapshot generate-next --portfolio-code <组合>
```

返回 `generated_date`（本次生成日）及 `total_value` / `total_shares` / `unit_price`。

#### `ir snapshot validate`

校验指定日期的快照依赖数据是否齐全。

```bash
ir snapshot validate --portfolio-code <组合> --target-date YYYY-MM-DD
```

返回 `is_valid`（是否有效）和 `checks`（各项检查详情）。

#### `ir snapshot status`

查看组合快照状态。

```bash
ir snapshot status <PORTFOLIO_CODE>
```

返回 `nav_snapshot_count`（快照总数）、`latest_date`（最新日期）、`earliest_date`（最早日期）。

#### `ir snapshot delete`

删除指定日期的快照（包括持仓快照、净值快照、投资人持仓三类数据）。

```bash
ir snapshot delete <PORTFOLIO_CODE> <SNAPSHOT_DATE> --yes
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--yes` | false | 必传。不带 `--yes` 时拒绝执行（`CONFIRM_REQUIRED`，退出码 1，不调用后端接口） |

> **破坏性操作**：删除会级联回退依赖该快照的已确认申赎与份额变动事件（口径见[业务规则·快照](../docs/reference/business-constraints.md#rule-snapshot)）。本命令**无** `--dry-run`；先用 `ir snapshot status <PORTFOLIO_CODE>` 与 `ir snapshot validate --portfolio-code <PORTFOLIO_CODE> --target-date <SNAPSHOT_DATE>` 核实影响面。删除某日及以后的全部快照请用 [`delete-bulk`](#ir-snapshot-delete-bulk)。

#### `ir snapshot delete-bulk`

批量删除从起始日期（含当日）起的所有快照，从最新快照日倒序逐日删除并级联回退。

```bash
ir snapshot delete-bulk <PORTFOLIO_CODE> <FROM_DATE> --yes
ir snapshot delete-bulk <PORTFOLIO_CODE> <FROM_DATE> --dry-run   # 仅预览，不执行删除
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--yes` | false | 必传。不带 `--yes` 时拒绝执行（`CONFIRM_REQUIRED`） |
| `--dry-run` | false | 仅预览将删除的快照日期列表，不执行删除（无需 `--yes`） |

> **破坏性操作**：逐日 commit，不可中途回滚；建议先用 `--dry-run` 预览影响面。对应的 REST 端点 `DELETE /api/snapshots/{portfolio_code}/bulk/{from_date}` 同样支持 `dry_run=true` Query 参数，且真删除时要求显式传 `confirm=true`，否则返回 422 `CONFIRM_REQUIRED`（兼作影响面预览）。

---

### 4.12 `ir system` — 系统管理

#### `ir system trading-day` — 交易日查询

嵌套子命令组，推算/判断交易日（对应 REST 端点 `GET /api/trading-calendar/next|prev|is-open`）。

```bash
# 起始日期之后第 N 个交易日（默认 N=1）
ir system trading-day next --from-date YYYY-MM-DD [--days N]

# 起始日期之前第 N 个交易日（默认 N=1）
ir system trading-day prev --from-date YYYY-MM-DD [--days N]

# 判断指定日期是否为交易日
ir system trading-day is-open <DATE>
```

| 参数 | 说明 |
|------|------|
| `--from-date` | 起始日期（next/prev 必填） |
| `--days` | 前/后第 N 个交易日，范围 1–365，默认 1 |

> 目标年份日历未同步时返回 `CALENDAR_NOT_SYNCED`，先执行 `ir system calendar-sync --year <年份>`。

#### `ir system calendar`

查询交易日历。

```bash
ir system calendar [--year N] [--start-date YYYY-MM-DD] [--end-date YYYY-MM-DD] [--is-open true/false]
```

| 参数 | 说明 |
|------|------|
| `--year` | 按年份查询 |
| `--start-date` | 起始日期 |
| `--end-date` | 截止日期 |
| `--is-open` | 按是否交易日过滤 |

#### `ir system calendar-sync`

从 Tushare 同步交易日历。#777 起一次同步 **SSE + HKEX 双日历**（SSE 走 `trade_cal`、HKEX 走 `hk_tradecal`），`synced_count` 为两套合计；REST 侧 `POST /api/trading-calendar/sync` 可用 `exchange` 字段只同步单一市场。

```bash
ir system calendar-sync --year <年份>
```

> `ir system calendar` / `calendar-next` / `calendar-prev` / `calendar-isopen` 走 REST 缺省 `exchange=SSE`（CLI 未暴露该参数）；需要查港股日历直接用 REST 端点带 `exchange=HKEX`。

#### `ir system datasources`

查看数据源配置（API key 脱敏显示）。

```bash
ir system datasources
```

#### `ir system datasource-update`

更新数据源配置。

```bash
ir system datasource-update tushare --api-key <新的Tushare Token>
```

> 更新后自动刷新配置缓存。

---

### 4.13 `ir log` — 日志管理

#### `ir log login`

查询登录日志。

```bash
ir log login [--page N] [--page-size N]
```

#### `ir log audit`

查询审计日志。

```bash
ir log audit [--page N] [--page-size N]
```

#### `ir log error`

查询系统错误日志。

```bash
ir log error [--page N] [--page-size N]
```

---

### 4.14 `ir task` — 定时任务管理

#### `ir task list`

获取定时任务列表。

```bash
ir task list [--page N] [--page-size N]
```

#### `ir task describe`

查看单个任务详情（含最近一次执行记录，用于失败诊断）。

```bash
ir task describe <CODE>
```

返回任务基本信息（cron 表达式、启用状态、上次/下次运行时间）+ `last_execution`（最近一次执行日志，含耗时、成功/失败记录数、错误信息）。对应 REST 新增端点 `GET /api/system/tasks/{code}`。

#### `ir task run`

手动执行任务。**提交即返**（issue #714）：`POST /api/system/tasks/{code}/run` 只登记一条执行记录并返回受理回执，任务本体在服务端后台线程跑——旧形态在请求内同步跑完，长任务会被 nginx 60s 上限切成 504，任务却照常成功。默认 `--wait` 会轮询到终态再返回，退出码与输出仍反映任务真实结果；关掉等待只拿回执。

```bash
ir task run <CODE>                          # 提交并等待终态（默认 --wait）
ir task run <CODE> --poll-interval 10       # 调整轮询间隔
ir task execution <EXECUTION_ID>            # 稍后自行查询该次执行终态
```

| 参数 | 说明 |
|------|------|
| `--wait` / `--no-wait` | 默认等待：提交后轮询至终态再返回（每次轮询都是短请求，不受长连接超时影响）。关闭后只返回受理回执 |
| `--poll-interval` | `--wait` 的轮询间隔秒数（默认 5） |

回执字段为 `{execution_id, task_code, status, message}`，`status` 此时是 `pending`；终态 ∈ `success` / `failed` / `partial_success` / `interrupted`（进程重启导致未完成，可重新触发）。非 `success` 终态以退出码 1 返回 `TASK_EXECUTION_NOT_SUCCESS`，`details` 即该条执行记录。同一任务已有 `pending`/`running` 记录时返回 409 `TASK_ALREADY_RUNNING`。

**支持的任务代码：**

| 任务代码 | 说明 |
|----------|------|
| `nav_sync` | 净值同步 |
| `snapshot_generate` | 组合快照生成（仅处理开启自动快照的组合） |
| `trading_calendar_sync` | 交易日历同步 |
| `log_cleanup` | 过期日志清理 |

#### `ir task execution`

按执行记录 ID 查看单次执行状态（`ir task run` 回执里的 `execution_id`）。

```bash
ir task execution <EXECUTION_ID>
```

#### `ir task enable`

启用任务。

```bash
ir task enable <CODE>
```

#### `ir task disable`

禁用任务。

```bash
ir task disable <CODE>
```

#### `ir task logs`

查看任务执行日志。

```bash
ir task logs <CODE> [--page N] [--page-size N]
```

---

### 4.15 `ir cash-transfer` — 现金转移管理

管理平台间现金转移，复用 `trade` 表，一次转移生成两条 CASH 腿（sell + buy）。

#### `ir cash-transfer create`

创建平台间现金转移。

```bash
ir cash-transfer create --portfolio-code <组合> --from <转出平台> --to <转入平台> \
  --amount <金额> --date YYYY-MM-DD [--cross-day] [--notes <备注>] [--allow-duplicate] [--json <完整JSON>]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--portfolio-code` | 是 | 组合代码 |
| `--from` | 是 | 转出平台代码 |
| `--to` | 是 | 转入平台代码 |
| `--amount` | 是 | 转移金额 |
| `--date` | 是 | 转出日期（YYYY-MM-DD，必须是交易日） |
| `--cross-day` | 否 | 是否跨天到账（默认 false，当天完成） |
| `--notes` | 否 | 备注 |
| `--allow-duplicate` | 否 | 确认同方向、同日期、同金额的已有转移后，仍创建独立的新组；不豁免可用现金校验 |
| `--json` | 否 | 完整 JSON 请求体，优先于逐项参数；可在请求体中传 `"allow_duplicate": true` |

> - **当天完成**（`cross_day=False`）：两腿立即 confirmed
> - **跨天到账**（`cross_day=True`）：转出方当日 confirmed，转入方 pending 待次日确认
> - **防重**（#996）：同组合、同转出/转入平台、同转移日、同金额（量化到分）的未全部撤销转移，第二次创建返回 422 `DUPLICATE_CASH_TRANSFER`；`cross_day` 与备注不参与键，反向转移不误拦。只有同组两腿均 `cancelled` 才不阻塞。先按返回的 `existing_transfer_group` 核对，确为两笔独立转移再显式放行；并发请求的强唯一约束归 #997。

#### `ir cash-transfer list`

查询现金转移记录。

```bash
ir cash-transfer list --portfolio-code <组合> [--page N] [--page-size N] [--all]
```

#### `ir cash-transfer confirm`

确认跨天转移的转入腿。

```bash
ir cash-transfer confirm --portfolio-code <组合> --group <transfer_group>
```

#### `ir cash-transfer cancel`

撤销平台间现金转移（#788）：两腿逻辑置 cancelled，保留 trade 行 + 审计；转错平台/金额填错/重复转移的正式撤销通道。

```bash
ir cash-transfer cancel <transfer_group> --portfolio-code <组合>
```

> - 已取消组幂等拒绝（`TRANSFER_ALREADY_CANCELLED`）；两腿状态混合保守拒绝（`INVALID_STATUS`）
> - 组级快照保护（`SNAPSHOT_DEPENDENCY`）照旧；已确认（买入腿 confirmed）的转移撤销时校验转入平台可用现金，不足 `INSUFFICIENT_CASH` 阻断
> - 调仓（`rebal_`）/申赎（`sub_`）组不受本命令影响，请走对应生命周期操作

---

### 4.16 `ir sync-job` — 同步任务管理

查询异步同步任务状态（如快照重算后台任务）。

#### `ir sync-job status`

查询同步任务状态。

```bash
ir sync-job status <JOB_ID>
```

#### `ir sync-job details`

查询同步任务逐产品明细。价格同步任务返回净值同步明细行；批量切换任务（`data_source_switch`，#882）返回逐产品台账（`code/market/old_source/new_source/status/reason`，`old_source` 供反向批量切回）。

```bash
ir sync-job details <JOB_ID>
```

---

### 4.17 `ir notification` — 通知管理

#### `ir notification list`

获取通知列表。

```bash
ir notification list [--status <状态>] [--page N] [--page-size N] [--all] [--fields <字段>]
```

| 参数 | 说明 |
|------|------|
| `--status` | 状态筛选：`pending` / `read` |

#### `ir notification read`

标记通知为已读。

```bash
ir notification read <ID>
```

#### `ir notification read-all`

标记全部通知为已读。

```bash
ir notification read-all
```

---

### 4.18 `ir asset-classification` — 资产分类维度字典管理

五维正交维度字典（asset_class/region/style/size/segment）的查看与维护（issue #135）。无 delete 命令，后悔药用 `update --inactive` 软失效（存量引用不阻断）。

#### `ir asset-classification list`

获取维度值字典（含停用值，`is_active` 字段标识；维度级规则矩阵见 `get` 单条的 `dimension_rules`）。

```bash
ir asset-classification list [--dimension <维度>] [--fields <字段>] [--full]
```

#### `ir asset-classification get`

查看维度值详情；asset_class 维度值附 `dimension_rules`（`{dimension: rule}`，rule ∈ required/optional，未出现的维度 = forbidden）。

```bash
ir asset-classification get <CODE>
```

#### `ir asset-classification create`

新建维度值。code 须全大写且前缀匹配维度（ASSET_/REGION_/STYLE_/SIZE_/SEG_）；非 asset_class 维度必须 `--applicable` 指定 ≥1 适用大类（目标大类规则须允许该维度）；asset_class 维度可重复 `--rule` 配维度规则（缺省 = 现金型全禁止，配好后产品立即可用）。

```bash
ir asset-classification create --code <代码> --dimension <维度> --name <名称> \
  [--sort-order N] [--description <描述>] \
  [--applicable ASSET_STOCK,ASSET_BOND] \
  [--rule region=required --rule segment=optional]
```

#### `ir asset-classification update`

更新维度值（code/dimension 不可改）。`--applicable` 与 `--rule` 为**全量替换**语义：移除被产品引用的关联报 `DIMENSION_VALUE_IN_USE`（details 列产品）；关联不可减到 0；规则收紧（→required 需存量该维度全非空，删规则行 = forbidden 需全空）冲突报 `DIMENSION_RULE_CONFLICT`。编辑 asset_class 的 `--sort-order` 即变更前端饼图/分区色板序位（改色）。

```bash
ir asset-classification update <CODE> [--name <名称>] [--sort-order N] \
  [--description <描述>] [--active/--inactive] \
  [--applicable ASSET_STOCK,ASSET_BOND] [--rule region=required ...]
```

---

### 4.19 `ir config` — 本地配置管理

纯本地操作，读写 `~/.ir/config` 文件。

#### `ir config set`

写入配置项。

```bash
ir config set base_url https://ir.example.com
```

| 配置键 | 说明 |
|--------|------|
| `base_url` | 服务端地址（优先级低于 `IR_BASE_URL` 环境变量） |

#### `ir config show`

显示当前生效配置（含环境变量覆盖后的实际值）。

```bash
ir config show
```

---

### 4.20 `ir schema` — CLI 机读结构

输出全 CLI 机读 JSON 结构，供 AI agent 一次性了解全部指令。

```bash
# 全量输出
ir schema

# 极简命令索引（约1.4KB）
ir schema --index

# 仅输出指定命令组
ir schema trade
```

| 参数 | 说明 |
|------|------|
| `group` | 命令组名（可选，如 `trade`） |
| `--index` | 仅输出极简命令索引，与命令组参数互斥 |

> 输出包含：命令树/参数/枚举取值/错误码补救指引/端到端业务配方（workflows）/输出协议/响应字段契约。响应字段契约由 `ir-cli/scripts/gen_response_fields.py` 从 `backend/openapi.json` 生成，CI 做一致性校验。

---

### 4.21 `ir dividend-config` — 分红方式配置管理

场外分红方式配置（issue #887）：键 (组合, 产品, 市场, 平台)，按权益登记日生效区间解析。写侧仅 CN_OTC（港互认/场内不支持，报 `INVALID_PARAM`）；`source=explicit` 为用户显式配置，`default` 为迁移存量预选值（仅确认弹窗预选、不自动入账）。确认分红事件仍须人工选方式，`ir share-event confirm` 不变。

#### `ir dividend-config list`

获取配置历史列表（按生效日降序）。

```bash
ir dividend-config list --portfolio-code <组合> --product-code <产品> --platform-code <平台> [--market <市场>] [--page N] [--page-size N] [--all]
```

#### `ir dividend-config set`

写入配置（追加/提升/替换，`source=explicit`）。同键同生效日碰撞：default 行提升为 explicit；今日/未来 explicit 行可替换；历史 explicit 行不同方式拒绝（`INVALID_PARAM`），同方式幂等。`--effective-from` 含当日，允许补录过去日期。

```bash
ir dividend-config set --portfolio-code <组合> --product-code <产品> --platform-code <平台> --method <方式> --effective-from YYYY-MM-DD [--market <市场>]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--method` | 是 | `cash_dividend` 或 `reinvest_dividend` |
| `--effective-from` | 是 | 生效起始日 YYYY-MM-DD（含当日） |
| `--market` | 否 | 省略按产品唯一市场补全；写侧仅 CN_OTC |

#### `ir dividend-config remove`

删除配置行（仅今日/未来生效行可删，历史行不可删）。

```bash
ir dividend-config remove <ID> --yes
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--yes` | false | 必传。不带 `--yes` 时拒绝执行（`CONFIRM_REQUIRED`，退出码 1，不调用后端接口） |

---

### 4.22 `ir ledger` — 平台市值台账管理

平台市值台账型组合（`kind=ledger`，issue #905）的市值登记与本金进出读写 + 收益汇总，与 REST `/api/portfolios/{code}/ledger/*` 同口径。创建与激活在 `ir portfolio` 命令组（`ir portfolio create --kind ledger --owner-investor-code <投资人>` → `ir portfolio activate <CODE>`）。写侧 admin、读侧登录用户；`draft` 不可预录（S3，须先激活）；净入金为负时响应附 `warnings`（S4，不静默）。

#### `ir ledger update`

一次登记多平台市值与本金进出，整批共用一个自然日；任一校验失败整体回滚。同平台同日已有市值不覆盖，仍通过历史记录修改。

```bash
ir ledger update <CODE> --json '{"value_date":"2026-01-05","entries":[{"platform_code":"PF","market_value":100,"asset_kind":"non_cash"}],"flows":[{"platform_code":"PF","direction":"inflow","amount":100}]}'
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--json` | — | 完整批量请求（必填）：`value_date`、`entries`、`flows`；无资金进出时 `flows` 为空数组 |

至少有一条市值或流水；流水必须有同平台同日市值（同批提交或已存在），否则 `LEDGER_FLOW_REQUIRES_VALUATION`。已有同日市值时可仅登记流水；现金类仍需登记市值，不计算「较上次」收益率。

#### `ir ledger entry-list`

查询台账市值记录（每平台每日一行，非分页列表）。默认摘要含「较上次」收益率 `prev_return`、上一记录日 `prev_value_date` 与不可算原因 `prev_return_reason`；现金类、首条、基数异常或流水缺配对估值时收益率为 `null`。

```bash
ir ledger entry-list <CODE> [--platform-code <平台代码>] [--fields <字段>] [--full]
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--platform-code` | — | 按平台代码筛选 |

#### `ir ledger entry-add`

登记平台市值（仅 `active` 台账型放行；同平台同日重复由后端唯一键拒绝）。

```bash
ir ledger entry-add <CODE> --platform-code <平台代码> --value-date <YYYY-MM-DD> --market-value <市值> [--asset-kind <cash|non_cash>] [--note <备注>]
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--platform-code` | — | 平台代码（必填） |
| `--value-date` | — | 市值日期 YYYY-MM-DD（必填，任意自然日，不要求交易日） |
| `--market-value` | — | 市值（必填，≥0，4 位小数） |
| `--asset-kind` | non_cash | 资产分类 `cash`/`non_cash`（展示标签，不并入净值型现金口径） |
| `--note` | — | 备注 |

#### `ir ledger entry-update`

修改某日市值/分类/备注（平台与日期不可改，改日期请删后重建；写侧留痕）。

```bash
ir ledger entry-update <CODE> <ENTRY_ID> [--market-value <市值>] [--asset-kind <cash|non_cash>] [--note <备注>]
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--market-value` | — | 市值（≥0） |
| `--asset-kind` | — | 资产分类 `cash`/`non_cash` |
| `--note` | — | 备注；清空用 `--json '{"note": null}'` |

#### `ir ledger entry-delete`

删除某日市值记录（删除后该日缺失、读侧回退前值）。

```bash
ir ledger entry-delete <CODE> <ENTRY_ID> --yes
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--yes` | false | 必传。不带 `--yes` 时拒绝执行（`CONFIRM_REQUIRED`，退出码 1） |

#### `ir ledger flow-list`

查询本金进出记录（同平台同日可多笔，非分页列表）。

```bash
ir ledger flow-list <CODE> [--platform-code <平台代码>] [--fields <字段>] [--full]
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--platform-code` | — | 按平台代码筛选 |

#### `ir ledger flow-add`

登记本金进出（仅 `active` 台账型放行；净入金为负时响应附 `warnings`）。必须先有同平台同日市值，否则返回 `LEDGER_FLOW_REQUIRES_VALUATION`；需要同时登记市值与流水时使用 `ir ledger update`。

```bash
ir ledger flow-add <CODE> --platform-code <平台代码> --flow-date <YYYY-MM-DD> --direction <inflow|outflow> --amount <金额> [--note <备注>]
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--platform-code` | — | 平台代码（必填） |
| `--flow-date` | — | 进出日期 YYYY-MM-DD（必填，任意自然日） |
| `--direction` | — | 方向 `inflow`=注资 / `outflow`=撤资（必填） |
| `--amount` | — | 本金金额（必填，>0，2 位小数） |
| `--note` | — | 备注 |

#### `ir ledger flow-update`

修改某笔进出（平台不可改；写侧留痕）。真正改期时须有目标日同平台市值；历史缺市值流水未改日期的金额、方向、备注编辑仍允许，收益读侧继续披露断链。

```bash
ir ledger flow-update <CODE> <FLOW_ID> [--flow-date <YYYY-MM-DD>] [--direction <inflow|outflow>] [--amount <金额>] [--note <备注>]
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--flow-date` | — | 进出日期 YYYY-MM-DD |
| `--direction` | — | 方向 `inflow`/`outflow` |
| `--amount` | — | 本金金额（>0） |
| `--note` | — | 备注；清空用 `--json '{"note": null}'` |

#### `ir ledger flow-delete`

删除某笔本金进出记录。

```bash
ir ledger flow-delete <CODE> <FLOW_ID> --yes
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--yes` | false | 必传。不带 `--yes` 时拒绝执行（`CONFIRM_REQUIRED`，退出码 1） |

#### `ir ledger totals`

查询台账收益汇总（当前市值/净入金/累计收益；收益=市值−净入金，step-forward）。

```bash
ir ledger totals <CODE> [--as-of-date <YYYY-MM-DD>]
```

| 参数 | 默认值 | 说明 |
|------|:------:|------|
| `--as-of-date` | 最后估值日 | 估值日期上限 YYYY-MM-DD；实际截至日取不晚于该上限的最后估值日 |

> **口径**：`draft` 各值 `null`；`active` 无记录→市值/收益 `0`（见[台账收益口径](../docs/rules/rule-ledger-portfolio.md)）；`net_inflow` 可为负（撤资>注资），为负时 `warnings` 告警。绩效（MWR 年化 / 累计原子链式 TWR）见 `ir portfolio performance <CODE>`，截至日期为 `as_of_date`，断链原因见 `twr_chained_reason`；台账六窗字段恒为 `null`。

---

### 4.23 `ir nav-exception` — 取价例外管理

产品级非披露日取价例外（issue #1198）：键 (产品, 市场, 名义取价日)。命中**已确认**例外时，快照取价沿用名义日之前最近一个已入库净值（陈旧度上限 3 个交易日，常量）；名义日有真实净值时例外不生效（真实净值优先）。写侧 admin、读侧登录用户；沿用值不写 `price_record`。`create` 登记即生效（`source=manual`），同一键已存在报 `ALREADY_EXISTS`，请改用 `confirm` / `revoke`。`discover` 只产出 `candidate`（幂等、不确认、不生效），候选须经 `confirm` 才影响取价。

#### `ir nav-exception list`

获取例外列表（按名义取价日降序）。

```bash
ir nav-exception list [--status <状态>] [--product-code <产品>] [--market <市场>] [--page N] [--page-size N] [--all] [--fields <字段>] [--full]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--status` | 否 | `candidate` / `confirmed` / `rejected` / `revoked` |
| `--product-code` | 否 | 产品代码 |
| `--market` | 否 | 市场类型 |

#### `ir nav-exception discover`

显式扫描候选例外并幂等登记（不确认、不生效）。同一 (产品, 市场, 名义取价日) 已有行（任何状态）即跳过，不新增也不覆盖。

```bash
ir nav-exception discover --portfolio-code <组合> --target-date YYYY-MM-DD [--recheck-upstream] [--json <JSON>]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--portfolio-code` | 是 | 组合代码 |
| `--target-date` | 是 | 目标快照日 YYYY-MM-DD |
| `--recheck-upstream` | 否 | 对每条明细补一次上游复查（外部请求，慢）；缺省只写本地证据 |
| `--json` | 否 | 完整 JSON 请求体，优先于逐项参数 |

> `--target-date` 应取该组合最新快照日之后的下一个交易日：扫描按**当前持仓**判定缺价，而名义取价日按 `--target-date` 解析。填历史日期会用今天的持仓去对旧日期的净值，产出的候选与当时的持仓不符。

#### `ir nav-exception create`

人工登记产品级非披露日例外（登记即生效）。

```bash
ir nav-exception create --product-code <产品> --market <市场> --price-date YYYY-MM-DD --reason <依据> [--source-ref <出处>] [--json <JSON>]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--product-code` | 是 | 产品代码 |
| `--market` | 是 | 市场类型 |
| `--price-date` | 是 | 名义取价日 YYYY-MM-DD |
| `--reason` | 是 | 依据：基金合同 / 管理人公告 |
| `--source-ref` | 否 | 依据出处（公告链接等） |
| `--json` | 否 | 完整 JSON 请求体，优先于逐项参数 |

#### `ir nav-exception confirm`

确认例外生效（候选确认，或已驳回 / 已撤销的重新登记）。

```bash
ir nav-exception confirm <ID> --reason <依据> [--source-ref <出处>] [--json <JSON>]
```

| 参数 | 必填 | 说明 |
|------|:----:|------|
| `--reason` | 是 | 依据 |
| `--source-ref` | 否 | 依据出处；不传则保留原值 |
| `--json` | 否 | 完整 JSON 请求体，优先于逐项参数 |

#### `ir nav-exception reject`

驳回候选例外（判为数据源问题，不沿用）。

```bash
ir nav-exception reject <ID>
```

#### `ir nav-exception revoke`

撤销已确认例外（撤销后需重算受影响快照才回到严格取价）。

```bash
ir nav-exception revoke <ID>
```

---

## 5. 典型业务流程

### 5.1 从零开始创建组合并完成首笔交易

```bash
# 0. 配置服务端地址（首次使用）
ir config set base_url http://localhost:8000

# 1. 登录（管理员账户需通过 REST API 或初始化脚本创建）
ir auth login --code ADMIN

# 2. 创建投资人
ir investor create --code INV001 --name "张三" --password "pass123"

# 3. 创建组合
ir portfolio create --code PORT001 --name "个人养老金"

# 4. 首次申购（净值固定 1.0000，组合自动激活为 active）
ir sub create --portfolio-code PORT001 --investor-code INV001 \
  --type subscribe --amount 100000 --apply-date 2025-01-06
# 记录返回的 ID，假设为 1

# 5. 确认申购
ir sub confirm 1

# 6. 查看可用现金
ir position available-cash --portfolio-code PORT001

# 7. 创建买入交易（#493：创建即扣款——配对 CASH sell 腿直接 confirmed、现金日 = 2025-01-07）
ir trade create --portfolio-code PORT001 --product-code 000051.OF --market CN_OTC \
  --type buy --actual-amount 50000 --fee 0 --price 1.5 --trade-date 2025-01-07

# 8. 确认交易（基金份额此刻才入账；此前现金已扣、等额记 IN_TRANSIT_BUY）
ir trade confirm 1

# 9. 生成快照
ir snapshot generate --portfolio-code PORT001 --target-date 2025-01-07

# 10. 查看组合净值和收益率
ir portfolio nav-history PORT001
ir portfolio returns PORT001
```

### 5.1b 两步卖出（#493：创建只建基金腿，到账信息在确认时录入）

```bash
# 1. 确认可用份额
ir position available-shares --portfolio-code PORT001 --product-code 000051.OF

# 2. 创建卖出（不接受到账平台/到账日）
ir trade create --portfolio-code PORT001 --product-code 000051.OF --market CN_OTC \
  --type sell --shares 10000 --trade-date 2025-01-07 --platform-code ALIPAY
# 记录返回的 ID，假设为 2

# 3. 预览本次确认将写入的净值/份额与有效到账平台/到账日（零写入）
ir trade preview 2 --cash-platform-code HBZQ --cash-confirm-date 2025-01-10

# 4. 确认：新建 CASH buy 到账腿（confirmed，trade_date = C、confirm_date = A）
#    省略 --cash-confirm-date 即 A=C（确认当天到账，不产生 IN_TRANSIT_SELL）
ir trade confirm 2 --cash-platform-code HBZQ --cash-confirm-date 2025-01-10

# 5. C ~ A 之间的快照记 IN_TRANSIT_SELL；A 日快照起该笔转为 CASH
ir snapshot generate --portfolio-code PORT001 --target-date 2025-01-10

# 6. 到账日需要修正（仅已确认卖出，组内任一腿确认日及之后已有快照时先删快照）
ir trade update 2 --cash-confirm-date 2025-01-13
```

### 5.2 分红处理

**人工已选方式的事件**（无候选确认保留原日期）：

```bash
# 1. 创建现金分红事件：周五除息，周六到账（允许非交易日）
ir share-event create --portfolio-code PORT001 --product-code 000051.OF --market CN_OTC \
  --event-type cash_dividend --platform-code ALIPAY \
  --ex-date 2026-06-05 --entitlement-date 2026-06-04 --cash-pay-date 2026-06-06 \
  --div-cash 0.05 --entitlement-shares 10000

# 2. 生成权益登记日的快照（如果还没有；须与已有快照连续）
ir snapshot generate --portfolio-code PORT001 --target-date 2026-06-04

# 3. 确认分红事件
ir share-event confirm 1

# 4. 生成除息日快照：红利计入分红在途，尚不可用
ir snapshot generate --portfolio-code PORT001 --target-date 2026-06-05

# 5. 推进到下一交易日：消费周末到账，分红在途转为 CASH
ir snapshot generate-next --portfolio-code PORT001
```

`--cash-pay-date` 可选，格式为 YYYY-MM-DD；创建省略或 JSON `null` 时默认除息日到账。更新时省略不改，清空用 `ir share-event update <ID> --json '{"cash_pay_date":null}'`（须在未确认状态，已确认先按快照保护规则取消确认）。到账只改变现金可用时间，不再确认一次分红收益；业务口径见[份额变动事件](../docs/rules/rule-event.md)、[事件现金与在途](../docs/rules/rule-cash-transit.md)与[现金账本](../docs/rules/rule-cash.md)。

**自动发现的待定分红**（#775）：用 `ir share-event list --portfolio-code PORT001` 找到 `event_type=dividend_pending` 的事件 ID，再从下面两种方式中选一种。预览可跳过；若预览，确认须带相同候选。候选省略日期默认除息日，保留旧日期须显式传入，详见 §4.7。

```bash
# 方式一：现金分红；到账日按实际公告填写
ir share-event preview <ID> --event-type cash_dividend --cash-pay-date <到账日>
ir share-event confirm <ID> --event-type cash_dividend --cash-pay-date <到账日>
```

```bash
# 方式二：红利再投资（与现金方案二选一）；份额确认日按实际公告填写
ir share-event preview <ID> --event-type reinvest_dividend --share-confirm-date <份额确认日>
ir share-event confirm <ID> --event-type reinvest_dividend --share-confirm-date <份额确认日>
# 若 MISSING_NAV，保留上述候选参数，在原 confirm 命令上追加 --sync-nav
```

待定分红阻塞快照时，先选择方式并成功确认，再执行 `ir snapshot catch-up --portfolio-code PORT001 --to-date <目标日>` 继续推进；不要通过 PUT 改方式或删除事件来绕过。完整阻塞与恢复边界见[事件日期规则](../docs/rules/rule-event-dates.md)与[事件规则](../docs/rules/rule-event.md)。

### 5.3 日常运维

```bash
# 同步交易日历
ir system calendar-sync --year 2025

# 手动执行净值同步任务（默认等待终态；--no-wait 只拿受理回执）
ir task run nav_sync

# 生成今日快照
ir snapshot generate --portfolio-code PORT001 --target-date $(date +%Y-%m-%d)

# 查看数据源配置
ir system datasources
```

## 6. AI Agent 集成指南

### 6.1 调用方式

AI agent 可通过 shell 命令直接调用，解析 JSON 输出获取结果：

```python
import subprocess, json

result = subprocess.run(
    ["ir", "portfolio", "list", "--status", "active"],
    capture_output=True, text=True
)
data = json.loads(result.stdout)
if data["ok"]:
    portfolios = data["data"]
```

> 诊断信息输出至 stderr，脚本/Agent 解析请只读取 stdout。

### 6.2 错误处理

通过 exit code 和 JSON 中的 `ok` 字段判断是否成功：

```bash
output=$(ir portfolio get PORT999 2>/dev/null)
exit_code=$?
if [ $exit_code -ne 0 ]; then
    error_code=$(echo "$output" | jq -r '.error.code')
    # 处理错误
fi
```

**退出码：** 0=成功 / 1=业务错误或未预期内部错误(见 error.code) / 2=认证错误(需 `ir auth login`) / 3=连接/超时 / 64=用法错误(选项/参数不存在或取值冲突，看 `ir schema --index` 与 `--help` 换参数，**不要**重跑 `ir auth login`)

> 1 与 64 的处置不同：1 表示命令已执行但失败——多数是跑到后端被业务规则拒绝（换参数值可能成功），也可能是未预期内部错误（`error.code` 为 `INTERNAL_ERROR`，重试同样参数通常无效，请按 hints 附 JSON 反馈维护者，复现时加 `IR_DEBUG=1` 取 stderr 异常栈）；64 表示命令根本没执行（选项/参数名错、缺必填或取值冲突，重试同一串参数必然再错）。

> 其中 `CLIENT_INIT_ERROR` 的处置需单独注意：它多由 `IR_BASE_URL` 非法引起（完整触发条件与排查方向见 §3.3），属配置错误，**原样重试必然再失败**，应按 hints 修正 `IR_BASE_URL` 后重试；其余连接/超时类错误才可按“原样重试或检查服务”处置。

### 6.3 链式操作

利用 `jq` 提取数据进行链式操作：

```bash
# 获取所有活跃组合的代码
ir portfolio list --status active --all 2>/dev/null | jq -r '.data[].code'

# 遍历每个活跃组合生成快照
for code in $(ir portfolio list --status active --all 2>/dev/null | jq -r '.data[].code'); do
    ir snapshot generate --portfolio-code "$code" --target-date 2025-01-06
done
```

### 6.4 使用 `ir schema` 快速了解全部指令

```bash
# 先拿极简索引
ir schema --index

# 按需加载某个命令组的完整结构
ir schema trade

# 一次性获取全部（输出较大）
ir schema
```

## 7. 注意事项

1. **交易日历依赖**：申购、赎回、交易及份额事件的权益登记日/除息日必须是交易日——份额事件按**产品市场日历**判定（HK_MUTUAL 走 HKEX，其余走 SSE，#784；`ir system trading-day is-open` 查询按 SSE 口径，HKEX 需看 `GET /api/trading-calendar?exchange=HKEX`）。**现金分红的 `--cash-pay-date` 是例外**：允许非交易日，周末/节假日到账在下一交易日快照窗口消费，不为到账日生成非交易日快照；调仓到账日仍须为交易日。请先确保已通过 `ir system calendar-sync` 同步了当年的交易日历（港互认事件另需 HKEX 日历已同步，缺行按非交易日拒绝）。

2. **净值数据依赖**：交易确认和快照生成依赖 `PriceRecord` 中的净值数据。请先通过 `ir market sync` 或 `ir market sync-history` 同步产品净值。

3. **快照顺序依赖**：快照按日逐日生成，某日快照依赖前一天的快照数据。区间重算（`ir snapshot recalculate`）可修复断裂的快照链。

4. **首次申购特殊规则**：组合的首次申购确认时净值固定为 `1.0000`，同时自动将组合状态从 `draft` 切换为 `active`。

5. **净值延迟披露产品**（issue #228）：场外 QDII、香港互认基金的净值晚一个交易日披露，需将产品 `nav_lag_days` 设为 `1`，快照即按前一交易日净值估值（`ir product update <CODE> <MARKET> --nav-lag-days 1`）。确认间隔由落库的 `confirm_days` 决定（场外 QDII 通常 T+2），确认时仍取交易日当天净值，须确保该日净值已同步；`is_qdii` 仅为展示标签。

6. **数据精度**：内部使用 Python `Decimal` 进行运算，输出时金额保留 2 位小数，份额统一 2 位小数，净值保留 4 位小数。

7. **认证与 token**：本地密码凭证按 [认证管理](#41-ir-auth--认证管理) 自动续期；长期无人值守代理使用独立 Key，通过 IR_TOKEN 安全注入。Key 默认无到期日，可单独撤销，不受改密/登出影响。
