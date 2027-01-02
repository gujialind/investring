import { describe, it, expect } from "vitest";
import { queryKeys, normalizePreviewOption } from "@/lib/queryKeys";

// #344 防回归：mutation 失效键必须是列表键的真前缀，否则
// invalidateQueries 逐元素匹配失配、列表不刷新
describe("queryKeys.shareChangeEvents", () => {
  it("byPortfolio 是任意 list 键的真前缀", () => {
    const prefix = queryKeys.shareChangeEvents.byPortfolio("P1");
    expect(prefix).toEqual(["share-change-events", "P1"]);

    const listKey = queryKeys.shareChangeEvents.list("P1", { page: 1, page_size: 20 });
    expect(listKey.slice(0, prefix.length)).toEqual(prefix);
  });

  it("list(code) 少传 params 产生尾 undefined 键，并非真前缀（失效失配根因）", () => {
    const shorthand = queryKeys.shareChangeEvents.list("P1");
    expect(shorthand).toEqual(["share-change-events", "P1", undefined]);

    const listKey = queryKeys.shareChangeEvents.list("P1", { page: 1 });
    expect(listKey.slice(0, shorthand.length)).not.toEqual(shorthand);
  });

  // #424 确认预览键：与列表键同域但不互相吞掉——写成 ["share-change-events", id] 会与
  // detail 语义撞车，且被 byPortfolio 前缀失效连带刷掉（预览值即确认值，staleTime=0 自管刷新）
  it("preview 键形如 [域, id, 'preview']，与列表/前缀键均不同", () => {
    expect(queryKeys.shareChangeEvents.preview(7)).toEqual([
      "share-change-events",
      7,
      "preview",
    ]);
    expect(queryKeys.shareChangeEvents.preview(7)).not.toEqual(
      queryKeys.shareChangeEvents.preview(8),
    );
  });
});

describe("queryKeys.shareChangeEvents.previewWith（#775 完整候选）", () => {
  it("省略候选沿用事件，与显式现金/再投候选不同键", () => {
    const existing = queryKeys.shareChangeEvents.previewWith(7);
    const cash = queryKeys.shareChangeEvents.previewWith(7, { event_type: "cash_dividend" });
    const reinvest = queryKeys.shareChangeEvents.previewWith(7, { event_type: "reinvest_dividend" });
    expect(existing).toEqual(["share-change-events", 7, "preview", null, null, null]);
    expect(cash).toEqual(["share-change-events", 7, "preview", "cash_dividend", null, null]);
    expect(reinvest).toEqual(["share-change-events", 7, "preview", "reinvest_dividend", null, null]);
    expect(existing).not.toEqual(cash);
    expect(cash).not.toEqual(reinvest);
    expect(cash.slice(0, 3)).toEqual(queryKeys.shareChangeEvents.preview(7));
    expect(cash).not.toEqual(queryKeys.shareChangeEvents.previewWith(8, { event_type: "cash_dividend" }));
  });

  it("两种日期各自参与缓存键，null 与省略同义", () => {
    const base = queryKeys.shareChangeEvents.previewWith(7, { event_type: "cash_dividend" });
    expect(queryKeys.shareChangeEvents.previewWith(7, {
      event_type: "cash_dividend", cash_pay_date: null, share_confirm_date: null,
    })).toEqual(base);
    expect(queryKeys.shareChangeEvents.previewWith(7, {
      event_type: "cash_dividend", cash_pay_date: "2026-10-26",
    })).toEqual(["share-change-events", 7, "preview", "cash_dividend", "2026-10-26", null]);
    expect(queryKeys.shareChangeEvents.previewWith(7, {
      event_type: "reinvest_dividend", share_confirm_date: "2026-10-27",
    })).toEqual(["share-change-events", 7, "preview", "reinvest_dividend", null, "2026-10-27"]);
  });

  it("现金到账日选择除息日归一后与省略日期同键，仍保留完整候选的方式", () => {
    expect(queryKeys.shareChangeEvents.previewWith(7, {
      event_type: "cash_dividend",
      cash_pay_date: normalizePreviewOption("2026-10-26", "2026-10-26"),
    })).toEqual(queryKeys.shareChangeEvents.previewWith(7, { event_type: "cash_dividend" }));
  });
});

