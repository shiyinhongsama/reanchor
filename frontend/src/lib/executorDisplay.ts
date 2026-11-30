export const ACTION_LABEL: Record<string, { label: string; cls: string }> = {
  open: { label: "开仓", cls: "text-up" },
  close: { label: "平仓", cls: "text-down" },
  trail_stop: { label: "重锚止损", cls: "text-primary" },
  hold: { label: "持有", cls: "text-muted-foreground" },
  error: { label: "错误", cls: "text-warn" },
  circuit_break: { label: "熔断暂停", cls: "text-down" },
};

/** hold 是本轮无交易动作；是否“持有”必须由当前仓位决定，而非信号名称决定。 */
export function executorActionLabel(action: string, hasPosition: boolean): string {
  if (action === "hold") return hasPosition ? "持有" : "等待";
  return ACTION_LABEL[action]?.label ?? action;
}
