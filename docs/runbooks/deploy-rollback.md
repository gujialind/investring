# 部署回滚 Runbook：镜像回退 × 数据库迁移

> 适用场景：`server_deploy.sh` 统一失败处理后的现场处置、人工经 `workflow_dispatch`
> 回滚/重部署/迁移升级。核心问题：**镜像、配置与数据库兼容性必须共同判断；数据库迁移不会自己回退**。
> 自动化状态机（stage → preflight → activate → probe、锁内旧任务拒绝、LKG 与追加式记录、
> 迁移授权）见 §5；服务器目录约定见 `scripts/server_deploy.sh` 头部注释。
> **自动部署停在 exit 4（待迁移）不是故障**，把该发布正常上线的步骤见 §7。

---

## 1. 故障机理（为什么不能只翻镜像）

- 旧镜像的 lifespan/entrypoint 曾在启动时隐式迁移；采用 #537 显式初始化入口的新代码只做启动前 check，DDL 由单独授权的 `app.bootstrap prepare` 执行（命令与退出码见[后端指南](../../backend/AGENTS.md#4-本地启动)）。
- `deploy.yml` 健康检查失败分支原本仅把 `.env` 中 `BACKEND_IMAGE_REF` /
  `FRONTEND_IMAGE_REF` 改回上一 tag 后 `docker compose up -d`。
- 若失败版本启动时**已经执行了新迁移**（迁移成功、但应用因其他原因不健康），数据库
  `alembic_version` 已指向新 revision；旧镜像的 `alembic/versions/` 目录中**不存在**该
  revision，旧后端启动时 `upgrade head` 直接抛错：

  ```
  FAILED: Can't locate revision identified by '<新revision>'
  ```

  旧后端无法启动 → **自动回滚自身失败**，服务停留在不可用状态。

该机理已于 2026-07-31 在本地演练中复现（见 §6 演练记录）。

## 2. 回滚决策流程

1. 先确认本次是否开始过 DDL、是否发生部分失败、探测是否可靠；未知状态或部分执行时停止自动回滚，不以 revision 未变推断数据库未改变。
2. 用旧镜像只读检查 schema/revision（§3）；无法识别 revision 时不能直接回退，但能够识别也只是必要条件。
3. 核对新旧数据语义与配置兼容性，并确认旧镜像对应的 Compose/nginx 文件可恢复；仅有配置摘要或当前 main 的文件不够。条件不成立时优先前滚修复（§4.1）。
4. 条件成立且操作已获授权，才恢复匹配的镜像与受管配置，保留秘密 `.env`、证书和数据库，并重新完成后端、前端、nginx 三路探活。人工降级另按 §4.2，禁止自动 downgrade。

**执行者**：经授权的服务器 SSH 操作人。当前自动化限制见 §5；日志中没有 `Can't locate revision` 不构成恢复安全证明。

## 3. 判定命令（服务器 /opt/investring 下执行）

带显式初始化入口的镜像先运行 `python -m app.bootstrap status` / `check`，不得为探测运行 prepare；ready 也不证明业务数据向后兼容。发布以 `releases/<id>/` 整包保留（`images.env` digest 化引用三个镜像），判定用**目标发布自己的镜像**探测。**镜像本身只随发布保留窗口驻留**（`KEEP_RELEASES` 条 accepted + `last-known-good` + 失败现场 + 本次）：不在任何幸存发布 `images.env` 引用内的 digest 会在部署成功后被回收，见 §5 的「镜像回收不能只靠 `docker image prune`」「磁盘检查必须早于任何落盘」两条。判定命令：

```bash
cd /opt/investring
ID=<目标发布 id，见 state/accepted-releases.log；exit 4 停下的 staged 发布还不在该日志里，见 §7.1>

docker compose --project-name investring --project-directory "releases/$ID" \
  --env-file "releases/$ID/images.env" -f "releases/$ID/docker-compose.yml" \
  run --rm --no-deps -T backend python -m app.bootstrap status
# state=ready               → 仅证明 schema 匹配该发布代码，仍须核对数据与配置兼容性
# state=migration_required  → 该发布需要迁移；只能走显式 migrate 授权（授权语义 §5，操作步骤 §7），禁止直接激活
# state=unknown_revision    → 迁移缺口/来源不明；停止，人工核对 alembic_version 与各发布迁移清单
# state=error 或探测失败     → 未知状态同样停止；未知不以「revision 未变」推断安全
```

历史遗留镜像（无 bootstrap 入口的旧 tag）可用 `alembic current` 识别 revision：报 `Can't locate revision` 表示迁移缺口，其他执行错误同样必须停止；识别成功后仍须完成 §2 的兼容性判断。

辅助信息（可选）：

```bash
# 发布记录与现场：state/accepted-releases.log（追加式）、state/last-known-good、
# releases/<id>/.deploy-failed（失败现场标记）、state/migrate/*.json（DDL 前持久记录）
cat state/accepted-releases.log | tail -5
# 各发布镜像引用（digest 化，可直接 docker pull 复现制品；
# 较早发布的镜像若已随保留窗口回收，这里读到的 digest 需重拉才能 inspect）
cat "releases/$ID/images.env"
```

## 4. 迁移缺口时的两条路径

### 4.1 路径 A：前滚修复（默认推荐）

迁移已成功、应用因**代码/配置**原因不健康时，数据库并没有坏——回退数据库反而引入
新风险。保持 DB 不动，修复代码后构建新 tag 重新部署（或 `workflow_dispatch` 部署修复
commit）。

适用：绝大多数情况，尤其是含**有损 downgrade** 的迁移（见 §4.3）。

### 4.2 路径 B：downgrade 后回退镜像

仅在单独授权、确认必须回到旧版本且已验证恢复路径时执行；不得由失败处理脚本自动降级：

1. **先备份**：对云 RDS 打手动快照（控制台操作），确认完成后再继续。
2. **检查目标区间每个迁移的 `downgrade()`**：是否实现、是否有损（§4.3）。有损且不可
   接受 → 放弃本路径，改走前滚或从快照恢复。
