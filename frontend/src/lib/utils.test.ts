import { describe, it, expect } from "vitest";
import {
  cn,
  formatNumber,
  formatCurrency,
  formatShares,
  formatSharesUnit,
  formatNav,
  formatAmount4,
  formatCompactCurrency,
  formatPercent,
  formatReturnRate,
  formatSignedCurrency,
  largestRemainderPercents,
  getReturnColorClass,
  getReturnBgClass,
  getReturnSoftTextClass,
  getStatusBadgeVariant,
  getSignedReturn,
  getTradeStatusLabel,
  getNumberCellClass,
  toDateOnly,
  parseDateOnly,
  formatDate,
  formatDateTime,
  formatMarketName,
  formatProductName,
  formatProductDisplayCode,
  formatProductCodeLabel,
  deriveTransferGroupStatus,
  isTransferNotReady,
  TRANSFER_GROUP_STATUS_META,
} from "@/lib/utils";

describe("formatNumber", () => {
  it("千分位 + 默认 2 位小数", () => {
    expect(formatNumber(1234.5)).toBe("1,234.50");
    expect(formatNumber(1234.567)).toBe("1,234.57");
  });

  it("真 0 不被占位符掩盖", () => {
    expect(formatNumber(0)).toBe("0.00");
  });

  it("无效值走 fallback", () => {
    expect(formatNumber(undefined)).toBe("--");
    expect(formatNumber(null)).toBe("--");
    expect(formatNumber("")).toBe("--");
    expect(formatNumber(NaN)).toBe("--");
    expect(formatNumber(undefined, 2, "N/A")).toBe("N/A");
  });

  it("字符串数字与自定义小数位", () => {
    expect(formatNumber("1234.5")).toBe("1,234.50");
    expect(formatNumber(1234.5, 0)).toBe("1,235");
  });
});

describe("formatCurrency / formatShares / formatNav / formatAmount4", () => {
  it("金额带 ¥ 前缀，真 0 显示 ¥0.00，负号在 ¥ 前、正数不补 +", () => {
    expect(formatCurrency(0)).toBe("¥0.00");
    expect(formatCurrency("0")).toBe("¥0.00");
    expect(formatCurrency(-0)).toBe("¥0.00");
    expect(formatCurrency(1234.5)).toBe("¥1,234.50");
    expect(formatCurrency("1234.5")).toBe("¥1,234.50");
    expect(formatCurrency(-1234.5)).toBe("-¥1,234.50");
    expect(formatCurrency("-1234.5")).toBe("-¥1,234.50");
    expect(formatCurrency(-12.345, 0)).toBe("-¥12");
  });

  it("金额无效值走 fallback（不受负号逻辑影响）", () => {
    expect(formatCurrency(null)).toBe("--");
    expect(formatCurrency(undefined)).toBe("--");
    expect(formatCurrency("")).toBe("--");
    expect(formatCurrency("abc")).toBe("--");
    expect(formatCurrency(null, 2, "N/A")).toBe("N/A");
  });

  it("份额固定 2 位不带符号", () => {
    expect(formatShares(8933.891)).toBe("8,933.89");
    expect(formatShares(undefined)).toBe("--");
  });

  it("净值固定 4 位不带 ¥", () => {
    expect(formatNav(1.23456)).toBe("1.2346");
    expect(formatNav(1)).toBe("1.0000");
  });

  it("对账金额 4 位带 ¥、负号在 ¥ 前", () => {
    expect(formatAmount4(1234.5)).toBe("¥1,234.5000");
    expect(formatAmount4(-1234.5)).toBe("-¥1,234.5000");
  });
});

describe("formatSharesUnit", () => {
  it("符号在数字内、单位在外（visual-spec §12）", () => {
    expect(formatSharesUnit(8933.891)).toBe("8,933.89 份");
    expect(formatSharesUnit(-1000)).toBe("-1,000.00 份");
    expect(formatSharesUnit(0)).toBe("0.00 份");
  });

  it("无效值走 fallback，不受单位影响", () => {
    expect(formatSharesUnit(undefined)).toBe("--");
    expect(formatSharesUnit(null)).toBe("--");
    expect(formatSharesUnit("")).toBe("--");
    expect(formatSharesUnit(NaN)).toBe("--");
    expect(formatSharesUnit(null, "N/A")).toBe("N/A");
  });
});

