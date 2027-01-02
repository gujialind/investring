# 前端共享组件契约

> **持有范围**：本文件持有前端共享组件的实现契约——入参、判序、缓存键、失败/加载形态、已知边界与对应 E2E。视觉与交互口径仍以 [visual-spec](../design/visual-spec.md) 为准，业务规则归 [业务规则](business-constraints.md)，E2E 细则归 [E2E 指南](../../frontend/e2e/AGENTS.md)；本文件只写「改这些组件必须遵守什么」。
> **路由**：改 `components/shared/` 下的失败态、快照停更提示、任务状态卡、确认类弹窗（含分红预选、录入防重确认）或 Dialog 限高/滚动时，先读本文件对应节；新增同类组件沿用同一契约。

## 1. 确认类弹窗：统一走对应 `/preview` 端点

**确认类弹窗统一走对应 `/preview` 端点**：`TradeConfirmDialog`（`useTradePreview`）、`SubscriptionConfirmDialog`（`useSubscriptionPreview`）、`EventConfirmDialog`（`useShareChangeEventPreview`，#424）。**不要直接渲染列表行的计算字段**——pending 阶段这些字段是 NULL，直接渲染会被格式化兜底成误导性的 `0.00`（#424 的成因）。**只读例外（#754，L2 评审回填）**：只读详情弹窗（如 `event-detail-dialog`）允许渲染行内计算字段，前提有二——弹窗无任何写操作入口（编辑/确认/取消一律回列表操作列），且数值全部走 `format*` 兜底 `--`（null 不折 `0.00`）；带确认动作的弹窗不适用本例外，确认类流程仍走 `/preview`。约定的五条：① hook 用 `retry: false` + `staleTime: 0`（弹窗重开必 refetch，预览值即确认值，不得基于过期值确认）；② 加载态取 `isLoading || isFetching`；③ 错误经 `ConfirmInfoDialog` 的 `error` 通道展示并禁用确认按钮（`getErrorMessage` 已解出后端 `detail.message`，**不要再叠「预览失败：」前缀**）；④ 内容区加 `data?.preview` 守卫，避免重开命中缓存时先渲染上一次的值；⑤ **弹窗内的业务输入必须进 preview 的 query key**（#493：调仓确认的到账日/到账平台经 `queryKeys.trades.previewWith(id, options)` 分键），否则用户改了输入仍读旧预览、把过期值当确认值提交；与后端缺省同值的选项要**归一为「不传」**，避免同一有效选项分裂出多个缓存键。同域的**列表列**若该状态下方未计算，显示 `--` 而非 `0.00`。

## 2. 分红方式预选与沉淀（#887）

**确认弹窗分红方式预选与沉淀（#887）**：`EventConfirmDialog` 对 `dividend_pending` 经 `useDividendConfigResolve` 调 `GET /api/dividend-configs/resolve`（键=事件键 + `entitlement_date`，`retry:false`/`staleTime:0`）做**呈现层预选**：命中且 `choice` 仍 undefined 时以配置方式初始化候选（仅方式，适用日期仍须用户按形态填写），并按 `source` 标注「系统默认，未确认过」（default）/「配置值（自动落地回退）」（explicit）；**用户手动改选后异步到达的预选不覆盖**（choice 已定义即跳过）。后端确认路径零改动、不读配置补方式。「记住本次方式」默认不勾选，经 `onConfirm(selection, remember)` 传父组件 `ShareChangeEventsContent`，**确认成功后**才调 `POST /api/dividend-configs` 沉淀 explicit（`from_confirmation=true`，后端取 `effective_from=max(事件权益登记日, 业务当日)`，以消除迁移 default 行对更早 explicit 的遮蔽；配置页/CLI 自选日期不受影响），沉淀失败独立 toast、不回滚已成功的确认。CN_OTC 持仓行配置管理入口在 `PlatformDetailContent`（仅 `market==="CN_OTC"` 出现，HK/场内无入口）→ `DividendConfigDialog`。

## 3. 读侧查询失败态：`QueryErrorState`