describe("queryKeys.shareChangeEvents.entitlement（#999 登记日权益份额）", () => {
  const base = {
    portfolio_code: "P1",
    product_code: "000300.OF",
    market: "CN_OTC",
    entitlement_date: "2026-01-15",
    event_type: "cash_dividend" as const,
    platform_code: "HBZQ",
  };

  it("全部查询参数参与分键，任一参数变化即换 key", () => {
    const key = queryKeys.shareChangeEvents.entitlement(base);
    expect(key).toEqual([
      "share-change-events",
      "entitlement",
      "P1",
      "000300.OF",
      "CN_OTC",
      "2026-01-15",
      "cash_dividend",
      "HBZQ",
    ]);
    expect(key).not.toEqual(queryKeys.shareChangeEvents.entitlement({ ...base, entitlement_date: "2026-01-16" }));
    expect(key).not.toEqual(queryKeys.shareChangeEvents.entitlement({ ...base, product_code: "000001.OF" }));
    expect(key).not.toEqual(queryKeys.shareChangeEvents.entitlement({ ...base, platform_code: "MYCF" }));
    expect(key).not.toEqual(queryKeys.shareChangeEvents.entitlement({ ...base, event_type: "reinvest_dividend" }));
  });

  it("省略参数时各参数槽位统一落 null", () => {
    expect(queryKeys.shareChangeEvents.entitlement()).toEqual([
      "share-change-events",
      "entitlement",
      null,
      null,
      null,
      null,
      null,
      null,
    ]);
  });

  it("entitlementRoot 是 entitlement 键真前缀，可整段清理查询状态", () => {
    const key = queryKeys.shareChangeEvents.entitlement(base);
    const root = queryKeys.shareChangeEvents.entitlementRoot;
    expect(root).toEqual(["share-change-events", "entitlement"]);
    expect(key.slice(0, root.length)).toEqual(root);
  });
});

describe("queryKeys.snapshots", () => {
  it("list 保留日期区间与 limit 键形", () => {
    expect(
      queryKeys.snapshots.list("P1", { startDate: "2026-11-01", endDate: "2026-11-26", limit: 2 }),
    ).toEqual(["snapshots", "list", "P1", "2026-11-01", "2026-11-26", 2]);
  });

  it("组合详情失效前缀覆盖快照汇总", () => {
    const prefix = queryKeys.portfolios.detail("P1");
    const summary = queryKeys.portfolios.snapshotSummary("P1");
    expect(summary).toEqual(["portfolios", "P1", "snapshots", "summary"]);
    expect(summary.slice(0, prefix.length)).toEqual(prefix);
  });
});

