"use client"

import * as React from "react"
import {
  differenceInCalendarDays,
  endOfYear,
  format,
  isSameDay,
  startOfMonth,
  startOfYear,
  subDays,
  subMonths,
  subYears,
} from "date-fns"
import type { DateRange } from "react-day-picker"
import { CalendarIcon, Check, ChevronDown, ChevronLeft, ChevronRight, X } from "lucide-react"

import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Calendar } from "@/components/ui/calendar"
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover"

// 快捷选项（规范 §10：形态统一，清单由业务定义；区间语义在此定死）
// 文案与顺序（#161 实测反馈）：近7天、本月、近1月、今年、去年、近1年、近3年
const QUICK_OPTIONS: { key: string; label: string; range: (now: Date) => DateRange }[] = [
  { key: "last-7d", label: "近7天", range: (now) => ({ from: subDays(now, 6), to: now }) },
  { key: "this-month", label: "本月", range: (now) => ({ from: startOfMonth(now), to: now }) },
  { key: "last-1m", label: "近1月", range: (now) => ({ from: subMonths(now, 1), to: now }) },
  { key: "this-year", label: "今年", range: (now) => ({ from: startOfYear(now), to: now }) },
  { key: "last-year", label: "去年", range: (now) => ({ from: startOfYear(subYears(now, 1)), to: endOfYear(subYears(now, 1)) }) },
  { key: "last-1y", label: "近1年", range: (now) => ({ from: subYears(now, 1), to: now }) },
  { key: "last-3y", label: "近3年", range: (now) => ({ from: subYears(now, 3), to: now }) },
];

// 手选区间与某快捷项完全一致（isSameDay 双端比较）→ 返回其 key，否则 null。
// 开放上界（to === undefined）天然不匹配任何闭合预设，不会把现金流水默认态误标为「近1年」。
function matchQuickOption(value: DateRange | undefined): string | null {
  if (!value?.from || !value.to) return null
  const now = new Date()
  for (const opt of QUICK_OPTIONS) {
    const r = opt.range(now)
    if (r.from && r.to && isSameDay(value.from, r.from) && isSameDay(value.to, r.to)) {
      return opt.key
    }
  }
  return null
}

/** 闭合区间完整文案 `YYYY-MM-DD ~ YYYY-MM-DD`；开放上界 `YYYY-MM-DD 起（截止不限）` */
function fullRangeText(value: DateRange): string {
  const from = format(value.from!, "yyyy-MM-dd")
  return value.to
    ? `${from} ~ ${format(value.to, "yyyy-MM-dd")}`
    : `${from} 起（截止不限）`
}

interface DateRangePickerProps {
  value?: DateRange
  onChange?: (range: DateRange | undefined) => void
  /** 日期维度标签（如「交易日期」「确认日期」「除息日」）；非空时固定显示于触发器前缀（#1179 Q1-A） */
  label?: string
  /** 空态占位文案；未显式传 label 时回退作为维度名 */
  placeholder?: string
  className?: string
  disabled?: boolean
  /** 调用方按端传：桌面 2 / 移动 1（规范 §10）；控制自定义日历月数与预设行触控高度 */
  numberOfMonths?: 1 | 2
}

/**
 * 日期区间筛选器（#1179：预设菜单优先 + 自定义同浮层切日历）。
 *
 * 双视图状态机：打开一律先 `presets`（紧凑预设菜单，不挂载日历），点「自定义」才在同一
 * PopoverContent 内切 `custom`（Calendar range）。预设点击即 `onChange` 提交并关浮层——
 * 桌面消费端接 setApplied（即时查询、分页回 1），移动消费端接 setDraft（仅写外层 Sheet
 * 草稿，「应用筛选」才请求）；组件本身不硬编码请求/页码/端类型。自定义保留显式「确定/取消」
 * 与「返回快捷选项」，未确认关闭不污染已应用值与移动原草稿。
 *
 * 保留 #1178（Calendar 次年导航）、#161（可用高度限高 + sticky footer）、#191（Dialog/Sheet
 * 内 Portal 注入，经 PopoverContent 消费 DialogPortalContainerContext）既有保护。
 */