**读侧查询失败态单点 = `components/shared/QueryErrorState.tsx`**（#647/#655/#663）：**失败态 UI 呈现口径（失败≠空态、Dialog 内 destructive inline Alert 分工、局部加载态 aria-busy）见 [visual-spec](../design/visual-spec.md) §14，本节只持组件入参 + 实现要点 + 台账指针**。入参 `error` + `onRetry` + 可选紧凑 `className`（卡内 `mt-3`、页级/区块级用缺省 `py-8 text-center`，与 `EmptyState` 同尺寸）。三条不得漂移的实现要点：① **判序：`isError` 分支必须排在「长度为 0」之前**（失败≠空态原则）——只解 `data`/`isPending` 而不解 `isError` 时，后端故障会被说成「这个区间没有净值」；② 组件不在 vitest 覆盖率分母内（分母口径见 [frontend/AGENTS.md](../../frontend/AGENTS.md) §3「覆盖率阈值」），**改一处失败呈现必须同批改一条 E2E 断言**（`page.route` 造 500 → 断该卡含后端消息、不含同页空态文案、重试可见），否则判序被改回去不会让任何门禁变红；③ 判序**不可观测时不要顺手重排**——`ProductsContent` 保留 `products.length === 0 &&` 前件（实测请求失败时 react-query 清空 `data`、旧行集不在屏上，重排不改变可见行为）；真要改成失败优先，先造出「失败但保留旧数据」的形态再改。**#681 归零的是「本组件同形副本」，#683 归零的是「当时登记的那批未接入调用点」（历史数量见 issue #683），两者都不等于「全仓读侧失败路径已收敛」**：Dialog 内走 destructive inline Alert 属既有分工；同族与页面级入口（`src/app/**`、`components/layout/`）仍有未接入失败态的调用点（名单、逐处取数行与计数依据见 issue #683 正文「同类剩余面」表与「口径外新发现」；#902 的 `AssetClassificationsContent` 属半收敛类、不满足入表条件故不计入）；**这份名单非穷尽，不要当穷尽基线对账**。平台详情那条 E2E **不能只断一个端点**——页级守卫是 `productError || platformError`，`onRetry` 必须两条一起发，只重发一条整页不恢复但不报错、静态门禁全绿，故该用例以「点击前放行 mock → 两个 `waitForRequest` → 断整页恢复」做联合归因。改这些时按 [visual-spec](../design/visual-spec.md) §14 的失败≠空态原则重新推导，不套用「已归零」，也不得据本条反向推定其余已收敛。卡片数据区的局部加载态（在途保留旧值 + 显式 `aria-busy` 状态标记，#683 D-1 外推）亦属该口径。

## 4. 快照停更提示：`SnapshotCatchupAlert`

**快照停更提示 = `components/shared/SnapshotCatchupAlert.tsx`**（#906，双端详情页共享）：消费 `useSnapshotStatus` 的 `catchup_pending_dates`（最新快照日之后至业务昨日应生成而未生成的 SSE 交易日，后端 trailing 缺口口径），非空渲染 Alert（`data-testid="snapshot-catchup-alert"`，带 `data-auto-snapshot-enabled` 分流标记）、空不渲染；台账型/closed/draft 无基线后端恒空（closed 属刻意停更，自动快照只推进 active）。**它是数据态提示而非查询失败态**——不走 `QueryErrorState`（请求成功、只是快照停更）。**按 `status.auto_snapshot_enabled` 分流（#998 A5）**：`false`（手动维护，停更是预期状态）→ 中性 `Alert` default variant，只陈述「自动快照已关闭 + 缺口数」并给「手动生成 / 在组合设置中开启自动快照」两个出口，**不得**落 destructive、也不得写「可能因取价失败/产品行缺失被挡」；`true` → 保留 destructive 与「请查任务执行日志或尝试重算」。精确失败原因留 follow-up。落点：双端详情页 draft 引导 Alert 之后、内容区之前（`!isLedger` 才挂载，台账型不请求）。E2E `e2e/snapshot-catchup-alert.spec.ts`（自动快照关闭/开启两分支 + 追平/台账/draft，双端）；目检 `--scenario snapshot-catchup-alert`（API 造的隔离组合默认关闭自动快照，故截到的是中性分支；destructive 分支形态自 #906 未变）。

