import { describe, it, expect } from "vitest";
import {
  ERROR_SUMMARY_MAX,
  EXECUTION_STATUS_LABELS,
  countAutoSnapshotScope,
  formatDurationMs,
  formatExecutionTime,
  summarizeExecutionError,
} from "@/lib/taskStatus";

describe("EXECUTION_STATUS_LABELS", () => {
  it("覆盖后端读侧白名单的六个执行状态", () => {
    expect(Object.keys(EXECUTION_STATUS_LABELS).sort()).toEqual([
      "failed",
      "interrupted",
      "partial_success",
      "pending",
      "running",
      "success",
    ]);
  });
});

describe("summarizeExecutionError（#998 A3）", () => {
  it("取首行、首个 ` | ` 段并 trim", () => {
    expect(summarizeExecutionError("  取价失败  |  产品行缺失  ")).toEqual({
      text: "取价失败",
      full: "取价失败",
    });
    expect(summarizeExecutionError("第一行\n第二行")).toEqual({
      text: "第一行",
      full: "第一行",
    });
    expect(summarizeExecutionError("第一行\r\n第二行")).toEqual({
      text: "第一行",
      full: "第一行",
    });
  });

  it("超长截断到 120 字符并保留完整原文供 title/展开态", () => {
    const full = "错".repeat(ERROR_SUMMARY_MAX + 30);
    const summary = summarizeExecutionError(full);
    expect(summary?.text).toBe(`${"错".repeat(ERROR_SUMMARY_MAX)}…`);
    expect(summary?.text.length).toBe(ERROR_SUMMARY_MAX + 1);
    expect(summary?.full).toBe(full);
  });

  it("恰好 120 字符不截断", () => {
    const full = "错".repeat(ERROR_SUMMARY_MAX);
    const summary = summarizeExecutionError(full);
    expect(summary?.text).toBe(full);
    expect(summary?.full).toBe(full);
  });

  it("空值与纯空白归一为 null（不渲染摘要）", () => {
    expect(summarizeExecutionError(undefined)).toBeNull();
    expect(summarizeExecutionError(null)).toBeNull();
    expect(summarizeExecutionError("")).toBeNull();
    expect(summarizeExecutionError("   \n  ")).toBeNull();
  });
});

describe("formatDurationMs / formatExecutionTime", () => {
  it("耗时按秒取 1 位小数，缺失走占位符", () => {
    expect(formatDurationMs(12345)).toBe("12.3s");
    expect(formatDurationMs(0)).toBe("0.0s");
    expect(formatDurationMs(undefined)).toBe("--");
    expect(formatDurationMs(null)).toBe("--");
  });

  it("执行时间缺失走占位符，非空按 formatDateTime 归一", () => {
    expect(formatExecutionTime(undefined)).toBe("--");
    expect(formatExecutionTime(null)).toBe("--");
    expect(formatExecutionTime("2026-12-27T07:00:00")).toBe("2026-12-27 07:00");
  });
});

describe("countAutoSnapshotScope（#998 A4）", () => {
  it("只统计 kind='nav'，台账型不计入", () => {
    expect(
      countAutoSnapshotScope([
        { kind: "nav", auto_snapshot_enabled: true },
        { kind: "nav", auto_snapshot_enabled: false },
        { kind: "ledger", auto_snapshot_enabled: true },
      ]),
    ).toEqual({ enabled: 1, disabled: 1 });
  });

  it("全部关闭时 enabled 为 0（卡片据此走中性提示）", () => {
    expect(
      countAutoSnapshotScope([
        { kind: "nav", auto_snapshot_enabled: false },
        { kind: "nav", auto_snapshot_enabled: false },
      ]),
    ).toEqual({ enabled: 0, disabled: 2 });
  });

  it("空列表不报错", () => {
    expect(countAutoSnapshotScope([])).toEqual({ enabled: 0, disabled: 0 });
  });
});