describe("formatCompactCurrency", () => {
  it("万/亿分档含边界与长紧凑串", () => {
    expect(formatCompactCurrency(0)).toBe("¥0.00");
    expect(formatCompactCurrency(9999)).toBe("¥9,999.00");
    expect(formatCompactCurrency(9999.99)).toBe("¥9,999.99");
    expect(formatCompactCurrency(10000)).toBe("¥1.00 万");
    expect(formatCompactCurrency(123456)).toBe("¥12.35 万");
    expect(formatCompactCurrency(12345678.9)).toBe("¥1234.57 万");
    expect(formatCompactCurrency(99999999.99)).toBe("¥10000.00 万");
    expect(formatCompactCurrency(100000000)).toBe("¥1.00 亿");
    expect(formatCompactCurrency(123456789)).toBe("¥1.23 亿");
    expect(formatCompactCurrency(-12345)).toBe("-¥1.23 万");
    expect(formatCompactCurrency(-123456789)).toBe("-¥1.23 亿");
    expect(formatCompactCurrency(-123.45)).toBe("-¥123.45");
  });

  it("无效值走 fallback", () => {
    expect(formatCompactCurrency(undefined)).toBe("--");
  });

  it("字符串输入走 parseFloat", () => {
    expect(formatCompactCurrency("120000000")).toBe("¥1.20 亿");
  });
});

describe("formatPercent / formatReturnRate", () => {
  it("小数输入转百分比并带符号", () => {
    expect(formatPercent(0.0523)).toBe("+5.23%");
    expect(formatPercent(-0.0123)).toBe("-1.23%");
    expect(formatPercent(0)).toBe("0.00%");
    expect(formatPercent(0.0523, 2, false)).toBe("5.23%");
    expect(formatPercent(null)).toBe("--");
  });

  it("百分比数值直传", () => {
    expect(formatReturnRate(5.23)).toBe("+5.23%");
    expect(formatReturnRate(-1.23)).toBe("-1.23%");
    expect(formatReturnRate(null)).toBe("--");
    expect(formatReturnRate("abc")).toBe("--");
  });

  it("字符串输入走 parseFloat（接口原样透传的字符串数值）", () => {
    expect(formatPercent("0.0523")).toBe("+5.23%");
    expect(formatReturnRate("-1.23")).toBe("-1.23%");
  });
});

describe("formatSignedCurrency / getTradeStatusLabel", () => {
  it("符号在 ¥ 前，负数取绝对值", () => {
    expect(formatSignedCurrency(1234.5)).toBe("+¥1,234.50");
    expect(formatSignedCurrency(-1234.5)).toBe("-¥1,234.50");
    expect(formatSignedCurrency(0)).toBe("¥0.00");
    expect(formatSignedCurrency(null)).toBe("--");
    expect(formatSignedCurrency("abc")).toBe("--");
  });

  it("交易状态文案单点映射，未知状态原样回显", () => {
    expect(getTradeStatusLabel("confirmed")).toBe("已确认");
    expect(getTradeStatusLabel("pending")).toBe("待确认");
    expect(getTradeStatusLabel("cancelled")).toBe("已取消");
    expect(getTradeStatusLabel("unknown_future")).toBe("unknown_future");
    expect(getTradeStatusLabel(undefined)).toBe("--");
  });
});

describe("largestRemainderPercents", () => {
  it("加总恒为 100.0", () => {
    const cases = [
      [0.5, 0.3, 0.2],
      [1 / 3, 1 / 3, 1 / 3],
      [0.1, 0.2, 0.3, 0.4],
      [1],
    ];
    for (const weights of cases) {
      const result = largestRemainderPercents(weights);
      expect(result.reduce((s, p) => s + p, 0)).toBeCloseTo(100, 6);
    }
  });

  it("均分余数按原顺序稳定分配", () => {
    expect(largestRemainderPercents([1 / 3, 1 / 3, 1 / 3])).toEqual([33.4, 33.3, 33.3]);
  });

  it("空数组与零权重", () => {
    expect(largestRemainderPercents([])).toEqual([]);
    expect(largestRemainderPercents([0, 0])).toEqual([0, 0]);
  });

  it("Σ≠1 时按 Σ 归一化", () => {
    expect(largestRemainderPercents([2, 3, 5])).toEqual([20, 30, 50]);
  });
});

