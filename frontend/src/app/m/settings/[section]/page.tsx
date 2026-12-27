"use client";

import { Suspense, useEffect } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useRoleCheck } from "@/hooks/useAuth";
import LogsContent from "@/components/shared/LogsContent";
import PageHeader from "@/components/shared/PageHeader";
import {
  AppearanceCard,
  CalendarSyncCard,
  DataSourceCard,
  SystemInfoCard,
} from "@/components/shared/settingsSections";

/**
 * 移动设置钻取子页（#878）：/m/settings/[section]。非一级 Tab，MobileLayout 不渲染底部
 * 导航，本页自带「返回设置」出口。section 与 MobileSettingsList 的行一一对应。
 * 设置整体 admin-only（#878 验收：viewer 深链拦截）：viewer 直达任意 section 都弹回
 * 设置首页，由首页 AdminGuard 呈无权限态；非法 section 同样弹回。
 */
const SECTIONS: Record<string, { title: string }> = {
  appearance: { title: "外观与主题" },
  datasource: { title: "数据源" },
  system: { title: "系统信息" },
  calendar: { title: "交易日历同步" },
  logs: { title: "日志管理" },
};

function MobileSettingsSection({ section }: { section: string }) {
  const router = useRouter();
  const { isAdmin } = useRoleCheck();
  const searchParams = useSearchParams();
  const meta = SECTIONS[section];
  const forbidden = !meta || !isAdmin;

  useEffect(() => {
    if (forbidden) router.replace("/m/settings");
  }, [forbidden, router]);

  if (forbidden) return null;

  // ?view=executions&task=<code>（#998 A6）：首页任务状态卡「查看日志」直达执行历史并按任务过滤
  const viewParam = searchParams.get("view");
  const taskParam = searchParams.get("task");

  return (
    <div className="space-y-4">
      <PageHeader
        variant="mobile"
        crumbs={[{ href: "/m/settings", label: "设置" }]}
        title={meta.title}
      />
      {section === "appearance" && <AppearanceCard />}
      {section === "datasource" && <DataSourceCard />}
      {section === "system" && <SystemInfoCard />}
      {section === "calendar" && <CalendarSyncCard />}
      {section === "logs" && (
        <LogsContent
          variant="mobile"
          initialTab={viewParam === "executions" ? "executions" : undefined}
          initialTaskCode={taskParam ?? undefined}
        />
      )}
    </div>
  );
}

export default function MobileSettingsSectionPage() {
  const params = useParams<{ section: string }>();
  // useSearchParams 需 Suspense 边界
  return (
    <Suspense fallback={null}>
      <MobileSettingsSection section={params.section} />
    </Suspense>
  );
}
