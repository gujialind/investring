import { describe, it, expect } from "vitest";
import { navRangeLabel, returnWindowLabel } from "@/lib/returnPeriods";

describe("returnWindowLabel", () => {
  it("七个窗口各有标签，字面统一为紧凑形式", () => {
    expect(returnWindowLabel("m1")).toBe("近1月");
    expect(returnWindowLabel("m3")).toBe("近3月");
    expect(returnWindowLabel("m6")).toBe("近6月");
    expect(returnWindowLabel("y1")).toBe("近1年");
    expect(returnWindowLabel("y3")).toBe("近3年");
    expect(returnWindowLabel("ytd")).toBe("今年以来");
    expect(returnWindowLabel("all")).toBe("成立以来");
  });
});

describe("navRangeLabel", () => {
  it("曲线区间码与同名窗口同标签", () => {
    expect(navRangeLabel("1m")).toBe("近1月");
    expect(navRangeLabel("3m")).toBe("近3月");
    expect(navRangeLabel("6m")).toBe("近6月");
    expect(navRangeLabel("1y")).toBe("近1年");
  });
});