describe("日期格式化", () => {
  it("date-only 字符串按本地零点解析，不回退一天", () => {
    expect(formatDate("2026-08-29")).toBe("2026-08-29");
    expect(formatDate(parseDateOnly("2026-01-01")!)).toBe("2026-01-01");
  });

  it("toDateOnly / parseDateOnly 互逆", () => {
    const d = parseDateOnly("2026-02-03")!;
    expect(toDateOnly(d)).toBe("2026-02-03");
  });

  it("非法输入", () => {
    expect(formatDate("not-a-date")).toBe("--");
    expect(parseDateOnly("")).toBeUndefined();
    expect(parseDateOnly("2026-13-99")).toBeUndefined();
    expect(toDateOnly(undefined)).toBe("");
    expect(toDateOnly(new Date("invalid"))).toBe("");
  });

  it("formatDateTime 输出 YYYY-MM-DD HH:mm", () => {
    const d = new Date(2026, 9, 17, 14, 5, 0);
    expect(formatDateTime(d)).toBe("2026-10-17 14:05");
    expect(formatDateTime("2026-10-17T08:30:00")).toBe("2026-10-17 08:30");
    expect(formatDateTime("2026-10-17")).toBe("2026-10-17 00:00");
    expect(formatDateTime("not-a-date")).toBe("--");
  });
});

describe("涨跌色与状态徽标", () => {
  it("红涨绿跌，0 与无效值中性", () => {
    expect(getReturnColorClass(1)).toBe("text-gain");
    expect(getReturnColorClass(-1)).toBe("text-loss");
    expect(getReturnColorClass(0)).toBe("text-muted-foreground");
    expect(getReturnColorClass(null)).toBe("text-muted-foreground");
    expect(getReturnBgClass(1)).toBe("bg-gain-soft");
    expect(getReturnBgClass(-1)).toBe("bg-loss-soft");
    expect(getReturnBgClass(0)).toBe("bg-muted");
    expect(getReturnBgClass(null)).toBe("bg-muted");
    // soft 底文字走 foreground 轨（#904 P0b L2 blocker：主色配 soft 底低于 AA）
    expect(getReturnSoftTextClass(1)).toBe("text-gain-foreground");
    expect(getReturnSoftTextClass(-1)).toBe("text-loss-foreground");
    expect(getReturnSoftTextClass(0)).toBe("text-muted-foreground");
    expect(getReturnSoftTextClass(null)).toBe("text-muted-foreground");
    expect(getReturnSoftTextClass("2.5")).toBe("text-gain-foreground");
    expect(getReturnSoftTextClass("abc")).toBe("text-muted-foreground");
    expect(getReturnBgClass("abc")).toBe("bg-muted");
  });

  it("字符串输入走 parseFloat", () => {
    expect(getReturnColorClass("1")).toBe("text-gain");
    expect(getReturnBgClass("-1")).toBe("bg-loss-soft");
  });

  it("状态到 variant 的映射（#944 D3·S6 降噪），未知状态回落 neutral", () => {
    // 正常完成/活跃/终态 → neutral（最高频「一切正常」不抢色）
    expect(getStatusBadgeVariant("confirmed")).toBe("neutral");
    expect(getStatusBadgeVariant("active")).toBe("neutral");
    expect(getStatusBadgeVariant("success")).toBe("neutral");
    expect(getStatusBadgeVariant("passed")).toBe("neutral");
    expect(getStatusBadgeVariant("enabled")).toBe("neutral");
    expect(getStatusBadgeVariant("cancelled")).toBe("neutral");
    expect(getStatusBadgeVariant("closed")).toBe("neutral");
    expect(getStatusBadgeVariant("draft")).toBe("neutral");
    expect(getStatusBadgeVariant("disabled")).toBe("neutral");
    // 正常等待 → success（软靛蓝低强调）
    expect(getStatusBadgeVariant("pending")).toBe("success");
    expect(getStatusBadgeVariant("running")).toBe("success");
    expect(getStatusBadgeVariant("in_transit")).toBe("success");
    expect(getStatusBadgeVariant("settled")).toBe("neutral");
    expect(getStatusBadgeVariant("revalue_pending")).toBe("warning");
    // 需关注 → warning（赭珀）
    expect(getStatusBadgeVariant("partial_success")).toBe("warning");
    expect(getStatusBadgeVariant("interrupted")).toBe("warning");
    // 失败/异常 → destructive（绛红）
    expect(getStatusBadgeVariant("failed")).toBe("destructive");
    expect(getStatusBadgeVariant("error")).toBe("destructive");
    // 未知/空回落 neutral
    expect(getStatusBadgeVariant("whatever")).toBe("neutral");
    expect(getStatusBadgeVariant(null)).toBe("neutral");
    expect(getStatusBadgeVariant(undefined)).toBe("neutral");
  });

  it("getSignedReturn 文本与颜色自洽", () => {
    expect(getSignedReturn(5.2)).toEqual({ text: "+5.20%", colorClass: "text-gain" });
    expect(getSignedReturn(undefined)).toEqual({ text: "--", colorClass: "text-muted-foreground" });
    // 字符串输入走 parseFloat；非正值不带 + 号
    expect(getSignedReturn("-1.5")).toEqual({ text: "-1.50%", colorClass: "text-loss" });
    expect(getSignedReturn(0)).toEqual({ text: "0.00%", colorClass: "text-muted-foreground" });
  });
});