## 5. 录入防重确认层（#994 / #995 / #996）

**自然键重复错误由写操作所在 Dialog/页面承接，不再弹同内容 error toast**：mutation 的全局 `onError` 对对应 `DUPLICATE_*` code 静音，局部 `onError` 保存首次 payload 与 `error.details` 后打开 `AlertDialog`；其他错误仍走原 toast/inline 通道。确认层必须展示能帮助核对的已有记录标识、方向/日期/金额及状态；现金转移还需区分「本次提交的 `cross_day`」与「已有组按 buy 确认日推导的 `cross_day`」，不能把二者混成一个字段。**返回核对只关确认层、不重发请求，原输入保留**；「仍要提交」经 `buildDuplicateRetryPayload` 在原 payload 上追加 `allow_duplicate: true`，不重新解析表单。成功后关闭两层弹窗并沿用原 mutation 的缓存失效；若放行后遇到余额等新错误，主表单保留且该错误正常提示。非 modal 主 Dialog 上的确认层按钮可能触发外部关闭，确认层打开时必须在主 Dialog 的 `onOpenChange(false)` 统一拒绝关闭；不要在主 `DialogContent` 的 `onEscapeKeyDown` 上 `preventDefault`，否则可能连上层 AlertDialog 的 Esc 也一起吞掉。重开主弹窗清空旧重复状态。E2E 至少断言：无 error toast、返回不增加 POST、放行请求带标记、成功关闭两层。

## 6. Dialog 限高与滚动（#640 / #910）

**给 Dialog 限高只改内层容器，`DialogContent` 自身不得带 `overflow-*`**（#640 U-1）：`ui/dialog.tsx` 的 #191 方案 C 把 Dialog 内 Popover 的 Portal 容器**设为 DialogContent 节点本身**（`DialogPortalContainerContext`），滚动容器是它的**子节点** `div.relative.grid max-h-[min(calc(100dvh_-_2rem),44rem)] overflow-y-auto`（`relative` 让 Radix Select 的隐藏原生 `<select>` 等绝对定位表单控件以本容器为定位祖先而被内层裁剪，不撑大外层 `scrollHeight`，#1156）——那句「滚动容器与弹层平级，故不被 overflow 裁剪」只对**内层**成立。把 `max-h-[90vh] overflow-y-auto` 加到 DialogContent 自己身上，弹层就落进裁剪盒：月历底行被裁到 Dialog 盒底以下、那点落在遮罩上，**连人带表单一起把弹窗关掉**（不是「点了没反应」）。**裁剪区的可达性分端，不要写成全称**（#640 第四轮实测）：WebKit 下容器不产生溢出高度（`scrollHeight == clientHeight`），被裁的格子既点不到也滚不到；Chromium 下弹层自身把 `scrollHeight` 顶过 `clientHeight`，滚轮与 `scrollIntoViewIfNeeded` 都能救回——故**同一缺陷双端表现不一致，承重端是 mobile/WebKit**，反证跑「桌面绿、移动红」既不等于没坏、也不等于两端都坏。高度上限内层已备好，无需在 Content 上再加一遍。**现状（#910）**：曾偏离本条的三处消费方（`ProductFormDialog`、`AssetClassificationsContent`、`ProductFilterDialog` 的 DialogContent 外层 `max-h-[90vh] overflow-y-auto`）已收敛移除，整体滚动归内层；`ProductFilterDialog` 结果列表的 `h-[40vh] overflow-y-auto` 是刻意保留的局部滚动区（`data-testid="product-filter-results"`），不属违规。共享几何断言见 `e2e/helpers.ts` 的 `expectDialogSingleScroll`。此收敛只覆盖这三处，**不是全仓任意写法外层 overflow 的穷尽清零**。