3. 用**新镜像**（含全部迁移脚本的那个）执行降级到旧镜像的 head：

   ```bash
   cd /opt/investring
   # 旧镜像的 head revision（脚本文件名前缀即 revision，取最大者；或进容器 alembic heads）
   docker run --rm "$PREV_BACKEND" ls alembic/versions/
   # 用新镜像 downgrade 到旧 head
   docker run --rm --env-file .env <当前失败镜像> python -m alembic downgrade <旧head>
   # 校验：旧镜像现在应能识别 DB revision
   docker run --rm --env-file .env "$PREV_BACKEND" python -m alembic current
   ```

4. 重新确认 §2 的条件，恢复与旧镜像匹配的受管 Compose/nginx 配置；缺少对应文件时停止，不从当前 main 取配置替代。保留秘密 `.env`、证书和数据库，仅变更已授权的镜像选择。显式指定 Compose 文件及生产项目名，再启动、重载 nginx 并验证后端、前端、nginx 三路探活；任一路失败都不算恢复成功。

**禁止**：用 `alembic stamp <旧revision>` 只改版本号不动 schema——新迁移的表结构变更
仍留在库里，旧代码与 schema 不匹配，属于制造更隐蔽的故障。

> **#1077 产品收益排序缓存的应急回滚（优先于镜像/schema 回退）**：若故障仅表现为缓存
> 脏读、命中率或内存异常，可先只关缓存——在 `/opt/investring/.env` 设置
> `PRODUCT_SUMMARY_CACHE_ENABLED=false`，然后执行 `docker compose up -d backend`
> **重建** backend 容器使新环境变量生效；`docker compose restart backend` 不会重新读取
> `env_file`，改了 `.env` 仅 restart 不生效。关闭后读侧完全旁路：不查询
> `app_cache_version`、不读写进程缓存，行为与缓存上线前一致，因此即使库已停在 0033 或
> 已手工 DROP 该表都能正常服务。确需连同 schema 一起回退时，0033 为**无损**迁移
> （见 §4.3）：用当前（含 0033 的）镜像执行
> `docker run --rm --env-file .env <当前镜像> python -m alembic downgrade 0032`
> 即可幂等删表；仅回退镜像到 0032 head 而保留 0033 表也安全（旧代码不读不写）。

### 4.3 现有迁移可逆性速查（downgrade 风险）