describe("现金转移组状态派生（#787/#788）", () => {
  it("跨天在途：sell confirmed / buy pending → in_transit", () => {
    expect(
      deriveTransferGroupStatus({ sell_status: "confirmed", buy_status: "pending" })
    ).toBe("in_transit");
  });

  it("旧模型两腿 pending → in_transit", () => {
    expect(
      deriveTransferGroupStatus({ sell_status: "pending", buy_status: "pending" })
    ).toBe("in_transit");
  });

  it("当天完成：双 confirmed → completed", () => {
    expect(
      deriveTransferGroupStatus({ sell_status: "confirmed", buy_status: "confirmed" })
    ).toBe("completed");
  });

  it("双 cancelled → cancelled", () => {
    expect(
      deriveTransferGroupStatus({ sell_status: "cancelled", buy_status: "cancelled" })
    ).toBe("cancelled");
  });

  it("两腿状态混合 → abnormal（保守只读）", () => {
    expect(
      deriveTransferGroupStatus({ sell_status: "cancelled", buy_status: "confirmed" })
    ).toBe("abnormal");
    expect(
      deriveTransferGroupStatus({ sell_status: "confirmed", buy_status: "cancelled" })
    ).toBe("abnormal");
  });

  it("非 cancelled 且非 pending 也非双 confirmed 的异常组 → abnormal（fallback）", () => {
    expect(
      deriveTransferGroupStatus({ sell_status: "pending", buy_status: "confirmed" })
    ).toBe("abnormal");
  });

  it("状态徽标文案与 variant（#944 D3：在途=正常等待软靛蓝、已完成=中性）", () => {
    expect(TRANSFER_GROUP_STATUS_META.in_transit).toEqual({ label: "在途", variant: "success" });
    expect(TRANSFER_GROUP_STATUS_META.completed).toEqual({ label: "已完成", variant: "neutral" });
    expect(TRANSFER_GROUP_STATUS_META.cancelled).toEqual({ label: "已取消", variant: "neutral" });
    expect(TRANSFER_GROUP_STATUS_META.abnormal).toEqual({ label: "状态异常", variant: "destructive" });
  });

  it("isTransferNotReady：未到确认日禁用确认按钮", () => {
    const future = new Date(Date.now() + 3 * 86400000).toLocaleDateString("sv-SE");
    const past = new Date(Date.now() - 3 * 86400000).toLocaleDateString("sv-SE");
    expect(isTransferNotReady(future)).toBe(true);
    expect(isTransferNotReady(past)).toBe(false);
    expect(isTransferNotReady(null)).toBe(false);
    expect(isTransferNotReady(undefined)).toBe(false);
  });
});