// #484：全域工厂。key 是 queryClient 路由缓存与失效的唯一坐标系——域段改名会让
// invalidateQueries 的值相等匹配静默失配（#344 的同类事故），root 不是真前缀则
// 「失效整域」刷不掉子键。两处都用字面量断言钉死，让改动必须先过测试。
describe("queryKeys 全域工厂", () => {
  it("各域 root 与域段字面量一致（root 缺席域单独钉其唯一键）", () => {
    expect(queryKeys.investors.root).toEqual(["investors"]);
    expect(queryKeys.portfolios.root).toEqual(["portfolios"]);
    expect(queryKeys.positions.root).toEqual(["positions"]);
    expect(queryKeys.trades.root).toEqual(["trades"]);
    expect(queryKeys.subscriptions.root).toEqual(["subscriptions"]);
    expect(queryKeys.products.root).toEqual(["products"]);
    expect(queryKeys.platforms.root).toEqual(["platforms"]);
    expect(queryKeys.snapshots.root).toEqual(["snapshots"]);
    expect(queryKeys.shareChangeEvents.root).toEqual(["share-change-events"]);
    expect(queryKeys.cashTransfers.root).toEqual(["cash-transfers"]);
    expect(queryKeys.cashFlows.root).toEqual(["cash-flows"]);
    expect(queryKeys.tasks.root).toEqual(["tasks"]);
    expect(queryKeys.logs.root).toEqual(["logs"]);
    expect(queryKeys.tradingCalendar.root).toEqual(["trading-calendar"]);
    // dataSources 域无 root，仅单键查询
    expect(queryKeys.dataSources.config()).toEqual(["data-source-config"]);
    expect(queryKeys.dividendConfigs.root).toEqual(["dividend-configs"]);
    expect(queryKeys.ledger.root).toEqual(["ledger"]);
  });

  it("root 是域内所有键的真前缀（失效整域命中全部子键）", () => {
    const cases: { root: readonly unknown[]; keys: readonly (readonly unknown[])[] }[] = [
      {
        root: queryKeys.investors.root,
        keys: [
          queryKeys.investors.list(),
          queryKeys.investors.list({ page: 1 }),
          queryKeys.investors.detail("I1"),
        ],
      },
      {
        root: queryKeys.portfolios.root,
        keys: [
          queryKeys.portfolios.list(),
          queryKeys.portfolios.detail("P1"),
          queryKeys.portfolios.snapshotSummary("P1"),
          queryKeys.portfolios.investorsByPortfolio("P1"),
        ],
      },
      {
        root: queryKeys.positions.root,
        keys: [
          queryKeys.positions.byPortfolio("P1"),
          queryKeys.positions.list("P1"),
          queryKeys.positions.list("P1", { page: 1 }),
        ],
      },
      {
        root: queryKeys.dividendConfigs.root,
        keys: [
          queryKeys.dividendConfigs.list({ portfolio_code: "P1", product_code: "000300.OF", platform_code: "HBZQ" }),
          queryKeys.dividendConfigs.resolve({ portfolio_code: "P1", product_code: "000300.OF", platform_code: "HBZQ" }, "2026-11-16"),
        ],
      },
      {
        root: queryKeys.trades.root,
        keys: [
          queryKeys.trades.list(),
          queryKeys.trades.detail(1),
          queryKeys.trades.preview(1),
          queryKeys.trades.previewWith(1),
          queryKeys.trades.previewWith(1, { cash_confirm_date: "2026-09-18" }),
        ],
      },
      {
        root: queryKeys.subscriptions.root,
        keys: [
          queryKeys.subscriptions.list(),
          queryKeys.subscriptions.detail(1),
          queryKeys.subscriptions.preview(1),
        ],
      },
      {
        root: queryKeys.products.root,
        keys: [
          queryKeys.products.list(),
          queryKeys.products.detail("000001", "CN_OTC"),
          queryKeys.products.prices("000001", "CN_OTC"),
          queryKeys.products.prices(),
        ],
      },
      {
        root: queryKeys.platforms.root,
        keys: [queryKeys.platforms.list(), queryKeys.platforms.detail("X1")],
      },
      { root: queryKeys.snapshots.root, keys: [queryKeys.snapshots.status("P1"), queryKeys.snapshots.list("P1")] },
      {
        root: queryKeys.shareChangeEvents.root,
        keys: [
          queryKeys.shareChangeEvents.byPortfolio("P1"),
          queryKeys.shareChangeEvents.list("P1", { page: 1 }),
          queryKeys.shareChangeEvents.preview(1),
          queryKeys.shareChangeEvents.entitlement({
            portfolio_code: "P1",
            product_code: "000300.OF",
            market: "CN_OTC",
            entitlement_date: "2026-01-15",
            event_type: "share_split",
          }),
        ],
      },
      {
        root: queryKeys.cashTransfers.root,
        keys: [queryKeys.cashTransfers.list("P1"), queryKeys.cashTransfers.list("P1", { page: 1 })],
      },
      {
        root: queryKeys.cashFlows.root,
        keys: [
          queryKeys.cashFlows.list("P1", { page: 1 }),
          queryKeys.cashFlows.breakdown("P1", { flow_type: "rebal_buy" }),
        ],
      },
      {
        root: queryKeys.tasks.root,
        keys: [
          queryKeys.tasks.executions(),
          queryKeys.tasks.executions({ page: 1 }),
          queryKeys.tasks.execution(7),
          queryKeys.tasks.latestExecution("nav_sync"),
        ],
      },
      {
        root: queryKeys.logs.root,
        keys: [
          queryKeys.logs.login({ page: 1 }),
          queryKeys.logs.audit({ page: 1 }),
          queryKeys.logs.error({ page: 1 }),
        ],
      },
      { root: queryKeys.tradingCalendar.root, keys: [queryKeys.tradingCalendar.byYear(2026)] },
      {
        root: queryKeys.ledger.root,
        keys: [
          queryKeys.ledger.byPortfolio("P1"),
          queryKeys.ledger.entries("P1"),
          queryKeys.ledger.entries("P1", { platform_code: "PF" }),
          queryKeys.ledger.flows("P1"),
          queryKeys.ledger.totals("P1"),
          queryKeys.ledger.totals("P1", "2026-01-06"),
        ],
      },
    ];

    for (const { root, keys } of cases) {
      for (const key of keys) {
        expect(key.slice(0, root.length)).toEqual(root);
        // 真前缀：子键必须比 root 长，否则「失效整域」与子键互相误伤
        expect(key.length).toBeGreaterThan(root.length);
      }
    }
  });
});