| Revision | 内容 | downgrade | 风险 |
|---|---|---|---|
| 0001 | sync_job 表 + nav_sync_detail.job_id | 已实现 | 删表删列，丢同步历史 |
| 0002 | investor_holding 衍生字段 | 已实现 | 删列，衍生值可重算，低风险 |
| 0003 | trade.transfer_group NOT NULL | 已实现 | 仅放宽约束，无损 |
| 0004 | 份额精度 15,4 → 15,2 | 已实现 | **有损**：仅恢复列类型，被截断的精度不可恢复 |
| 0005 | cash_amount / 日期字段重命名 | 已实现 | 纯重命名，无损 |
| 0006 | product_code 扩展 String(20) + in_transit_total + IN_TRANSIT 种子产品（⚠️ 实测缺陷：`alter_column` 未传 `nullable`，MySQL `MODIFY` 整体替换列定义，6 张表 product_code 的 NOT NULL 被静默剥离——由 0018 前滚修复） | **未实现**（`raise NotImplementedError`） | **不可逆**：IN_TRANSIT 数据存在时无法安全回退（FK 约束 + 列收窄容不下长 code）。跨过 0006 的回滚只能走前滚（§4.1）或从 RDS 快照恢复 |
| 0007 | asset_classification.asset_name 新增 + 回填 | 已实现 | 删列，回填值丢失但可按 `ASSET_NAME_MAP` 重跑迁移恢复；人工改过的 asset_name 不可恢复，低风险 |
| 0008 | 资产分类五维度重构（维度字典 + product 五 FK 列，删旧扁平分类与 portfolio_position.asset_type） | **未实现**（`raise NotImplementedError`） | **不可逆**：旧扁平分类行与 `asset_type` 列已物理删除。跨过 0008 的回滚只能走前滚（§4.1）或从 RDS 快照恢复（与 0006 同类） |
| 0009 | 维度规则表 asset_class_dimension_rule + 适用关系表 asset_dimension_applicability + asset_classification.is_active | 已实现 | 删两表 + 删列（每步带存在性守卫）；**规则矩阵与适用关系行删除后不可恢复**，回退后需重跑迁移或手工重建规则 |
| 0010 | portfolio.display_config（#144 持仓分组覆盖） | 已实现 | 删列；组合级分组覆盖配置丢失，回退后前端恢复默认分组，低风险 |
| 0011 | portfolio.auto_snapshot_enabled（#156 自动快照开关） | 已实现 | 删列；opt-in 开关丢失，回退后所有组合恢复默认 False（自动快照停摆），低风险 |
| 0012 | product.nav_lag_days（逐产品估值滞后天数） | 已实现 | **有损**：删列后逐产品自设值（QDII/港互认惯例 1）丢失且无法从其他字段推导，回退再升级后需人工重设，否则快照取价口径变化 |
| 0013 | 四张日志表纳入 alembic 管理（audit_log / system_error_log / login_log / task_execution_log） | **刻意 no-op**（不删表） | 无损：采纳型迁移——生产库这四张表与其数据均早于本迁移存在（由 `create_all` 建出），`upgrade()` 实为 no-op，故逆操作也不删表（删表 = 销毁审计/登录/任务历史）。另 `task_execution_log` 被 `nav_sync_detail.task_log_id` 外键引用，MySQL 下 DROP 必失败（errno 3730） |
| 0014 | 日志/同步明细表字符集 utf8mb3 → utf8mb4（#427，4 字节字符致 errno 1366 记录写不进去：日志侧静默丢失、`nav_sync_detail` 侧外抛） | 已实现，**有条件跳过** | 无损：回退到 0014 之前不构成迁移缺口风险（旧镜像对 utf8mb4 表照常读写，连接侧本就是 utf8mb4）。downgrade 逐表探测 4 字节字符，**表内已存在则跳过该表并打 WARNING**（反向转 utf8mb3 必然失败），此时该表停留在 utf8mb4——功能上无害，只是字符集与库级不一致 |
| 0015 | 全库字符集统一 utf8mb4（#433）：库级 `ALTER DATABASE` + 其余全部存量表 `CONVERT`，含「先拆外键 → 转码 → 再建外键」 | 已实现，**有条件跳过** | 无损：连接侧本就是 utf8mb4，回退不构成迁移缺口（旧镜像读写 utf8mb4 表照常）。downgrade 与 0014 同判据逐列探测 4 字节字符，**表内已存在则跳过该表并打 WARNING**。⚠️ 执行期会在「拆外键 → 重建」之间短暂失去 FK 保护（DDL 各自隐式提交，包不进一个事务），故择低峰执行；中途失败不会留半成品——重跑即补齐（非空转时总是重放拆→转→建） |
| 0016 | `nav_sync_detail.job_id` 外键去重收敛（#434）：把同列对上的重复外键（生产库 `fk_nav_sync_detail_job_id` + `nav_sync_detail_ibfk_2` 并存）收敛到「恰好一条、名为 `fk_nav_sync_detail_job_id`」 | **刻意 no-op**（不把冗余外键加回来） | 无损：采纳型迁移，`upgrade()` 对全新库（`create_all` 已按模型显式名建出唯一一条）本就是 no-op。逆操作是把语义完全相同的冗余约束加回来，不恢复任何功能、只会把「按名 drop 只删掉一条、另一条继续强制外键语义」的陷阱重新埋回库里。⚠️ 生产库走「只多删冗余那条」分支（好的那条全程不碰），不产生 FK 空窗；只有「仅剩自动名 `*_ibfk_N`」的旧库才拆掉重建。两条外键规则不一致时 `upgrade()` 直接 `RuntimeError`（不静默挑一条），此时部署失败、DB 无变化 |
| 0017 | `price_record.unit_price` 改为 NOT NULL（#580），先删除无单价行 | 仅恢复列可空 | **有损**：已删除的 NULL 单价行不能由 downgrade 恢复，须核对迁移清点记录并保留备份 |
| 0018 | 恢复 6 张表 `product_code` NOT NULL（#537，修复 0006 的 MODIFY 剥离漂移）：两段式——先全量核查 NULL（任一违规即 `RuntimeError` 且零 DDL），再统一 `MODIFY ... NOT NULL` | 已实现（恢复可空） | 无损：仅放宽/收紧约束，不动数据。NULL 违规时诊断：逐表 `SELECT COUNT(*) FROM <表> WHERE product_code IS NULL`（涉及 portfolio_position / trade / price_record / manual_market_value / nav_sync_detail / share_change_event），人工核对来源并清理后重跑 |
| 0019 | `share_change_event.cash_pay_date`（#522 现金分红到账日）+ 种子虚拟产品 `IN_TRANSIT_DIVIDEND` | 已实现，**有条件拒绝（零写入整体中止）** | 无损但有前提：downgrade 先探测「存在非空 `cash_pay_date`」与「`IN_TRANSIT_DIVIDEND` 被外键引用」，任一命中即 `RuntimeError`，且拒绝发生在任何 DELETE/DROP 之前（形态不同于 0014/0015 的「跳过该表 + WARNING 继续」）。功能一旦被使用（录入过到账日，或已生成过在途持仓行）即不可回退，只能走前滚（§4.1）或 RDS 快照恢复；未使用的库（含 CI 的空库往返）完整可逆 |
| 0020 | `price_record.pct_change` 存量回填（#692 场外/港互认日涨跌；只补 NULL、幂等，约 24.4 万行） | **刻意 no-op**（不反向置 NULL） | 无损：回填值可由同表 `accumulated_nav` / `unit_price` 重新推导（重跑本迁移即可），没有任何数据被销毁。反向置 NULL 反而会连带删掉上线后新同步写入的合法值——库里无从区分「迁移补的」与「同步写的」。`pct_change` 是纯展示列（消费方仅 nav-history 端点与两个前端页面），无账务下游，回滚功能本身不需要动数据。⚠️ 本仓第一条**非采纳型** no-op：0013/0016 的 `upgrade()` 对已存在的库近乎 no-op，而 0020 真写了数据，故执行 downgrade 后库里仍留着回填值，不要按「已回到 0019 状态」理解 |
| 0021 | `product.hk_sale_code`（#705 港互认 6 位内地销售码）+ 存量两只港基回填（`1001767344→968050`、`1001767346→968052`，静态映射取自 2026-10-13 实测东财 `fund_hk_rank_em`；迁移期不联网） | 已实现 | 无损：downgrade 直接 `drop_column`。回填值可按同一静态映射重跑迁移恢复。该列只由港互认建档归一（`product_service.create_product`）或本迁移写入，**界面/CLI 无人工纠错入口**（`ProductCreate` / `ProductUpdate` 均无 `hk_sale_code` 字段，后者还 `extra="forbid"`），故不存在「上线后人工改过、回滚即丢」的第三来源；纠错只能改库（该列只服务展示与搜索命中，不参与取价、份额或现金口径，回退后港互认显示码回落到 10 位机器码、`968050` 搜索不再命中，功能降级但账务无影响）。`add_column` 带存在性守卫（`create_all` 建库的测试库幂等） |
| 0022 | `share_change_event.share_confirm_date`（#743 再投资份额确认日，可空新列，无数据回填） | 已实现，**有条件拒绝（零写入整体中止）** | 无损但有前提（与 0019 同族）：downgrade 先探测「存在非空 `share_confirm_date`」，命中即 `RuntimeError` 且拒绝发生在任何 DDL 之前——该列一旦被使用即承载「份额在哪一天到账」的记账事实，删列等于销毁，只能走前滚（§4.1）或 RDS 快照恢复；未使用的库（含 CI 空库往返）完整可逆，列不存在时空转 |
| 0023 | `trading_calendar` 单列唯一 → `(calendar_date, exchange)` 联合唯一 + `exchange` NOT NULL/server_default 'SSE'（#777 双市场日历）；upgrade 含一步参考数据 UPDATE（NULL/空串 exchange 归一为 SSE） | 已实现，**有条件拒绝（探测先行、零写入中止）** | 无损：downgrade 删除非 SSE 行——日历是可经 `calendar_sync` 重新同步的参考数据，无账务后果；恢复单列唯一前先探测 SSE 行同日重复，命中即 `RuntimeError` 且发生在任何删改之前。回退后需重跑同步才能再拿回 HKEX 行；SSE 原始行全程不动。升级/回退两端幂等（已是目标态空转，仿 0016 三分支） |
| 0024 | 自动分红存量改为 `event_type="dividend_pending"`（#775，接 0023，纯数据迁移，无列结构变化） | **有条件拒绝（零写入整体中止）**；没有新类型时 no-op | 只要存在任何 `dividend_pending`（包括 cancelled、任何来源），downgrade 即列 ID 并在任何 DML 前拒绝；未知方式不能逆推成再投资。完全没有该类型时可安全空转回退；存在时走前滚（§4.1）或另行授权的数据处置，禁止批量猜方式或 stamp 旧 revision |
| 0025 | 持久化密码会话、代理 API Key 与审计凭证身份（#797） | 已实现，**有条件拒绝（零写入整体中止）** | `auth_session` / `api_key` 表内存在**任何记录**（含已撤销、已过期或历史遗留），或审计凭证身份列存在非空值，即在任何写入前拒绝——判据只看表内有无行，与 `expires_at` / `revoked_at` 无关。`log_cleanup` 按 90 天保留期回收失效凭证属于例行生命周期（见[认证规则](../rules/rule-auth.md)），回收后表逐步变空、判据随时间自然放宽；手工提前删除记录仍属绕过保护。仅 `auth_session` 与 `api_key` 两表均为空、且审计无凭证身份时允许降级 |
| 0026 | `product.is_active` 停用标记（#856，`NOT NULL` + `server_default 1` 回填存量 true） | 已实现 | 无损（账务）但有前提：downgrade 直接 `drop_column`，**丢弃所有 `is_active=false` 标记**——「可逆」指 schema 往返、非停用状态无损；回滚后再 upgrade 列以 `server_default 1` 重建，曾停用产品全部变回 active、`create_trade` 闸门放开，如需维持停用须人工重新停用。列无外键引用、无账务下游；旧镜像不感知该列、按全 active 处理。`_has_column` 守卫幂等（仿 0021） |
| 0027 | `dividend_method_config` 分红方式配置表（#887）+ CN_OTC 存量 `source='default'` 回填（值 reinvest_dividend、`effective_from`=迁移执行日） | 已实现，**有条件拒绝（零写入整体中止）** | 无损但有前提（与 0019/0022/0025 同族）：downgrade 先探测「存在任何 `source='explicit'` 行」，命中即 `RuntimeError` 且拒绝发生在任何 DELETE/DROP 之前——用户显式声明是记账事实，删行等于销毁，只能走前滚（§4.1）或另行授权处置；仅 default 行（或空表）→ 删行 drop 表完整可逆。回填只覆盖 CN_OTC（HK_MUTUAL/CN_EXCHANGE 不回填，R10/A14），default 行仅预选、零账务影响（A9）；事件升降级均不触碰（A10）。`_has_table` 守卫 + 唯一键预去重幂等，双方言 |
| 0028 | `portfolio.kind`（#905，`NOT NULL` + `server_default 'nav'` 回填存量）+ `portfolio.owner_investor_code`（可空 FK→`investor.code`） | 已实现，**有条件拒绝（零写入整体中止）** | 无损但有前提（与 0019/0022/0027 同族）：downgrade 先探测「存在 `kind='ledger'` 行」或「`owner_investor_code` 非空」，任一命中即 `RuntimeError` 且拒绝发生在任何 DDL 之前——台账型组合一旦被使用即承载类型/归属事实，删列等于销毁，只能走前滚（§4.1）或另行授权处置；全 nav 且 owner 全 NULL（含 CI 空库往返）→ drop FK + drop 两列完整可逆。`batch_alter_table` 双方言加列/加 FK，`_columns` 守卫幂等 |
| 0029 | `ledger_entry`（平台市值台账）+ `ledger_flow`（本金进出）两新表（#905 PR2） | 已实现，**有条件拒绝（零写入整体中止）** | 无损但有前提（与 0019/0022/0028 同族）：downgrade 先探测任一表「存在行」，命中即 `RuntimeError` 且拒绝发生在任何 DROP 之前——台账是账务数据，删表销毁记账事实，只能走前滚（§4.1）或另行授权处置；两表均空（含 CI 空库往返）→ drop_table 完整可逆。`_has_table` 守卫幂等，双方言 |
| 0030 | 删除 `manual_market_value.computed_value`（#976 computed_value 退役：手动更新的写入值本身即当日可用现金，不再留档「写入时计算值」） | 已实现（仅以 `nullable=True` 重建空列，不回填） | **有损且不可逆**：`upgrade()` 永久丢弃全部历史 computed_value，无备份不可恢复；downgrade 只恢复列定义、数据为空，跨过本迁移的回滚等于让旧镜像读到 NULL。升级前如需留档须先自行导出。路径 B 前必须 RDS 快照。`_has_column` 守卫幂等 |
| 0031 | `subscription` / `share_change_event` / `trade` 新增可空 `dedupe_key` 与三个唯一索引（#997；不在 Alembic 中回填存量业务行） | 已实现，索引和列均带存在性守卫；MySQL 建索引使用 `ALGORITHM=INPLACE, LOCK=NONE`；已在 MySQL 8.4.7 **隔离实例**完成 upgrade／重复 upgrade／`downgrade 0030`／再 upgrade 往返（证据见 #997 实施证据 2026-12-15 段）。**未做生产备份库的数据量、元数据锁与部分成功演练——维护者 2026-12-19 判定不执行（见 §6 处置决策）**，故本行的可逆性结论只在隔离规模下成立，确有回退需要时仍须先按 §4.2 步骤 1 完成 RDS 备份 | **schema 可逆但 key 数据不可随 downgrade 保留**：回滚删除三列及索引，所有已计算 key 丢失；重新 upgrade 后必须重新盘点、明确新的固定 ID 基线并运行 `scripts/backfill_dedupe_keys.py`，不能只改 Alembic version 或直接复用旧基线。含本单代码与旧镜像混合运行时，旧镜像不维护 key，取消/更新可能留下陈旧键；应避免旧镜像继续承接这三类写请求，回滚后按新基线重新回填。MySQL DDL 不随 Alembic 整体事务回滚，部分成功靠守卫重跑 |
| 0032 | `price_record` 新增覆盖索引 `ix_price_record_cover_nav (product_code, market, price_date, accumulated_nav)`（#1077 产品列表收益排序聚合计数与取点避免回表） | 已实现，按索引存在性守卫幂等；MySQL 使用 `ALGORITHM=INPLACE, LOCK=NONE` 在线增删索引，执行前仍须核对版本、磁盘与元数据锁等待 | 无损：仅增删索引，不改列、不动数据；downgrade 后查询退回旧执行计划与耗时，重新 upgrade 可重建索引。MySQL DDL 不随 Alembic 事务回滚，部分成功靠守卫重跑 |
| 0033 | 新增 `app_cache_version` 读模型缓存版本表（`namespace` 主键 + `version`），预置 `product_summary=0`（#1077 产品列表收益排序结果缓存的多 worker 共享失效锚点） | 已实现：`_has_table` 建表守卫 + 预置行「不存在才插入」守卫，重复 upgrade 幂等；utf8mb4/utf8mb4_general_ci | **无损**：该表只是缓存协调状态、非业务权威数据，downgrade 直接 `DROP TABLE` 且表不存在时静默返回（幂等）；旧镜像（0032 head）完全不读它，保留表运行亦无害，重新 upgrade 即建表并重新种子 |
| 0034 | 新增 `nav_price_exception` 产品级非披露日取价例外表（#1198；`(product_code, market, price_date)` 唯一 + 复合 FK→`product`，`status` 承载 candidate/confirmed/rejected/revoked） | 已实现，**有条件拒绝（零写入整体中止）** | 无损但有前提（与 0019/0022/0025/0027 同族）：downgrade 先探测表内是否有任何行，命中即 `RuntimeError` 且拒绝发生在任何 DDL 之前——登记过的例外解释已落库快照的沿用估值，删表等于销毁，只能走前滚（§4.1）或另行授权处置；空表（含 CI 空库往返）→ `drop_table` 完整可逆。`_has_table` 守卫幂等，utf8mb4/utf8mb4_general_ci |
| 0035 | `portfolio_position` 新增 `actual_price_date`（可空 Date）与 `carried_forward`（`NOT NULL` + `server_default 0`）（#1198 沿用最近已入库净值的行级追溯） | 已实现，`_has_column` 守卫幂等（仿 0021/0030）；**未显式指定 `ALGORITHM`/`LOCK`**，执行前须按 §4.2 核对 MySQL 版本、磁盘与元数据锁等待（`portfolio_position` 是大表，加列在 8.0.12+ 可走 INSTANT，但本迁移未钉算法） | **无损**：两列只承载派生追溯信息，downgrade 直接删两列；已生成的沿用估值仍在 `unit_price` / `market_value` 中，删列只丢「这个价是哪天的」这一层解释（`audit_log` 90 天保留期后亦无该信息）。存量行 `actual_price_date` 留空、`carried_forward=0`，语义即「未沿用」，回滚后再 upgrade 不会凭空产生沿用标记。MySQL DDL 不随 Alembic 事务回滚，部分成功靠守卫重跑 |

