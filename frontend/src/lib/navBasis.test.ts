import { describe, it, expect } from "vitest";
import { navBasisLabels, productReturnBasisLabel, productReturnReasonLabel } from "@/lib/navBasis";

describe("navBasisLabels", () => {
  it("accumulated 明示比值不等于严格分红再投资总回报", () => {
    for (const market of ["CN_OTC", "HK_MUTUAL", "CN_EXCHANGE"]) {
      expect(navBasisLabels("accumulated", market)).toEqual({
        curveTitle: "累计净值走势",
        returnsTitle: "区间收益率",
        note: "按累计净值比值计算，非严格分红再投资总回报；区间收益非年化",
      });
    }
  });

  it("首屏在途（basis 未知）按原口径展示，不闪回退标题", () => {
    expect(navBasisLabels(undefined, "CN_OTC")).toEqual({
      curveTitle: "累计净值走势",
      returnsTitle: "区间收益率",
      note: null,
    });
  });

  it("unit 口径的净值源改成单位净值走势并注记不含分红", () => {
    const labels = navBasisLabels("unit", "HK_MUTUAL");
    expect(labels.curveTitle).toBe("单位净值走势");
    expect(labels.note).toContain("不含分红再投资");
    expect(labels.note).not.toContain("市价");
  });

  it("unit 口径的场内产品明示市价，不冒充净值", () => {
    const labels = navBasisLabels("unit", "CN_EXCHANGE");
    expect(labels.curveTitle).toBe("收盘价走势（市价）");
    expect(labels.returnsTitle).toBe("区间收益率（市价）");
    expect(labels.note).toContain("收盘价");
    expect(labels.note).toContain("不含分红再投资");
  });

  it("回退口径的注记对两个净值源市场都非空（标题改了却无解释等于换了个说法）", () => {
    expect(navBasisLabels("unit", "CN_OTC").note).toBeTruthy();
    expect(navBasisLabels("unit", "HK_MUTUAL").note).toBeTruthy();
  });
});

describe("产品列表收益说明", () => {
  it("分别披露累计、单位和市场价格，不把未知口径说成累计", () => {
    expect(productReturnBasisLabel("accumulated")).toBe("累计净值");
    expect(productReturnBasisLabel("unit")).toBe("单位净值（不含分红再投资）");
    expect(productReturnBasisLabel("price")).toBe("收盘价（市价，含折溢价，不含分红再投资）");
    expect(productReturnBasisLabel(null)).toBe("暂无可用收益口径");
    expect(productReturnBasisLabel(undefined)).toBe("暂无可用收益口径");
  });

  it("空收益原因不相互冒充，合法零收益的 null 原因没有警告", () => {
    expect(productReturnReasonLabel("missing")).toBe("暂无行情");
    expect(productReturnReasonLabel("history_insufficient")).toBe("历史不足");
    expect(productReturnReasonLabel("not_applicable")).toBe("不适用");
    expect(productReturnReasonLabel("invalid_base")).toBe("基准无效");
    expect(productReturnReasonLabel(null)).toBeNull();
  });
});
