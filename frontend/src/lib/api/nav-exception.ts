import { request } from "./client";
import { PaginatedResponse } from "@/types/common";
import {
  NavPriceException,
  NavPriceExceptionListParams,
} from "@/types/nav-exception";

// 产品级非披露日取价例外（#1198）。写侧（confirm / reject / discover）后端挂 admin 门槛，
// 读侧对所有登录用户开放；前端仍按 admin gate 决定是否发起请求。
export const navExceptionApi = {
  list: (params?: NavPriceExceptionListParams) =>
    request<PaginatedResponse<NavPriceException>>({
      method: "GET",
      url: "/nav-exceptions",
      params,
    }),

  /** 确认生效（候选确认，或已驳回 / 已撤销的重新登记）；reason 必填 */
  confirm: (id: number, reason: string, sourceRef?: string) =>
    request<NavPriceException>({
      method: "POST",
      url: `/nav-exceptions/${id}/confirm`,
      data: sourceRef ? { reason, source_ref: sourceRef } : { reason },
    }),

  /** 驳回候选（判为数据源问题，不沿用）；驳回后同一键不再重复产出候选 */
  reject: (id: number) =>
    request<NavPriceException>({
      method: "POST",
      url: `/nav-exceptions/${id}/reject`,
    }),
};
