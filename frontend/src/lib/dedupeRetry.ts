/**
 * 录入防重共享工具（#994 申赎、#995 份额事件，后续 #996 现金转移复用）。
 *
 * 命中 `DUPLICATE_*` 后，用户确认“仍要提交”时构造重试 payload：
 * 保留原字段、只追加 allow_duplicate，避免页面自行重算金额/份额造成二次偏差。
 * 泛型版本不区分业务域，新增防重域无需再建一个几乎相同的文件
 * （也避免前端覆盖率分母反复漂移）。
 */
export function buildDuplicateRetryPayload<T extends object>(
  payload: T
): T & { allow_duplicate: true } {
  return { ...payload, allow_duplicate: true };
}