describe("其他工具", () => {
  it("formatMarketName 映射与回退", () => {
    expect(formatMarketName("CN_EXCHANGE")).toBe("A股场内");
    expect(formatMarketName("UNKNOWN")).toBe("UNKNOWN");
    expect(formatMarketName(null)).toBe("--");
  });

  it("formatProductName 双信息与回退", () => {
    expect(formatProductName("某基金", "000001")).toBe("某基金（000001）");
    expect(formatProductName(null, "000001")).toBe("000001");
    expect(formatProductName("某基金", "")).toBe("--");
    expect(formatProductName(null, null)).toBe("--");
  });

  it("formatProductName 括号内优先显示码（#705）", () => {
    expect(formatProductName("某基金", "510300.SH", "510300")).toBe("某基金（510300）");
    // 名称缺失时同样用显示码回退
    expect(formatProductName(null, "1001767344", "968050")).toBe("968050");
    // 行级 display_code 缺位（单对象接口）不改变既有输出
    expect(formatProductName("某基金", "510300.SH", null)).toBe("某基金（510300.SH）");
    expect(formatProductName("某基金", "", "510300")).toBe("--");
  });

  it("formatProductDisplayCode 剥后缀与港互认透传（#705）", () => {
    expect(formatProductDisplayCode("510300.SH", "CN_EXCHANGE")).toBe("510300");
    expect(formatProductDisplayCode("000001.OF", "CN_OTC")).toBe("000001");
    expect(formatProductDisplayCode("CASH", "CASH")).toBe("CASH");
    expect(formatProductDisplayCode("IN_TRANSIT")).toBe("IN_TRANSIT");
    // 港互认前端无销售码来源，兜底不猜测
    expect(formatProductDisplayCode("1001767344", "HK_MUTUAL")).toBe("1001767344");
    expect(formatProductDisplayCode(null, "CN_OTC")).toBe("--");
  });

  it("formatProductCodeLabel 港互认双码并列、其余市场只出显示码（#705）", () => {
    expect(formatProductCodeLabel("968050", "1001767344", "HK_MUTUAL")).toBe(
      "968050（1001767344）"
    );
    // 映射不可得时后端 display_code 等于原始码 → 不并列
    expect(formatProductCodeLabel("1001767344", "1001767344", "HK_MUTUAL")).toBe("1001767344");
    // 前端无销售码来源，兜底也不猜测
    expect(formatProductCodeLabel(null, "1001767344", "HK_MUTUAL")).toBe("1001767344");
    expect(formatProductCodeLabel("510300", "510300.SH", "CN_EXCHANGE")).toBe("510300");
    // 行级 display_code 缺位（单对象接口）走兜底剥后缀
    expect(formatProductCodeLabel(null, "000001.OF", "CN_OTC")).toBe("000001");
    expect(formatProductCodeLabel(null, "CASH", "CASH")).toBe("CASH");
    expect(formatProductCodeLabel("510300", "", "CN_EXCHANGE")).toBe("--");
  });

  it("cn 过滤 falsy 参数，冲突类由 twMerge 取后者", () => {
    expect(cn("text-sm", undefined, null, "", false, "font-bold")).toBe("text-sm font-bold");
    expect(cn("p-2", "p-4")).toBe("p-4");
    // 组件里的真实组合（getNumberCellClass 与颜色类不冲突，须全部保留）
    expect(cn("text-muted-foreground", getNumberCellClass())).toBe(
      "text-muted-foreground text-right font-mono tabular-nums"
    );
    // visual-spec §5 统计卡口径的承重组合：`text-left` 必须吃掉 helper 自带的
    // `text-right`（同属 text-align 组、后者胜出），数字形态三类一个都不能丢。
    // 没有这条，参数顺序调整或 helper 改回 number-cell 会让主数值静默变回右置。
    expect(cn(getNumberCellClass(), "text-left whitespace-nowrap font-semibold", "text-2xl")).toBe(
      "font-mono tabular-nums text-left whitespace-nowrap font-semibold text-2xl"
    );
  });

  it("getNumberCellClass 固定类串", () => {
    expect(getNumberCellClass()).toBe("text-right font-mono tabular-nums");
  });
});
