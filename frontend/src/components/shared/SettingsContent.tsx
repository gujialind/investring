"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useRoleCheck } from "@/hooks/useAuth";
import LogsContent from "@/components/shared/LogsContent";
import PageHeader from "@/components/shared/PageHeader";
import {
  AppearanceCard,
  CalendarSyncCard,
  DataSourceCard,
  PasswordCard,
  SystemInfoCard,
} from "@/components/shared/settingsSections";

/**
 * 桌面设置页（#878）：纯系统设置，三 Tab——通用（外观/账户安全/数据源/系统信息合并）、
 * 交易日历同步、日志管理（admin）。原「修改密码」Tab 改为弹窗（PasswordCard 触发），
 * 平台/投资人管理移出设置（语境分布：平台在产品页、投资人在组合页）。
 * 移动端走分组列表 + 钻取子页（MobileSettingsList / app/m/settings/[section]），不用本组件。
 *
 * ?tab= 深链（#878 L2 Blocker 2）：移动设置子页在桌面 UA 经 proxy 映射到 /settings?tab=，
 * 这里据此选中对应分区（calendar/logs，其余落通用）。useSearchParams 需 Suspense 边界。
 * ?view=executions&task=<code>（#998 A6）：首页任务状态卡「查看日志」直达执行历史并按任务过滤。
 */
function SettingsTabs() {
  const { isAdmin } = useRoleCheck();
  const searchParams = useSearchParams();
  const tabParam = searchParams.get("tab");
  const defaultTab = tabParam === "calendar" || tabParam === "logs" ? tabParam : "general";
  const viewParam = searchParams.get("view");
  const taskParam = searchParams.get("task");

  return (
    <div className="space-y-6">
      <PageHeader variant="desktop" title="设置" meta="系统设置和配置" />

      <Tabs defaultValue={defaultTab} className="space-y-4">
        <TabsList>
          <TabsTrigger value="general">通用</TabsTrigger>
          <TabsTrigger value="calendar">交易日历同步</TabsTrigger>
          {/* 日志管理 admin-only（#715）：水合前 useRoleCheck 按非 admin，Tab 不渲染 */}
          {isAdmin && <TabsTrigger value="logs">日志管理</TabsTrigger>}
        </TabsList>

        <TabsContent value="general" className="space-y-4 lg:space-y-6">
          <AppearanceCard />
          <PasswordCard />
          <DataSourceCard />
          <SystemInfoCard />
        </TabsContent>

        <TabsContent value="calendar" className="space-y-4">
          <CalendarSyncCard />
        </TabsContent>

        {isAdmin && (
          <TabsContent value="logs" className="space-y-4">
            <LogsContent
              variant="desktop"
              initialTab={viewParam === "executions" ? "executions" : undefined}
              initialTaskCode={taskParam ?? undefined}
            />
          </TabsContent>
        )}
      </Tabs>
    </div>
  );
}

export default function SettingsContent() {
  return (
    <Suspense fallback={null}>
      <SettingsTabs />
    </Suspense>
  );
}