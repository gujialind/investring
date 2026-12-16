---
rule_id: rule-product
authority: docs/reference/business-constraints.md#rule-product
load_when: backend/app/services/product_service.py, backend/app/services/market_data_service.py, backend/app/routers/products.py, backend/tests/integration/test_products_validation.py, backend/tests/integration/test_products_batch_data_source.py
invariants_test: backend/tests/integration/test_products_validation.py::TestNavLagDaysValidation, backend/tests/integration/test_products_validation.py::TestConfirmDaysValidation, backend/tests/integration/test_product_display_code.py::TestDisplayCodeDerivation, backend/tests/integration/test_products_batch_data_source.py::TestBatchEndpointContract, backend/tests/integration/test_products_crud.py::TestProductIsActive, backend/tests/integration/test_products_dimensions.py::TestDimensionMatrixValidation, backend/tests/unit/test_product_market_summary.py::test_flat_return_is_zero_not_missing, backend/tests/unit/test_product_market_summary_aggregated.py::test_full_windows_match_legacy_and_detail
---

# 规则单元：产品与市场（rule-product）

> 本切片持有 `rule-product` 完整正文（#1061 Phase 2）。入口锚点仍在 [business-constraints.md](../reference/business-constraints.md#rule-product)；frontmatter 机器字段由 `scripts/check_context_docs.py` 校验，语义覆盖仍需审查。

`product` 主键为 `(code, market)`；类型与市场取值以 [product_service.py](../../backend/app/services/product_service.py) 为准。**场内与场外的业务分支由 market 驱动**：

| 维度 | 场内（`market="CN_EXCHANGE"`） | 场外（`market="CN_OTC"` / `market="HK_MUTUAL"`） |
| --- | --- | --- |
| 价格来源 | 收盘价，调仓录入时必填成交价 | T 日单位净值，未同步则拒绝，不向前回退 |
| `confirm_days` | 恒 0，校验强制 | 缺省推导：境内场外 1、QDII 2、港互认 1 |
| `nav_lag_days` | 强制 0 | 逐产品独立设置，默认 0；QDII/港互认惯例置 1 |
| cancel | 不允许 | 允许 |
| 数据源 | tushare / akshare | tushare 不支持港互认，只 akshare |