**0031 回填顺序与 D1-A**：首次生产回填前，先对三表做只读 `max(id)` 盘点并保存含代码 SHA、基线 ID 的 JSON 报告；随后用同一基线执行默认 dry-run，核对 `duplicate_groups`、`anomaly_details`、`conflicts` 与 `errors`。正式 apply 必须复用该基线报告（`--baseline`），不得重新扫描全部 NULL。同一自然键存在多个活跃候选时按 **D1-A 整组保持 NULL**，报告全部申赎/事件 ID 或现金转移组，不选最早记录、不自动合并或取消；半取消现金组仍属活跃阻塞候选。apply 后保存计数与重复清单，并确认报告 `post_check.ok=true`（非空 key 重复为零）。脚本按批条件更新、不覆盖已有 key、不改业务字段；生产盘点、备份和 apply 均须按发布窗口另行授权，本地 SQLite 结果不能替代 MySQL 8.4 演练。

> 新增迁移时同步维护本表；`downgrade()` 未实现或有损的迁移，路径 B 前必须先 RDS 快照。

**0025 认证切换与回滚边界**（[迁移实现](../../backend/alembic/versions/0025_persistent_credentials.py)）：经目标库及发布动作授权后，先备份并按状态指纹执行显式 migrate，再将所有服务实例切换到兼容持久化认证的版本；切换窗口停止旧实例接收认证/业务写入，不混跑新旧认证实现。旧版无 `sid` 的 Token 上线后失效，用户须登录一次；代理随后创建独立 Key，生命周期见[认证规则](../reference/business-constraints.md#rule-auth)。验收须覆盖跨实例撤销、续期、Key 财务预览/写入与访问/审计身份。

回到旧版无状态认证可能重新接受已经撤销的 JWT，**保留数据库表也不能使旧代码安全**。功能使用后优先前滚修复，不回退至忽略持久化撤销的版本。禁止手工删除会话/Key/撤销记录、清除审计身份或 stamp 旧 revision 来绕过拒绝（`log_cleanup` 按 90 天保留期的例行清理除外）；备份恢复也须另行授权并评估撤销状态倒退，必要时轮换签名密钥并撤销受影响凭证。上述步骤是操作要求，不表示本次已执行生产迁移或部署。

**0024 存量升级与拒绝处置**（[迁移实现](../../backend/alembic/versions/0024_pending_dividend_method.py)）：先读取全部 `event_source=tushare/status=pending/event_type=reinvest_dividend` 候选，只转换原检测器形态（CN_OTC、除息日晚于登记日、平台明确、无父/子记录、无确认派生值或方式专属字段），并要求同组合除息日起没有市值快照。仅改类型，身份、公告、金额、备注及时间原样保留；旧 `div_cash` 缺失或非法也不改值，留待新版本补录后选择方式。manual、confirmed、cancelled 及其他类型不动，重复升级空转。

普通/快照级联回退会清空确认时间和计算值，不能凭这些列为空断言「从未确认」；迁移还检查保留的净值及 `audit_log` 的 `confirm/unconfirm/cascade_unconfirm` 动作（按资源类型与字符串 ID 匹配）。审计是 best-effort 且可清理，无日志不构成历史未确认的证明。任一候选非标准、有确认痕迹或快照依赖，**本条迁移在任何 DML 前整批拒绝并列出所有异常 ID 与原因**；另获授权逐笔核实后重跑，不跳过坏行、不自动清字段或删快照。拒绝只证明 0024 零业务写入，不证明同次 prepare 的前序迁移没有执行，仍按 §2/§7.4 判断现场。

## 5. 自动化配合（deploy.yml + server_deploy.sh）

CD 不构建（消费 CI `image-smoke` 产出并经 `release_bundle.py verify` 校验的发布包），服务器端由 [`scripts/server_deploy.sh`](../../scripts/server_deploy.sh) 在 `flock` 内执行统一状态机。子命令与参数、目录和记录文件、退出码、保留窗口、探活/拉取参数以该脚本头部说明、常量及实际分支为唯一事实来源；workflow 侧的祖先关系与部署前检查见 [`.github/workflows/deploy.yml`](../../.github/workflows/deploy.yml) 和 `scripts/deploy_ancestry.py`。本节只保留人工决策必须理解的安全条件与事故理由，具体判定与操作命令见 §2/§3、§7 和 workflow 输入，失败对照见 §7.4，不再复制一份实现台账。

- **整包校验与探活是激活前置**：发布包身份、完整性和 digest 镜像校验通过后才进入 DB 判定，`current` 原子切换后执行脚本定义的三路探活。宿主侧 curl 探活必须与主机代理设置**解耦**（#661）：sshd 以 `bash -c` 执行远程命令时仍会 source `~/.bashrc`，非交互 CD 会话可能继承 `ALL_PROXY`，使 curl 把数字 IP 也交给 SOCKS 代理远程解析，探测对象变成「代理机的 127.0.0.1」。主机侧 `no_proxy` 只是历史止血项，**不是部署前提**；换机或重装未配置它不应导致假探活。
- **DB 兼容是激活与写库前置闸门**：preflight 使用目标发布自己的镜像只读探测；待迁移、缺表、未知 revision、探测错误或迁移指纹不一致时，不激活、不写库，转显式 migrate。普通无待迁移发布可自动上线，不要求第二位 reviewer。
- **migrate 是显式授权动作**（workflow_dispatch `action=migrate`）：授权绑定准确 release-id 与预期 DB 状态，锁内重验后由 `prepare` 在 MySQL 命名锁内再验，并在 DDL 前持久化现场。失败不自动回滚、不自动 downgrade，按 §4 人工决策。fingerprint 绑定 database identity（含账号），`--expect-state` 必须取自将执行 prepare 的同一账号；不要复用其他账号的 status 输出（2026-09-25 演练实测）。
- **激活后失败不盲翻**：先落失败记录与现场标记；仅当**数据库未被本次动作改变**且上一发布对当前 DB 探出 `ready` 时，才恢复整包并重新探活。恢复条件不成立或恢复也失败时保留现场；DB 已迁移后禁止自动回退镜像，按 §4.1 前滚修复。
- **记录与旧任务拒绝**：accepted 记录、last-known-good 和失败标记的文件格式/推进时机以脚本为准；手动回滚**不降级** auto 记录，探活通过后才推进 last-known-good。auto 部署由 workflow 验证主线祖先关系（docs-only 提交推进 main 不误挡），并在服务器锁内重读 `--expect-accepted` 快照；排队期间被更新任务插队的旧部署必须拒绝，不能覆盖已接受的新发布。
- **镜像回收不能只靠 `docker image prune`**：发布按 `images.env` 的 digest 引用拉取，落地镜像始终带 digest，而 prune 只清理无 tag 的 dangling 层（#662 曾出现 249 张 / 31.87GB 打满 40G 根盘）。成功后的回收按「被删发布独占且无幸存引用」的 digest 显式删除；`current`、last-known-good 与失败现场引用的镜像必须保护，回收失败只警告、不回撤已健康部署。保留窗口与具体实现以 `KEEP_RELEASES` / `mark_success` 为准。**回滚或重部署镜像已回收的保留发布时按 digest 重拉是预期行为**；registry 不可达时停在拉取阶段，不改动运行状态。
- **磁盘检查必须早于任何落盘**：CD 在 `mkdir`/`scp` 前检查根盘可用空间，避免跑到一半才撞满磁盘、既无失败现场也无 accepted 记录（#662）。检查路径、阈值及其推导以 `deploy.yml` 该步骤注释为准；只测根盘的前提是 `/var/lib/docker` 与 `/opt/investring` 同盘，data-root 迁移后必须重核。
- **拉取重试只覆盖快速失败**：瞬时 mirror/OCI 错误可按脚本参数有界重试（#706：`docker.m.daocloud.io` 的 OCI referrers 502 事后手工重试即成功）；耗尽后先区分「mirror 抖动/不可达」与「digest 已被 registry 回收」，前者重跑同次 Deploy，后者修发布包引用。重试次数/间隔及其输入校验以 `pull_images` 为准。**建连后不返回的拉取不会被重试中断**；脚本与部署 workflow 未设单独的拉取超时，挂起期间仍持部署锁，后续任务会被拒。遇到「部署迟迟不结束」按挂起排查，不要等待重试耗尽，也不要误判为普通并发冲突；任务最迟受 GitHub Actions 作业超时约束，具体值以仓库/平台设置为准。
- **秘密与证书永不进发布链**：`.env` 与 `certbot/www` 由服务器人工维护，发布目录只建立脚本定义的共享链接；CD 不复制、不回滚、不重建它们。清理或打标记失败不撤回已健康的部署（只警告）。
- **探测诊断须受控访问**：bootstrap status/check 的 Compose 与进程 stderr 写入服务器端一次性诊断日志，具体文件名、权限及哪些子命令建日志以脚本的 `acquire_lock` / `mktemp` 实现为准；脚本不自动清理这些文件。探测失败只在消息中引用服务器路径，不把原文转发到 CI；经授权登录查阅，分享前先脱敏。重试不覆盖旧日志，故障处理后由部署用户按需清理。

自动化不证明的部分：`ready` 与指纹一致只覆盖 schema/迁移内容，不证明业务数据向后兼容；跨不可逆迁移（§4.3）的版本回退仍然只能人工前滚或走 RDS 快照。

## 6. 演练记录

### 2026-07-31 本地 alembic 层演练（已完成）

- **环境**：本地（WSL2，无 docker），alembic 1.13.1 + SQLite 临时库；两套迁移目录模拟
  新旧镜像（旧=仅 0001，新=0001+0002），流程与生产 `env.py`/lifespan 行为一致。
- **步骤与结果**：
  1. 新目录 `upgrade head` → DB 至 `0002 (head)`（模拟失败版本已执行新迁移）。
  2. 切换旧目录 `upgrade head` → **复现故障**：`FAILED: Can't locate revision identified by '0002'`，退出码非 0。确认「旧镜像启动即崩」推断成立。
  3. 判定逻辑：DB revision `0002` 不在旧目录 revision 集合中 → 正确报告迁移缺口。
  4. 路径 B：用新目录 `alembic downgrade 0001` 成功，`current` = `0001`。
  5. 再以旧目录 `upgrade head` → 正常返回 `0001 (head)`，**旧镜像可恢复启动**。
- **结论**：故障机理、判定命令、downgrade 恢复路径三者均验证通过。

### 2026-09-25 隔离容器全链路演练（已完成）

- **环境**：WSL2 + Docker Desktop 28.1.1 / Compose v2.35.1；镜像自 `bc51edd` 构建（带
  `GIT_REVISION` OCI 标签）；隔离 MySQL 8.4；全部资源唯一后缀并自动清理，未接触生产。
- **最终镜像冒烟**（`scripts/smoke_images.py`，**17/17 通过，rc=0**）：镜像 OCI revision
  与目标提交一致 → 空库 `status(empty) → prepare → check(ready)`（heads=[0018]）→ E2E 种子
  → **仅 DML 权限的运行账号启动后端**且 `/health` 200（运行期零 DDL 的强证明）→ 前端
  Next rewrite 代理登录签发 token → 真实 `nginx.conf` + 自签 SAN 证书：80→301、HTTPS
  `/health`（backend upstream）、`/login`（frontend upstream）、`/api/` 登录全部通过。
- **存量库升级演练**（单镜像 `downgrade -1` 模拟存量旧 head，rc=0）：
  1. 空库 prepare → `ready`（revisions=[0018]）；
  2. `alembic downgrade -1` → 0017；`status` 如实报 `migration_required` 且
     `missing_not_null` 列出 6 处 product_code（与 0006 漂移形态一致）；
  3. **过期授权拒绝**：用 downgrade 前的旧指纹 prepare → "Database state changed"
    （exit 2），零 DDL；
  4. 用**将执行 prepare 的同一账号**的 status 指纹重新授权 → upgrade → `ready`；
  5. `check` 通过；运行账号（仅 DML）只读 status 复核 `ready`。
- **演练发现并修复的真实问题**：
  1. **#537 存量 schema 漂移（真实存在）**：0006 的 `alter_column` 未传 `nullable`，
     MySQL `MODIFY` 整体替换列定义，6 张表 `product_code` 的 NOT NULL 被剥离——2026-08
     起每个经「create_all→upgrade」初始化的库（含生产）均受影响；0018 前滚修复（§4.3）。
     漂移库实测：`migration_required` → NULL 行拒绝（零 DDL）→ 授权 prepare → `ready`。
  2. 授权指纹绑定**连接身份**（database_identity 含账号）：`--expect-state` 必须取自
     将执行 prepare 的同一账号的 status；服务器端单账号（.env）路径天然一致。
  3. 冒烟 harness 两处修复：生产镜像不带测试代码 → seed 只读挂载 `backend/tests`；
     Docker Desktop/WSL2 端口映射注册晚于 `run -d` 返回 → 端口查询改轮询等待，容器
     退出按检查失败处理并带日志尾部。
- **未覆盖项（如实记录）**：以真实旧镜像（tag-old）做双镜像「Can't locate revision」
  容器演练未执行——该机理已由 2026-07-31 alembic 层双目录演练复现（§上），unknown
  revision 的拒绝路径另有单元与服务器脚本测试覆盖；判断容器层增量低，需要时可补。

### 2026-12-19 `0031` 回滚演练处置决策（判定不执行）

- **决定**：不为 `0031` 做生产备份库回滚演练，也不为此新建生产备份。#997 原 B1／B10 中「真实生产备份库的数据量、元数据锁与部分成功演练」与「生产备份」两项经维护者 2026-12-19 判定不排期。
- **依据**：个人／家庭自用、单用户低并发；`0031` 的 `downgrade()` 完整实现且无拒绝条件，已在隔离 MySQL 8.4.7 跑过 `downgrade 0030` → 再 upgrade 往返，CI `backend-test-mysql` 对最新迁移常驻 downgrade/upgrade 往返（见 [后端指南](../../backend/AGENTS.md) §5）。演练的增量收益仅是真实数据量下的耗时与元数据锁等待观测，判定低于其成本。
- **接受的回滚策略**：含 `0031` 的发布出问题时一律走**路径 A 前滚修复**（§4.1），不走路径 B 降级回退。生产 `0031` 已 upgrade 并按固定基线 `60,30,545` 回填 79 个 key，走路径 B 会销毁这些 key 并要求重新盘点取新基线再回填（§4.3）；前滚不动数据。
- **不豁免的部分**：本决定只豁免「演练」，**不豁免备份**。若日后确有跨 `0031` 回退需要，仍须先按 §4.2 步骤 1 完成 RDS 手动快照并确认完成，降级后按 §4.3 重新回填；届时数据量若已显著增长，本段的隔离规模结论不可直接引用，须重新评估。

## 7. 待迁移发布的上线流程

自动部署停在 exit 4 是**设计内的安全停**，不是故障：发布包已 staged 到 `releases/<id>/`
（镜像已按 digest 拉取），`current` 未切换，数据库零写入。§1–§4 处理的是激活后失败，
本节是把待迁移发布正常上线。

### 7.1 前提

- 已取得**本次生产迁移的明确授权**：DDL 属生产写操作，授权只覆盖指定动作与范围
  （[根指南铁律](../../AGENTS.md#ai-agent-rules) 4）。**拿到指纹本身不构成授权。**
- 操作人能 SSH 到服务器执行只读探测。服务器地址、账号与密钥路径属私有配置，
  **禁止写入本仓库**（[文档规范](../reference/documentation.md#doc-content)）。
- 目标发布已 staged：`ls /opt/investring/releases/` 里有 `<sha7>-<run>.<attempt>` 目录。
  此时它**还不在** `state/accepted-releases.log` 里——该日志只在发布被接受后追加，
  exit 4 的发布只有目录、没有记录，别用「日志里查不到」判断发布不存在。
- **升级跨 0024 时，须另获停写授权并先停止全部旧 writer/scheduler，等待在途写事务结束，
  再取目标发布的 bootstrap 指纹并按下列流程授权迁移。** 初始化锁与指纹不冻结业务数据；
  旧代码可能把新类型当作「未知但可确认」，因此停写必须持续到支持待定类型的新版本通过
  check、上线及业务冒烟，不能让新旧 writer 混跑。失败时保持停写，按 §4 处置；这些操作
  须由获授权的执行者实施，本说明本身不授予停服务或生产写权限。

### 7.2 步骤

1. **取指纹**（只读，一次性容器 `--rm`）。必须用 **staged 发布自己的目录**：
   `server_deploy.sh` 的 migrate 分支会从这个目录重读状态并在锁内比对指纹。

   ```bash
   cd /opt/investring
   ID=<staged 发布 id>
   docker compose --project-name investring --project-directory "releases/$ID" \
     --env-file "releases/$ID/images.env" -f "releases/$ID/docker-compose.yml" \
     run --rm --no-deps -T backend python -m app.bootstrap status
   ```

   命令与 §3 同形，差别只在 `$ID` 取 staged 目录而非 `current`。exit 4 的提示文案里那段
   `docker compose …` 是省略号占位，**不可直接粘贴执行**，按上面展开。取输出最后一行
   JSON 的 `fingerprint`（64 位）。
2. **核对状态**：`state` 为 `migration_required`；`revisions` 是旧 head、`expected_heads`
   是新 head 且**单一**（多 head 或 `unknown_revision` 停止，转 §2）；`missing_tables`
   **恰好只包含本次迁移将要新建的表**、`missing_columns` **恰好只包含本次迁移将要新增的列**，
   `missing_not_null` 与 `missing_tasks` 为空——多出任何一项都说明库与代码的差距不止本次迁移，
   停止并转 §2 人工决策。（差集语义见 `app/bootstrap.py::status`：`missing_tables` = 模型要求的表集 − 库内实际表集，
   故**新建表型迁移**执行前该表必然在列、`missing_tables` 不为空；`missing_columns` 仅统计已存在表所缺的列，
   加列型迁移才非空。旧文「`missing_tables` 为空」只对加列型迁移成立，对建表型会误判正常待迁移态为异常。）
3. **人工核对迁移内容**：读目标区间每条迁移的 `upgrade()`，并对照 §4.3 确认其
   `downgrade()` 是否实现、是否有损。**上线后还能不能回退，在这一步就已确定。**
4. **授权后 dispatch**（`--expect-accepted` 由 CI 自己读服务器记录，人工不提供）：

   ```bash
   gh workflow run deploy.yml --ref main -f action=migrate \
     -f release_id=<发布 id> -f expect_state=<64 位 fingerprint>
   gh run watch <run id> --exit-status
   ```

   `action=migrate` 不只迁移：`prepare` 与迁移后 `check` 通过后紧接 `activate` → 三路探活
   → `mark_success migrate`，即**一次 dispatch 同时完成 DDL 与上线**。

**指纹有效期**：`fingerprint` 是整个 status 字典的摘要（`app/bootstrap.py::status`），
只由 schema / revision / 计划任务构成，**不含业务数据**——交易与快照照常写入不会让它失效；
任何人在此期间执行 DDL 都会让锁内重验失败（exit 4，零写入），重新取指纹即可。

### 7.3 成功判据

- run 全绿，「执行部署」步骤日志出现 `✅ 迁移升级完成: <发布 id>`；
- 该步骤打印的迁移后 status JSON 为 `"state": "ready"`、`revisions` 等于新 head、
  `missing_*` 全空，且 `schema_fingerprint` 与 `fingerprint` **都已变化**（没变说明 DDL
  其实没发生）。**仅执行 0024 的例外**：纯数据迁移不改列，`schema_fingerprint` 应不变，
  `fingerprint` 因 revision 前进而变化；迁移前 `missing_columns` 也应为空。还须在新版本
  抽查原候选只变为待定类型、其他字段未变，旧非法金额仍待补录，不以 schema 检查代替数据验收；
- 服务器上 `readlink -f current` 指向该发布；`state/accepted-releases.log` 追加了一行
  `kind=migrate`；`state/last-known-good` 已推进到该发布——**此后 rollback 的目标就是它**，
  而回滚镜像不会回滚 DDL（§5），跨有损迁移的回退能力见 §4.3；
- 三路探活通过，后端日志无 ERROR。按 `error` 关键字过滤会误报：`uvicorn.error` 是 logger
  名，其行级别是 INFO；
- **公网免认证冒烟**（nginx 代理了这两个后端入口，见 `nginx/nginx.conf`）：
  `GET /health` 应为 `{"status":"healthy"}`；`GET /openapi.json` 里应能查到本次改动引入的
  字段——这是「新代码确实在跑」的外部证据，不需要登录。带认证的 `/api/*` 在未登录时返回
  401 JSON，这本身也证明后端已启动且 lifespan 的只读 `bootstrap check` 通过（不 ready 会
  拒绝启动，nginx 侧表现为 502）；
- **业务冒烟**：登录后抽查受本次改动影响的数据（新列可读写、相关列表口径未变）。

### 7.4 失败与恢复

| 现象 | 含义 | 处置 |
| --- | --- | --- |
| exit 4，「DB 状态已变化」 | 授权后有人执行过 DDL，指纹失效 | 重走 §7.2 步骤 1 重新取指纹与授权；未写库 |
| exit 4，`state=unknown_revision` / `error` | 迁移缺口或探测失败 | 停止，按 §2 人工判定，不要重试 |
| exit 6 | `prepare` 或迁移后 `check` 失败 | **无自动回滚、无自动 downgrade**；DDL 前状态在 `state/migrate/<ts>-<id>.json`，按 §4 决策 |
| exit 5 | 迁移已成功但激活/探活失败 | DB 已改 ⇒ 不回退镜像（§5）；按 §4.1 前滚修复 |
| exit 3 | 排队期间有更新的部署介入 | 服务器已接受更新发布；核对 `accepted-releases.log` 后重新判断是否仍需本次迁移 |

