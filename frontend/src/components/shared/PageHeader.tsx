"use client";

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { cn } from "@/lib/utils";

export interface PageHeaderCrumb {
  href: string;
  label: string;
  /** 可及名；缺省「返回{label}」。首 crumb 承载返回图标，钻取页祖先链可跳级 */
  ariaLabel?: string;
}

interface PageHeaderProps {
  crumbs?: PageHeaderCrumb[];
  title: ReactNode;
  /** 仅非默认态挂载（停用/草稿/关闭），语义色走 Badge variant */
  badge?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  /** 长标题（平台名等）truncate；三类产品详情已改短标题+正文身份区（#935），组合名等短标题不压缩（#786） */
  truncateTitle?: boolean;
  variant?: "desktop" | "mobile";
  className?: string;
}

/**
 * 全站页头单点（#904 SPEC v1.0）：面包屑脊柱 / 标题+badge / meta / 操作槽。
 * 管理页 crumbs = navItems.entryHost 宿主（出口单源不变，布局不再渲染返回行）；
 * 操作权重三档由调用点组合：语境入口 ghost 链接档 → 次动作 outline → 主动作 filled。
 *
 * sticky 折叠（#904 P1c）：viewport 吸顶（top-0，负 margin bleed 到 main  padding 边缘），
 * 滚动 >32px 折叠——面包屑隐去、首 crumb 收成标题行内图标返回（aria 不变）、
 * meta 隐去、出 border-b；标题恒 20px/28px（§5 页面标题档，#935），不随滚动改字号；
 * 即时切换不做尺寸动画（§14 动效词汇）。三类产品详情只传短标题「产品详情」，
 * 产品身份/管理动作在正文 ProductIdentity 区（#935 S2），折叠页眉因此只剩返回+短标题。
 *
 * 折叠只改外观不改占位（#1114）：sticky 盒在流内，折叠直接缩减流高度会让下方内容上移，
 * 触发浏览器滚动锚定补偿并与折叠状态形成 31↔64 往返（overflow-anchor 只能让元素不参与
 * 锚点选择，挡不住自身尺寸变化引发的补偿）。故折叠时外层保留展开态实测高度、绘制层转绝对定位，
 * 等高的透明占位区靠 pointer-events 分层放行下方交互。
 */
export default function PageHeader({
  crumbs,
  title,
  badge,
  meta,
  actions,
  truncateTitle = false,
  variant = "desktop",
  className,
}: PageHeaderProps) {
  const [collapsed, setCollapsed] = useState(false);
  const flowRef = useRef<HTMLDivElement>(null);
  const paintedRef = useRef<HTMLDivElement>(null);
  // 展开态实测高度：折叠期间由占位层继承为 min-height，占位不随折叠变化（不硬编码像素）
  const [expandedHeight, setExpandedHeight] = useState<string>();

  // 只在展开态测高：折叠后绘制层脱离文档流，量到的是被 min-height 撑出的值。
  // layout effect 早于下面的 scroll 副作用，带滚动位置刷新进入页面时首帧即有可用高度。
  useLayoutEffect(() => {
    const el = paintedRef.current;
    if (!el) return;
    const record = () => {
      if (!collapsed) setExpandedHeight(`${el.offsetHeight}px`);
    };
    record();
    const ro = new ResizeObserver(record);
    ro.observe(el);
    return () => ro.disconnect();
  }, [collapsed]);

  useEffect(() => {
    // 阈值口径不变（>32 折叠）；稳定性靠上面的占位层，不靠滞回或禁用锚定
    const onScroll = () => setCollapsed(window.scrollY > 32);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  const first = crumbs?.[0];

  return (
    // 流内占位层：折叠只改外观不改高度，避免 sticky 盒骤减触发浏览器滚动锚定补偿（#1114）
    <div
      ref={flowRef}
      data-testid="page-header"
      style={collapsed ? { minHeight: expandedHeight } : undefined}
      className={cn(
        "sticky top-0 z-30 -mx-4 lg:-mx-8",
        collapsed && "pointer-events-none",
        className,
      )}
    >
      {/* 绘制层：背景/内边距/border-b 落在这里，折叠后脱离文档流只贴顶绘制 */}
      <div
        ref={paintedRef}
        className={cn(
          "bg-background px-4 pb-2 pt-2 lg:px-8",
          collapsed && "absolute inset-x-0 top-0 pointer-events-auto border-b",
        )}
      >
        <div className="space-y-1">
          {!collapsed && crumbs && crumbs.length > 0 && (
            <nav
              aria-label="面包屑"
              className="flex flex-wrap items-center gap-1.5 text-sm leading-5.5 text-muted-foreground"
            >
              {crumbs.map((crumb, i) => (
                <span key={crumb.href} className="flex min-w-0 max-w-full items-center gap-1.5">
                  {i > 0 && (
                    <span aria-hidden="true" className="text-border">
                      /
                    </span>
                  )}
                  <Link
                    href={crumb.href}
                    aria-label={crumb.ariaLabel ?? `返回${crumb.label}`}
                    className="flex min-w-0 items-center gap-1 [overflow-wrap:anywhere] hover:text-foreground"
                  >
                    {i === 0 && <ArrowLeft className="h-3.5 w-3.5" />}
                    {crumb.label}
                  </Link>
                </span>
              ))}
            </nav>
          )}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                {collapsed && first && (
                  <Link
                    href={first.href}
                    aria-label={first.ariaLabel ?? `返回${first.label}`}
                    className="-ml-2 flex shrink-0 items-center rounded-md p-1 text-muted-foreground hover:text-foreground"
                  >
                    <ArrowLeft className="h-4 w-4" />
                  </Link>
                )}
                <h1
                  className={cn(
                    "text-xl font-semibold leading-7",
                    truncateTitle && "truncate",
                  )}
                >
                  {title}
                </h1>
                {badge}
              </div>
              {!collapsed && meta && (
                <p
                  className={cn(
                    "text-muted-foreground",
                    variant === "mobile" ? "text-xs" : "text-sm",
                  )}
                >
                  {meta}
                </p>
              )}
            </div>
            {actions && (
              <div className="ml-auto flex flex-wrap items-center justify-end gap-2">
                {actions}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