## 7. 首页任务状态卡：`TaskStatusCard`（#998）

**首页任务状态卡 = `components/shared/TaskStatusCard.tsx`**（#998，双端共享，admin-only），由 `DashboardSummary` 在顶部渲染 `<TaskStatusCard variant={variant} />`。

- **挂载与 admin gate**：**admin gate 必须在默认导出**（`useRoleCheck().isAdmin` 为假直接 `return null`），取数 hooks 全在内部 `TaskStatusCardBody`——`GET /api/portfolios` 是 `get_current_user`、后端不拦 viewer，「viewer 不渲染也不发请求」只能靠这层 gate；别把 gate 挪进 body，也别让 body 在 viewer 下挂载。
- **取数与缓存口径**：两个任务各 `GET /api/system/tasks/executions?task_code=<code>&page_size=1`（`useLatestTaskExecution`，键 `queryKeys.tasks.latestExecution`，**独立成键**——与执行历史 `useTaskExecutions` 的 10s staleTime 分开；本卡 `staleTime: 0` + `refetchInterval: 30s` + `refetchOnWindowFocus: true`，全局默认 staleTime 30s / 焦点不重取会让卡片长期停在旧状态）；自动快照范围走 `usePortfolioList({ status: "active", page_size: 100 })` 并只统计 `kind==='nav'`（`lib/taskStatus.ts::countAutoSnapshotScope`）。
- **首版边界**：不翻页、不按状态筛、不动后端；**组合数 >100 时范围统计不全**（待确认，未做分页）。
- **展示口径**：状态徽章一律经 `getStatusBadgeVariant` + `lib/taskStatus.ts::EXECUTION_STATUS_LABELS`（单点，卡片与执行历史共用，不各写一份）；失败摘要经 `lib/taskStatus.ts::summarizeExecutionError`（首行、首个 ` | ` 段、截断 120 字符、完整原文放 `title` 与展开态），**不消费 `error_stack`**；`records_*` / 时间 / 耗时缺失走 format 函数的 `--` 占位，不在 JSX 手写；自动快照全部关闭时 scope 落中性提示，且只有 `snapshot_generate` 真 `failed` 才附注「可能来自手动/定时空跑」。
- **深链**：桌面 `/settings?tab=logs&view=executions&task=<code>`、移动 `/m/settings/logs?view=executions&task=<code>`，由 `LogsContent` 的 `initialTab` / `initialTaskCode` 承接（未知任务码回落「全部任务」），`src/proxy.ts` 已保留 query。
- **验证**：E2E `e2e/task-status-card.spec.ts`（admin 四态/摘要/范围/深链/单次请求/失败态 + viewer 零请求，双端）。
- **同卡承载的取价例外待办**（#1198 PR2）：卡片底部渲染 `<NavExceptionTodo className="border-t border-border pt-3" />`，契约见 §8。

## 8. 取价例外待办：`NavExceptionTodo`（#1198 PR2）

**取价例外待办 = `components/shared/NavExceptionTodo.tsx`**（双端共享，admin-only）。落点是两个既有位置：首页任务状态卡底部（§7）与设置页日志分区之上（`LogsContent` 顶部），首期不做独立页面。