- **估值滞后与确认间隔正交**：`nav_lag_days` 是 NOT NULL 独立列，不由产品类型/市场推导；只有 `confirm_days` 按 market + `is_qdii` 推导。`is_qdii` 只是展示标签、不参与取价分支。历史回填边界见[数据模型切片](../../backend/agents/data_model.md)。
- **数据源可切换（#880）**：净值型产品（ETF/OEF/LOF）的 `data_source` 可由管理员经产品编辑/创建切换 tushare/akshare；虚拟产品无数据源。**创建/换源净值型必须指定 market**（省略→422 `INVALID_DATA_SOURCE`，reason=market_missing）；切换/创建前须**连通检测**（目标源取一条真实净值，取不到拒绝且零写入，只回分类 reason；探测窗＝最近 10 开市日、港互认走 HKEX）；tushare 需 token，港互认只 akshare（`INVALID_DATA_SOURCE` / `DATA_SOURCE_PROBE_FAILED`）。**已披露取舍**：仅显式传入 data_source 的创建/换源触发源组合校验；只改 market/product_type 的 PUT 不拦（可能落 tushare+HK 静默不同步），存量另议。成功后 `data_source_status=pending`、清 `sync_error`、保留 `last_sync_at`，下次同步按新源。**历史净值默认保留**（回看窗内被新源覆盖、窗外保留，`price_record.source` 逐行留痕）；快照不自动重算。**日涨跌口径随源变化**（tushare 累计净值总收益 vs akshare 单位净值日增长率含除息、非仅除息日），账务输入不受影响。**分红**：akshare 场外经东财「分红送配详情」检测（#881），与 tushare 同口径建 `dividend_pending`（发放日差 1 天，自 #887 消费 pay_date；异常行取数层跳过、结构漂移响亮失败，见[runbook](../runbooks/dividend-detection.md)）；场内（CN_EXCHANGE）tushare 经 `fund_div` 自动检测并强制现金（#1066，直接用带 `.SH`/`.SZ` 后缀的产品机器码，不读分红方式配置），场内切 akshare 暂不检测、按产品级 skipped 留痕。仅实际变化记 diff-only 审计。
- **一码多市场**：LOF 的场内/场外是两条独立产品记录，只给 product_code 时必须显式指定 market。
- **净值增量同步窗口（#698）**：`nav_sync` 与不带 `start_date` 的 `sync-all` 下界＝min(MAX(price_date)+1 自然日, MAX 往前第 10 个交易日)，上界昨天；自动回补序列中间空洞（幂等 upsert，每产品每次恒 1 次上游调用）。代价：回看段每次重放并覆盖最近约 10 个交易日，窗内人工改库会被覆盖；更早空洞不自愈，用 `ir market sync --start-date/--end-date` 定点回补（显式 start_date 走 `price_history_sync`）。窗口逻辑单点 `resolve_incremental_start_date`，不得各写一份。取价口径不变：`MISSING_NAV` 严格取指定日、禁止回退（#96/#228/#591）；回看只放宽请求区间。
- **数据源批量切换（#882）**：管理员经产品列表当前页多选（显式 ≤50，不接受「按筛选全选」）+ 确认，或 `ir product batch-set-data-source ... --yes`；`POST /api/products/batch-data-source`（admin）整批预校验 + 源级快检后建异步 job（串行探测超 nginx 超时）。**整批拒绝零写入**：超限/重复/非法/市场不兼容/虚拟/不存在 → 422；源级整体故障（不可达/鉴权/token 缺失）整批早拒，产品级 no_data 不早拒。**同值 no-op**：校验与快检只作用于实际换源子集；全同值批次跳过快检但建 job，逐项记「同值无变更」（不探/不写/不审计/不重置）；混合批次只对首个实际换源产品快检一次。**逐产品 checkpoint**：通过则写 + 状态重置 + diff-only 审计 → commit → 台账；失败该只 skipped、其余继续（否决跨远程单事务）。台账经 `GET /api/sync-jobs/{id}` 与 `/{id}/details` 读取（不写 NavSyncDetail）。同类型单 active 锁（与价格同步/快照重算互不阻塞）为**尽力而为**（无 DB 互斥，极端并发可起两个，维护者 2026-11-17 接受）。启动期 `recover_orphan_jobs` 清孤儿 job。**不支持运行中取消**；恢复＝反向批量切回（台账 old_source）+ 逐产品审计 + 必要时 sync-history，快照内价格手动 recalculate。
- **机器码与显示码分离（#705）**：`product.code` 是机器键——境内带 `.SH`/`.SZ`/`.OF` 后缀，港互认为东财 10 位基金码；路由、外键、CLI 入参、快照/交易关联键一律用机器码，不改写、不归一。读侧派生 `display_code`：境内去后缀，港互认取 `hk_sale_code`（6 位内地销售码，DB 列、存量已回填），以「销售码（机器码）」并列，销售码为空回落机器码（不空、不报错）。显示码只读，不参与取价/份额/现金；搜索同时命中 `code`/`name`/`hk_sale_code`。港互认建档接受 6/10 位，经东财排名表归一为 10 位机器码 + 6 位销售码，映射不可得即拒（422 `HK_CODE_UNMAPPED`，含查无/上游不可达/akshare 未安装）；其余市场与 CLI 不归一。
- **虚拟产品**：`CASH`、`product_code="IN_TRANSIT_BUY"` / `product_code="IN_TRANSIT_SELL"` / `product_code="IN_TRANSIT_DIVIDEND"`（分红在途，#522）与基金同构（`market=""`、`confirm_days=0`），不可直接交易，只由业务流程生成；三类在途均为 `product_type="IN_TRANSIT"`，五维标签全 NULL。
- **五维分类**：asset_class / region / style / size / segment 相互正交，必填/禁止关系由 DB 两张规则表驱动。**五维正交 ≠ 互斥分桶**：持仓二级组合键是入选维取值元组的互斥划分，一卡恰属一组（#915），不得把不同维度取值并列成同级分组（会重复计资产）。分类仅在读侧派生、快照表无分类列；不得在写侧或快照链引入 asset_type 冗余（#128）。
- **批量分类（#942）**：`POST /api/products/batch-tags`（admin）接受当前页显式 `(code, market)` 清单（1–50，拒绝重复/不存在/虚拟）和仅含五维的 `tags` patch；省略保持、显式 null 清空。以服务端当前值合并后复用分类矩阵校验，仅实际改变字段的新值要求启用；改大类不隐式清空未选维度。先整批校验再单事务写入，任一失败整批不改（区别于批量换源的逐项 checkpoint）；响应计实际修改/未变化，变化逐产品 diff-only 审计；不触发行情/快照/账务，不新增分类历史。
- **列表行情与收益（#942/#1010/#1077）**：`include_metrics=true` 才返回只读 `market_summary`；默认选择器不读收益，新建优先当前页批量取数。`sort=return_desc/return_asc` 按 `return_period=m3/y1/y3` 对全部筛选结果计算后分页，null 两向末尾、0 正常、平手按 code/market；不逐产品取曲线或访问外部源。收益排序摘要按请求编号在数据库侧取全历史计数与首/末/三窗基准后复用同源收益计算；同一请求的筛选、总数与各次取数共用只读一致快照。行情聚合查询按每批 450 只产品分批，≤450 只至多 3 条行情 SELECT，超出按 450 只递增，避免 SQLite 复合 SELECT 项数硬上限。MySQL 按库排序规则等值匹配行情键并回填请求原键，不改写机器码，也不以 Python `lower/strip` 复刻等价类。最新值/日期取自同条 PriceRecord 的 `unit_price`/`price_date`（场内收盘、场外净值），与 `last_sync_at` 无关。收益与详情同源：累计非空记录不足单位序列一半时回退，覆盖率按全历史；m3 回溯 90 自然日、y1/y3 回溯 1/3 日历年，窗口起点当日或之后首条记录到序列最新日，不足完整窗口为 null，不用成立以来替代。返回实际 basis 与收益截止日（可不同于最新行情日）；当前净值/价格比值不是严格分红再投资总回报；missing/history_insufficient/not_applicable/invalid_base 与读取失败分开，不伪造 0 或现金净值。
- **产品停用（#856）**：`product.is_active`（NOT NULL、默认 true，DB 列、存量已回填）合并清盘/暂停两态。**只挡新增调仓**——`create_trade` 对停用产品抛 422 `PRODUCT_INACTIVE`（买卖同挡）；存量 pending 交易 confirm/cancel/PUT、份额变动事件（了结走 `forced_adjustment`）、快照估值与净值同步、所有读路径不受影响。`update_trade` 无 product_code，创建单点即够。虚拟产品禁止停用（422 `SYSTEM_PRODUCT_PROTECTED`），避免「已停用却仍在记账」。创建恒 active（`is_active` 不进 `ProductBase`）；`GET /products?is_active=false` 只回停用，不传返回全部（含停用）；调仓下拉只列启用产品，份额事件表单仍含停用产品。