export function DateRangePicker({
  value,
  onChange,
  label,
  placeholder = "选择日期区间",
  className,
  disabled = false,
  numberOfMonths = 2,
}: DateRangePickerProps) {
  const dimension = label ?? placeholder
  const [open, setOpen] = React.useState(false)
  const [view, setView] = React.useState<"presets" | "custom">("presets")
  // 自定义视图内部草稿：打开时以当前提交值为起点，未确认关闭即丢弃
  const [draft, setDraft] = React.useState<DateRange | undefined>(value)

  const backRef = React.useRef<HTMLButtonElement>(null)
  const presetsRef = React.useRef<HTMLDivElement>(null)
  const focusOnViewChange = React.useRef(false)

  // 选中态直接由已提交值派生（预设点击即提交，自定义草稿不改变高亮，确定后才联动）
  const matchedKey = matchQuickOption(value)
  const isCustomClosed = !!(value?.from && value?.to && !matchedKey)
  const hasValue = !!value?.from

  const handleOpenChange = (next: boolean) => {
    if (next) {
      // 每次打开一律回到预设视图，并以最新提交值为草稿起点（防旧草稿残留）
      setView("presets")
      setDraft(value)
    }
    setOpen(next)
  }

  const handleSelect = (range: DateRange | undefined) => {
    // v10 语义：空草稿首击即得 {D,D} 单日区间；完整单日区间再点同一日返回 undefined（清空草稿）
    setDraft(range)
  }

  const handleQuick = (opt: (typeof QUICK_OPTIONS)[number]) => {
    // 预设点击即提交并关浮层（#1179 Q4-A）；生效时机由消费端 applied/draft 接线决定
    onChange?.(opt.range(new Date()))
    setOpen(false)
  }

  const handleEnterCustom = () => {
    setDraft(value)
    focusOnViewChange.current = true
    setView("custom")
  }

  const handleBack = () => {
    // 返回快捷选项：复位草稿为已提交值，不提交
    setDraft(value)
    focusOnViewChange.current = true
    setView("presets")
  }

  // 视图切换会卸载聚焦中的按钮；非模态 Popover 不回收焦点，须显式移到新视图，否则落 body
  React.useEffect(() => {
    if (!focusOnViewChange.current) return
    focusOnViewChange.current = false
    if (view === "custom") {
      backRef.current?.focus()
    } else {
      const selected = presetsRef.current?.querySelector<HTMLButtonElement>('button[aria-current="true"]')
      ;(selected ?? presetsRef.current?.querySelector<HTMLButtonElement>("button"))?.focus()
    }
  }, [view])

  const handleConfirm = () => {
    if (!draft?.from) return
    onChange?.(draft)
    setOpen(false)
  }

  const handleCancel = () => {
    // 丢弃未确认草稿，不提交
    setOpen(false)
  }

  const handleClear = (e: React.MouseEvent) => {
    e.stopPropagation()
    onChange?.(undefined)
    setOpen(false)
  }

  // 触发器值段：命中预设显示预设名；自定义闭合显示完整区间；开放上界显示「~ 不限」
  const valueText = !hasValue
    ? ""
    : matchedKey
      ? QUICK_OPTIONS.find((o) => o.key === matchedKey)!.label
      : value!.to
        ? `${format(value!.from!, "yyyy-MM-dd")} ~ ${format(value!.to, "yyyy-MM-dd")}`
        : `${format(value!.from!, "yyyy-MM-dd")} ~ 不限`

  // 原生 title：空态仅维度名（确认日期等空态定位契约）；有值带维度 + 完整日期
  const title = hasValue ? `${dimension}：${fullRangeText(value!)}` : dimension

  // 自定义 footer 摘要：开放上界不报「共 1 天」（修正旧实现 to ?? from 的误算）。
  // 窄屏折行只在「日期区间」与「共 N 天」整块之间断，数字内部不拆行。
  const draftSummary = draft?.from
    ? draft.to
      ? (
          <>
            <span className="whitespace-nowrap">
              {`${format(draft.from, "yyyy-MM-dd")} ~ ${format(draft.to, "yyyy-MM-dd")}`}
            </span>{" "}
            <span className="whitespace-nowrap">
              {`· 共 ${differenceInCalendarDays(draft.to, draft.from) + 1} 天`}
            </span>
          </>
        )
      : `${format(draft.from, "yyyy-MM-dd")} 起（截止不限）`
    : "请点选起止日期"

  const presetRowClass = cn(
    "flex w-full items-center justify-between gap-2 rounded-md px-2 text-left text-sm transition-colors hover:bg-muted",
    numberOfMonths === 1 ? "min-h-10" : "min-h-8"
  )

  return (
    <Popover open={open} onOpenChange={handleOpenChange}>
      <div className="relative">
        <PopoverTrigger asChild>
          <Button
            type="button"
            variant="outline"
            disabled={disabled}
            title={title}
            className={cn(
              "w-full justify-start whitespace-nowrap pr-9 text-left font-normal transition-colors hover:border-primary/40",
              !hasValue && "text-muted-foreground",
              className
            )}
          >
            <CalendarIcon className="mr-2 h-4 w-4 shrink-0 text-muted-foreground" />
            <span className={cn("shrink-0", hasValue && "text-xs text-muted-foreground")}>
              {dimension}
            </span>
            {hasValue ? (
              <>
                <span aria-hidden className="mx-1.5 h-3.5 w-px shrink-0 bg-border" />
                <span className="truncate text-sm tabular-nums">{valueText}</span>
              </>
            ) : null}
          </Button>
        </PopoverTrigger>
        {hasValue && !disabled ? (
          <button
            type="button"
            aria-label="清除日期区间"
            onClick={handleClear}
            className="absolute right-2 top-1/2 flex h-5 w-5 -translate-y-1/2 items-center justify-center rounded-sm text-muted-foreground transition-colors hover:text-foreground"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        ) : (
          <ChevronDown
            aria-hidden
            className="pointer-events-none absolute right-2 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground"
          />
        )}
      </div>
      <PopoverContent
        align="start"
        collisionPadding={16}
        // #161 高度兜底：用 Radix Popper 可用高度变量按实际剩余空间限高，sticky footer 才落在视口内
        className="w-auto max-w-[calc(100vw-2rem)] max-h-[min(var(--radix-popper-available-height,calc(100dvh_-_2rem)),44rem)] overflow-y-auto p-0"
      >
        {view === "presets" ? (
          // 菜单宽至少与触发器等宽（移动 Sheet 全宽对齐，桌面 200px 下限），不撑破视口
          <div ref={presetsRef} className="min-w-[max(200px,var(--radix-popper-anchor-width))]">
            {hasValue ? (
              <div
                data-testid="date-range-summary"
                className="border-b px-3 py-2 text-xs text-muted-foreground tabular-nums"
              >
                {fullRangeText(value!)}
              </div>
            ) : null}
            <div className="flex flex-col p-1">
              {QUICK_OPTIONS.map((opt) => (
                <button
                  key={opt.key}
                  type="button"
                  onClick={() => handleQuick(opt)}
                  aria-current={matchedKey === opt.key ? "true" : undefined}
                  className={cn(
                    presetRowClass,
                    matchedKey === opt.key && "bg-success-soft font-medium text-success-foreground hover:bg-success-soft"
                  )}
                >
                  <span>{opt.label}</span>
                  {matchedKey === opt.key ? <Check className="h-4 w-4 shrink-0" /> : null}
                </button>
              ))}
            </div>
            {/* 「自定义」入口吸底常驻：预设列表限高内滚时无需滚动即可点入自定义 */}
            <div className="sticky bottom-0 border-t bg-popover p-1">
              <button
                type="button"
                onClick={handleEnterCustom}
                // 固定可访问名「自定义」：选中副行是补充说明，不并入按钮名（E2E 与读屏稳定定位）
                aria-label="自定义"
                aria-current={isCustomClosed ? "true" : undefined}
                className={cn(
                  presetRowClass,
                  "py-1.5",
                  isCustomClosed && "bg-success-soft font-medium text-success-foreground hover:bg-success-soft"
                )}
              >
                <span className="flex flex-col">
                  <span>自定义</span>
                  {isCustomClosed ? (
                    <span className="text-xs font-normal tabular-nums opacity-80">
                      {fullRangeText(value!)}
                    </span>
                  ) : null}
                </span>
                {isCustomClosed ? (
                  <Check className="h-4 w-4 shrink-0" />
                ) : (
                  <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground" />
                )}
              </button>
            </div>
          </div>
        ) : (
          <div className="flex flex-col">
            {/* 顶栏吸顶：内部滚动时「返回快捷选项」仍可达 */}
            <div className="sticky top-0 z-10 flex items-center justify-between gap-2 border-b bg-popover px-3 py-2">
              <button
                ref={backRef}
                type="button"
                onClick={handleBack}
                className="flex items-center gap-1 text-sm text-primary transition-colors hover:underline"
              >
                <ChevronLeft className="h-4 w-4" />
                返回快捷选项
              </button>
              <span className="text-xs text-muted-foreground">{dimension}</span>
            </div>
            <Calendar
              mode="range"
              selected={draft}
              onSelect={handleSelect}
              defaultMonth={draft?.to ?? draft?.from}
              numberOfMonths={numberOfMonths}
            />
            <div className="sticky bottom-0 z-10 flex items-center justify-between gap-2 border-t bg-popover px-3 py-2">
              <span className="text-xs text-muted-foreground">{draftSummary}</span>
              <div className="flex shrink-0 gap-2">
                <Button type="button" variant="outline" size="sm" onClick={handleCancel}>
                  取消
                </Button>
                <Button type="button" size="sm" onClick={handleConfirm} disabled={!draft?.from}>
                  确定
                </Button>
              </div>
            </div>
          </div>
        )}
      </PopoverContent>
    </Popover>
  )
}