describe("queryKeys.cashFlows.breakdown（#948）", () => {
  it("构成查询按组合与筛选参数分键，并保留整域失效前缀", () => {
    const params = {
      from_date: "2026-11-01",
      to_date: "2026-11-25",
      status: "in_transit",
      flow_type: "rebal_buy",
    };
    const key = queryKeys.cashFlows.breakdown("P1", params);
    expect(key).toEqual(["cash-flows", "breakdown", "P1", params]);
    expect(key.slice(0, queryKeys.cashFlows.root.length)).toEqual(
      queryKeys.cashFlows.root,
    );
    expect(key).not.toEqual(queryKeys.cashFlows.breakdown("P2", params));
    expect(key).not.toEqual(
      queryKeys.cashFlows.breakdown("P1", { ...params, status: "settled" }),
    );
    expect(key).not.toEqual(queryKeys.cashFlows.list("P1", params));
  });
});

// 台账型组合（#905 PR3）：entries/flows/totals 按组合分键，byPortfolio 是整段失效前缀。
describe("queryKeys.ledger（#905 PR3）", () => {
  it("byPortfolio 是 entries/flows/totals 键的真前缀（写后整段失效）", () => {
    const root = queryKeys.ledger.byPortfolio("P1");
    expect(root).toEqual(["ledger", "P1"]);
    for (const key of [
      queryKeys.ledger.entries("P1"),
      queryKeys.ledger.flows("P1"),
      queryKeys.ledger.totals("P1"),
    ]) {
      expect(key.slice(0, root.length)).toEqual(root);
      expect(key.length).toBeGreaterThan(root.length);
    }
  });

  it("entries/flows 按平台筛选分键，省略 params 落尾 undefined", () => {
    expect(queryKeys.ledger.entries("P1")).toEqual(["ledger", "P1", "entries", undefined]);
    expect(queryKeys.ledger.entries("P1", { platform_code: "PF" })).toEqual(["ledger", "P1", "entries", { platform_code: "PF" }]);
    expect(queryKeys.ledger.flows("P1", { platform_code: "PF" })).toEqual(["ledger", "P1", "flows", { platform_code: "PF" }]);
  });

  it("totals 截止日参与键，省略落 null（与显式日期不同键）", () => {
    expect(queryKeys.ledger.totals("P1")).toEqual(["ledger", "P1", "totals", null]);
    expect(queryKeys.ledger.totals("P1", "2026-01-06")).toEqual(["ledger", "P1", "totals", "2026-01-06"]);
    expect(queryKeys.ledger.totals("P1")).not.toEqual(queryKeys.ledger.totals("P1", "2026-01-06"));
  });
});

