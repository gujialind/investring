"use client";

import { useCallback, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

/**
 * 流水卡解剖共享单点（#907，visual-spec §8「流水卡解剖」）。
 * 调仓/申赎/份额变动事件/快照四页移动分支共用同一副卡解剖，消除横滚与 CJK 竖排：
 * 头行（名称 + code·市场·平台次行 / 方向·类型 chip neutral / 状态 badge）→ 常显 kv 数值网格
 * （mono + format 函数 + number-cell 族）→ 可选核对明细展开 → 日期行（双值均可见、pending 带「预计」）→
 * 操作行（RowActionButton 图标档、仅主行）。结对子行 → 卡内子块（muted 底 + xs + 标签
 * nowrap、无操作入口）。容器形态承 #897 管理页移动卡片（rounded-lg border p-3、无阴影）。
 * 字段集合双端一致（§6）：卡呈现的字段与桌面列逐一对应，核对字段按需展开，不裁剪信息结构。
 * 子块文案/状态判据消费 lib/tradePairs.ts 单点，不在此重新推导。
 */

/** 卡容器：#897 同形（rounded-lg border p-3、无阴影），space-y-2分隔解剖各段。 */
export function FlowCard({
  testId,
  className,
  children,
}: {
  testId?: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <div data-testid={testId} className={cn("rounded-lg border p-3 space-y-2", className)}>
      {children}
    </div>
  );
}

/**
 * 头行：左 = 名称主行（text-sm font-medium，长名允许换行不撑破卡）+ code·市场·平台次行
 * （xs muted nowrap）；右 = 方向/类型 chip + 状态 badge（aside 槽，shrink-0 不被名称挤压）。
 */
export function FlowCardHeader({
  title,
  meta,
  aside,
}: {
  title: ReactNode;
  meta?: ReactNode;
  aside?: ReactNode;
}) {
  return (
    <div className="flex items-start justify-between gap-2">
      <div className="min-w-0">
        <div className="text-sm font-medium">{title}</div>
        {meta != null && (
          <div className="whitespace-nowrap text-xs text-muted-foreground">{meta}</div>
        )}
      </div>
      {aside != null && <div className="flex shrink-0 items-center gap-1.5">{aside}</div>}
    </div>
  );
}

/**
 * kv 数值网格：两列 label/value，值走 number-cell 族（右对齐 mono tabular-nums nowrap），
 * label xs muted、nowrap+shrink-0——长值（如 100,000.00 份）会把可压缩的 label 挤成 CJK 竖排，
 * 故 label 先占定宽再让值右对齐（#907 目检实测）。数值由调用点经 format 函数格式化后传入
 * （pending 空值 fallback `--`，#424）。testId 挂在值 span（非整格）——E2E 对值文本做精确断言，
 * 含 label 会污染 textContent。
 */
export type FlowCardKVItem = { label: string; value: ReactNode; testId?: string };

function FlowCardKVGridRows({ items }: { items: FlowCardKVItem[] }) {
  return (
    <div className="grid grid-cols-2 gap-x-3 gap-y-1">
      {items.map((item) => (
        <div key={item.label} className="flex items-baseline justify-between gap-2">
          <span className="shrink-0 whitespace-nowrap text-xs text-muted-foreground">
            {item.label}
          </span>
          <span className="number-cell text-sm" data-testid={item.testId}>
            {item.value}
          </span>
        </div>
      ))}
    </div>
  );
}

/** 核对明细展开件：触发器高 44px、文案随开合切换，具 aria-expanded / aria-controls；明细默认收起。 */
export function FlowCardDetails({
  testId,
  children,
}: {
  testId?: string;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const contentId = useId();

  return (
    <div>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="h-11 w-full justify-between px-2"
        aria-expanded={open}
        aria-controls={open ? contentId : undefined}
        data-testid={testId}
        onClick={() => setOpen((value) => !value)}
      >
        {open ? "收起核对明细" : "展开核对明细"}
        <ChevronDown
          aria-hidden="true"
          className={cn("h-4 w-4 transition-transform motion-reduce:transition-none", open && "rotate-180")}
        />
      </Button>
      {open && <div id={contentId}>{children}</div>}
    </div>
  );
}

export function FlowCardKVGrid({
  items,
  secondaryItems,
  detailsTestId,
}: {
  items: FlowCardKVItem[];
  secondaryItems?: FlowCardKVItem[];
  detailsTestId?: string;
}) {
  return (
    <>
      <FlowCardKVGridRows items={items} />
      {secondaryItems !== undefined && secondaryItems.length > 0 && (
        <FlowCardDetails testId={detailsTestId}>
          <FlowCardKVGridRows items={secondaryItems} />
        </FlowCardDetails>
      )}
    </>
  );
}

/** 操作行：RowActionButton 图标档，仅主行渲染（子块无操作入口）。右对齐成组。 */
export function FlowCardActions({ children }: { children: ReactNode }) {
  return <div className="flex items-center justify-end gap-1">{children}</div>;
}

/**
 * 结对子块：muted 底 + xs，无操作入口、不响应 hover（#733/#986）。
 * label 槽承现金腿/派生对手腿标签（文案来自 tradePairs）；children 为右侧金额/份额@净值·费/
 * 生效日槽位，颜色由调用点按 §8 语义控制（真现金金额 text-foreground 手工 ±、派生金额无 ±、
 * 份额@净值与生效日 muted）。
 *
 * #986：标签单行截断（truncate），仅当确实被截断时首行才成为展开按钮——点按/Enter/Space
 * 内联展开全称，Escape 收起；未截断保持原紧凑行、不渲染按钮。金额/日期槽自身 nowrap，
 * 空间不足时整体换行到下一行，永不把 `-` 与金额拆开。
 */
export function FlowCardSubBlock({
  testId,
  label,
  children,
}: {
  testId?: string;
  label: string;
  children?: ReactNode;
}) {
  const labelRef = useRef<HTMLSpanElement | null>(null);
  const [truncated, setTruncated] = useState(false);
  const [expanded, setExpanded] = useState(false);

  const measure = useCallback(() => {
    const el = labelRef.current;
    if (!el) return;
    const next = el.scrollWidth > el.clientWidth + 1;
    setTruncated((prev) => (prev === next ? prev : next));
  }, []);

  // 首帧在绘制前定值（避免 44px 行高闪动）；容器/字体/窗口变化后重测。
  useLayoutEffect(() => {
    measure();
    const el = labelRef.current;
    if (!el) return;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    window.addEventListener("resize", measure);
    let cancelled = false;
    document.fonts?.ready
      .then(() => {
        if (!cancelled) measure();
      })
      .catch(() => {});
    return () => {
      cancelled = true;
      observer.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [measure, truncated, label]);

  useLayoutEffect(() => {
    if (!truncated) setExpanded(false);
  }, [truncated]);

  const valueSlot =
    children != null && (
      <span className="flex flex-wrap items-center justify-end gap-x-2 gap-y-1 text-xs">
        {children}
      </span>
    );

  // 行容器可换行：标签+chevron 是同一个 flex 项且 basis 取内容宽（flex: 1 1 auto），
  // 标签以自然宽度参与换行判定——右侧槽放不下时整块下移到第二行，标签拿到整行宽；
  // 只有标签自身超过整行时才收缩、由内部 span 截断。若标签用 basis 0（flex-1），
  // 槽塞得下时标签会先被压到 min-w，短标签也会误截断、错误渲染展开按钮（#986 L2 B1）。
  // chevron 仅在确实截断时挂载：加宽只会让它消失、收窄只会让它出现，不产生阈值抖动。
  const rowClass =
    "flex w-full flex-wrap items-center justify-end gap-x-2 gap-y-1";
  const chevron = (
    <ChevronDown
      aria-hidden="true"
      className={cn(
        "h-3 w-3 shrink-0 transition-transform motion-reduce:transition-none",
        expanded && "rotate-180",
      )}
    />
  );
  const labelGroup = (
    <span className="flex min-w-[4.5rem] flex-auto items-center gap-1">
      <span ref={labelRef} className="min-w-0 flex-1 truncate text-xs text-muted-foreground">
        {label}
      </span>
      {truncated && chevron}
    </span>
  );

  return (
    <div data-testid={testId} className="rounded bg-muted/50 px-2 py-1">
      {truncated ? (
        <>
          <button
            type="button"
            className={cn(
              rowClass,
              "min-h-11 text-left outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
            )}
            aria-expanded={expanded}
            aria-label={`${label}，${expanded ? "收起" : "展开"}完整名称`}
            onClick={() => setExpanded((value) => !value)}
            onKeyDown={(event) => {
              if (event.key === "Escape" && expanded) {
                event.preventDefault();
                setExpanded(false);
              }
            }}
          >
            {labelGroup}
            {valueSlot}
          </button>
          {expanded && (
            <div
              aria-hidden="true"
              data-testid={testId ? `${testId}-full` : undefined}
              className="pb-1 text-xs leading-5 text-muted-foreground break-words"
            >
              {label}
            </div>
          )}
        </>
      ) : (
        <div className={rowClass}>
          {labelGroup}
          {valueSlot}
        </div>
      )}
    </div>
  );
}
