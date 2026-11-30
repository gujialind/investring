"use client";

import { useQuery } from "@tanstack/react-query";
import { logApi } from "@/lib/api";
import { queryKeys } from "@/lib/queryKeys";

// 日志分页查询参数（进 queryKey，换页/换每页条数即换键重取，口径照 useProductList）；
// #976 起审计日志可按 resource_type/resource_id 过滤
export interface LogPageParams {
  page?: number;
  page_size?: number;
  resource_type?: string;
  resource_id?: string;
}

// 登录日志（GET /system/logs/login，admin-only，返回 {items,total,page,page_size}）
export function useLoginLogs(params?: LogPageParams) {
  return useQuery({
    queryKey: queryKeys.logs.login(params),
    queryFn: () => logApi.loginLogs(params),
    staleTime: 10 * 1000,
  });
}

// 审计日志（GET /system/logs/audit）
// enabled 供按需拉取（如 #976 详情弹窗在拿到记录 id 后才查变更历史）
export function useAuditLogs(params?: LogPageParams, enabled = true) {
  return useQuery({
    queryKey: queryKeys.logs.audit(params),
    queryFn: () => logApi.auditLogs(params),
    enabled,
    staleTime: 10 * 1000,
  });
}

// 系统错误日志（GET /system/logs/error）
export function useErrorLogs(params?: LogPageParams) {
  return useQuery({
    queryKey: queryKeys.logs.error(params),
    queryFn: () => logApi.errorLogs(params),
    staleTime: 10 * 1000,
  });
}
