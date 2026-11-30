import test from "node:test";
import assert from "node:assert/strict";
import { executorActionLabel } from "../src/lib/executorDisplay.ts";

test("空仓时的 hold 信号只显示等待", () => {
  assert.equal(executorActionLabel("hold", false), "等待");
});

test("持仓时的 hold 信号显示持有", () => {
  assert.equal(executorActionLabel("hold", true), "持有");
});

test("其他信号不受仓位文案影响", () => {
  assert.equal(executorActionLabel("open", false), "开仓");
  assert.equal(executorActionLabel("trail_stop", true), "重锚止损");
  assert.equal(executorActionLabel("unknown", false), "unknown");
});