// #493 §3.4.3：预览键必须把**有效业务选项**纳入——到账日/到账平台/确认日/价格任一变化
// 都要换 key 触发重新预览，否则「预览值即确认值」的约定会被过期预览破坏。
describe("queryKeys.trades.previewWith（#493 有效选项分键）", () => {
  it("同一交易、不同有效现金选项 → 不同 key", () => {
    const base = queryKeys.trades.previewWith(7, { confirm_date: "2026-09-18" });
    const otherDate = queryKeys.trades.previewWith(7, {
      confirm_date: "2026-09-18",
      cash_confirm_date: "2026-09-21",
    });
    const otherPlatform = queryKeys.trades.previewWith(7, {
      confirm_date: "2026-09-18",
      cash_platform_code: "TTJJ",
    });
    expect(otherDate).not.toEqual(base);
    expect(otherPlatform).not.toEqual(base);
    expect(otherDate).not.toEqual(otherPlatform);
  });

  it("缺省值（undefined）与显式值分属不同 key，缺省统一落 null 槽位", () => {
    expect(queryKeys.trades.previewWith(7)).toEqual([
      "trades",
      7,
      "preview",
      null,
      null,
      null,
      null,
    ]);
    expect(queryKeys.trades.previewWith(7)).toEqual(queryKeys.trades.previewWith(7, {}));
  });

  it("previewWith 键前缀覆盖 preview(id) 家族（无选项时前 3 段一致）", () => {
    expect(queryKeys.trades.previewWith(7).slice(0, 3)).toEqual(queryKeys.trades.preview(7));
  });
});

// #493 评审加固：归一化的判据是「与**后端本次会用的缺省**同值」——弹窗只对 pending 卖出
// 开放、该状态恒无配对现金腿，故基准不能取 trade.cash_* 派生值（恒 undefined、归一永不
// 触发）。此处锁定归一函数的边界，并把它与「同一有效选项 → 唯一缓存键」绑死。
describe("normalizePreviewOption（#493 有效选项归一）", () => {
  it("与后端缺省同值 → 归一为「不传」（undefined）", () => {
    expect(normalizePreviewOption("2026-09-18", "2026-09-18")).toBeUndefined();
    expect(normalizePreviewOption("HBZQ", "HBZQ")).toBeUndefined();
  });

  it("与缺省不同 → 原样传参；用户没选恒为不传", () => {
    expect(normalizePreviewOption("2026-09-21", "2026-09-18")).toBe("2026-09-21");
    expect(normalizePreviewOption("TTJJ", "HBZQ")).toBe("TTJJ");
    // 「同交易平台」特殊项回传 undefined = 用户没选，与缺省无关
    expect(normalizePreviewOption(undefined, "HBZQ")).toBeUndefined();
  });

  it("缺省未知（preview 尚未回来）→ 不归一，用户的选择原样保留", () => {
    expect(normalizePreviewOption("2026-09-21", undefined)).toBe("2026-09-21");
  });

  it("归一后的选择与「不传」落同一个 previewWith 键（同一有效选项只有一个缓存键）", () => {
    const defaultDate = "2026-09-18";
    expect(
      queryKeys.trades.previewWith(7, {
        cash_confirm_date: normalizePreviewOption(defaultDate, defaultDate),
        cash_platform_code: normalizePreviewOption("HBZQ", "HBZQ"),
      }),
    ).toEqual(queryKeys.trades.previewWith(7));
  });
});