- **挂载与 admin gate**：**admin gate 在默认导出**（同 §7 的理由——`GET /api/nav-exceptions` 读侧对所有登录用户开放，「viewer 不渲染也不发请求」只能靠这层 gate），取数 hooks 全在内部 `NavExceptionTodoBody`。
- **取数与缓存口径**：`GET /api/nav-exceptions?status=candidate&page_size=100`（`useNavExceptionCandidates`，键 `queryKeys.navExceptions.candidates`，`staleTime: 0` + `refetchOnWindowFocus: true`、**不轮询**——候选由快照任务编排层与显式 discover 产生，变化低频）；写侧 mutation 失效 `queryKeys.navExceptions.root`。
- **条件渲染**：无候选即 `return null`（同 `SnapshotCatchupAlert`），首载未落定也不渲染——本区块的「空」就是不存在，不把「还不知道」画成「没有待办」。读侧失败**必须**渲染 `QueryErrorState`，不得落进空态。
- **一键处置**：主操作「登记为例外并重算」= `POST /nav-exceptions/{id}/confirm`（`reason` 必填，缺依据后端 422 且不产生行）+ `POST /snapshots/generate`（证据里的 `portfolio_code` / `target_date` 单日）。**两步是各自独立的请求**：确认已落库后重算失败**不回滚确认**（例外是估值口径，重算可重试），故失败以 warning toast 回报「例外已登记，重算未完成」，不伪装成整体失败。次操作「驳回」走 `ConfirmDialog` 二次确认（驳回后同一键不再重复产出候选）。
- **证据文案单点**：`lib/navExceptionTodo.ts`（纯函数，colocated 单测）持有 `buildEvidenceLines` / `describeUpstreamRecheck` / `describeExceptionKey`——两个落点不各写一份；上游复查的分类码在此翻成中文，不上屏内部标识。
- **已知边界**：不翻页，`page_size=100` 为后端上限，超出时在说明行标注「共 N 条，仅显示前 M 条」。
- **验证**：目检 `scripts/visual-shot.mjs --scenario nav-exception-todo`（读侧 route mock 造三条证据形态；缺省 `/dashboard`，设置页须按端分跑：桌面 `/settings?tab=logs`、移动 `/m/settings/logs`）。

## 9. 新建事件弹窗：登记日权益份额只读带出（#999）

**新建份额变动事件弹窗的「权益份额（登记日快照，录入参考）」字段**（`components/shared/ShareChangeEventsContent.tsx`，仅新建弹窗；编辑弹窗/Update schema/公开 API 均不改）。该模式供后续共享表单（如 #1000）复用，改前先核对以下契约：

- **查询启用与缓存键**：仅弹窗打开、组合/产品/市场/事件类型齐备、登记日合法（`YYYY-MM-DD` 真实日历日）且平台级事件已选平台时启用；基金级不带 `platform_code`。键 `queryKeys.shareChangeEvents.entitlement(params)` 纳入全部查询参数（含 `event_type`/`platform_code`），`useEntitlementShares` 固定 `staleTime: 0` + `retry: false` 并透传 React Query `AbortSignal` 到 Axios；切换参数即换 key + 取消旧请求，且展示前再校验响应 `entitlement_date` 与当前参数一致，旧日期/旧产品慢响应不得覆盖新表单。
- **展示与提示**：`source=snapshot` 显示数值、`as_of` 来源与「确认时以后端按登记日重算为准」，值为 0 时明确提示「快照存在但当前口径无正份额」；`missing_snapshot` / `position_not_found` 字段为空并显示对应缺失提示，不得把缺失显示成 0；加载态 `aria-busy` + 局部提示且不阻断其他字段/手填；查询失败为内联非阻断提示，可手填后继续创建。
- **手改优先与重置**：用户编辑字段即标记手改，手改值优先于自动值；切换产品/市场/事件类型/平台/登记日、创建成功、取消或关闭弹窗时重置手改标记、字段错误与查询状态（`entitlementRoot` 清理）。提供「恢复快照值」清除手改并回到当前响应值（缺失/无持仓态回到空值与对应提示）。
- **提交 payload**：未手改时 POST **不得**包含 `entitlement_shares`（自动带出值只展示）；手改且非空才提交该字段，手改清空按未提供处理；负数/NaN/Infinity/非数字由前端字段级拦截且不发 POST。重复确认层 `allow_duplicate` 重试沿用原 payload，不丢失已手改值。纯函数与单测在 `lib/shareEventEntitlement.ts` / `lib/shareEventEntitlement.test.ts`。
- **验证**：E2E `e2e/share-change-event-entitlement.spec.ts`（有快照自动带出且未手改不带字段、无快照手填创建、切换日期竞态、查询失败非阻断、手改/恢复/负数与非法值拦截，双端）。
