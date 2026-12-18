"""Gate 真实下单全链路联调（最小数量，真实资金！）。

流程：预检 → 开 1 张 BTC 多单 → 读回持仓 → 挂止损触发委托 → 核对 → 平仓 → 清理 → 对账。

安全约束：
- 独立于执行器：只读 settings 表取凭证，不改任何执行器状态、不开实盘总开关；
- 预检发现 BTC_USDT 已有持仓或已有触发委托时直接中止（不干扰现有仓位）；
- 仅在本次尝试开仓后收尾，确认空仓后只清理本次已确认的止损 ID；
- 必须显式传 --confirm-real 才会执行。

运行（在 backend/ 下）：PYTHONPATH=. .venv/Scripts/python scripts/live_smoke.py --confirm-real
"""
from __future__ import annotations

import asyncio
import sys

from app.infrastructure.exchange.ccxt_gate import CcxtGateAdapter, gate_contract
from app.services import settings_service as ss

SYMBOL = "BTCUSDT"
CONTRACT = gate_contract(SYMBOL)


async def cleanup(adapter: CcxtGateAdapter, stop_id: str | None) -> None:
    """仅在确认空仓后清理本次联调创建的止损。"""
    try:
        pos = await adapter.get_position(SYMBOL)
        if pos:
            r = await adapter.place_order(SYMBOL, "close", pos["qty"], dry_run=False)
            print(f"  [清理] 已平仓，成交价 {r.get('fill_price')}")
        if await adapter.get_position(SYMBOL):
            print("  [清理] 仍有持仓，保留止损，请人工检查 Gate")
            return
    except Exception as e:  # noqa: BLE001
        print(f"  [清理] 平仓异常（请手动检查！）: {type(e).__name__}: {e}")
        return
    if not stop_id:
        return
    try:
        triggers = await adapter._ex.privateFuturesGetSettlePriceOrders(
            {"settle": "usdt", "contract": CONTRACT, "status": "open"})
        for t in triggers or []:
            if str(t["id"]) != stop_id:
                continue
            await adapter._ex.privateFuturesDeleteSettlePriceOrdersOrderId(
                {"settle": "usdt", "order_id": t["id"]})
            print(f"  [清理] 撤销本次止损 {stop_id}")
    except Exception as e:  # noqa: BLE001
        print(f"  [清理] 撤委托异常（请手动检查！）: {type(e).__name__}: {e}")


async def main() -> int:
    if "--confirm-real" not in sys.argv:
        print("这是真实资金联调！确认执行请加 --confirm-real")
        return 2

    cfg = await ss.exchange_config()
    if not cfg["live_enabled"]:
        print("实盘总开关未开启，中止")
        return 2
    if not cfg["api_key"] or not cfg["api_secret"]:
        print("未配置 API 凭证，请先在设置菜单保存")
        return 2
    if cfg["sandbox"]:
        print("当前为测试网（sandbox）配置")
    adapter = CcxtGateAdapter(cfg["api_key"], cfg["api_secret"], cfg["sandbox"])

    attempted = False
    stop_id = None
    try:
        # ---------- 预检 ----------
        print("== 1. 预检：权益 / 价格 / 合约乘子 / 无既有仓位")
        equity0 = await adapter.get_equity()
        last = await adapter._last_price(SYMBOL)
        quanto = (await adapter._contract_meta(SYMBOL))["quanto"]
        print(f"  权益 {equity0:.4f} USDT · 最新价 {last} · 1 张 = {quanto} BTC")
        pos0 = await adapter.get_position(SYMBOL)
        if pos0:
            print(f"  中止：BTC_USDT 已有持仓 {pos0}，不干扰现有仓位")
            return 3
        existing = await adapter._ex.privateFuturesGetSettlePriceOrders(
            {"settle": "usdt", "contract": CONTRACT, "status": "open"})
        if existing:
            print(f"  中止：已有 {len(existing)} 张触发委托，不干扰现有策略")
            return 3

        # ---------- 开仓 ----------
        print(f"== 2. 开 1 张多单（{quanto} BTC，名义约 {quanto * last:.2f} USDT）")
        attempted = True
        r_open = await adapter.place_order(SYMBOL, "long", quanto, dry_run=False)
        print(f"  订单 id={r_open['id']} status={r_open['status']} "
              f"成交均价={r_open['fill_price']} 数量={r_open['qty']} BTC")
        assert r_open["status"] == "finished", f"开仓未完成: {r_open}"
        await asyncio.sleep(1)

        # ---------- 持仓核对 ----------
        print("== 3. 读回持仓核对")
        pos = await adapter.get_position(SYMBOL)
        assert pos and pos["side"] == 1, f"持仓不符: {pos}"
        print(f"  持仓：多 {pos['qty']} BTC · 开仓价 {pos['entry_px']}")

        # ---------- 止损委托 ----------
        stop_px = round(last * 0.95, 1)          # 5% 下方，仅验证挂撤，等平仓后即撤销
        print(f"== 4. 挂止损触发委托（{stop_px}）")
        r_stop = await adapter.set_stop(SYMBOL, stop_px, dry_run=False)
        stop_id = str(r_stop["id"])
        print(f"  止损委托 id={r_stop['id']} cancelled={r_stop['cancelled']}")
        open_triggers = await adapter._ex.privateFuturesGetSettlePriceOrders(
            {"settle": "usdt", "contract": CONTRACT, "status": "open"})
        assert len(open_triggers) == 1, f"触发委托数量异常: {len(open_triggers)}"
        t = open_triggers[0]
        print(f"  交易所核对：trigger={t['trigger']['price']} rule={t['trigger']['rule']} "
              f"size={t['initial']['size']} reduce_only={t['initial'].get('reduce_only')}")

        # ---------- 平仓 ----------
        print("== 5. 市价平仓（reduce-only）")
        r_close = await adapter.place_order(SYMBOL, "close", pos["qty"], dry_run=False)
        print(f"  订单 id={r_close['id']} status={r_close['status']} 成交均价={r_close['fill_price']}")
        await asyncio.sleep(1)
        assert await adapter.get_position(SYMBOL) is None, "平仓后仍有持仓！"

        # ---------- 对账 ----------
        print("== 6. 对账")
        equity1 = await adapter.get_equity()
        pnl_model = 0.0
        if r_open["fill_price"] and r_close["fill_price"]:
            pnl_model = quanto * (r_close["fill_price"] - r_open["fill_price"])
        print(f"  权益 {equity0:.4f} → {equity1:.4f}（差 {equity1 - equity0:+.4f} USDT）")
        print(f"  价格盈亏 {pnl_model:+.4f} USDT，差额主要为双边手续费")
        print("✅ 全链路通过：开仓 → 持仓核对 → 止损挂出 → 平仓 → 对账")
        return 0
    finally:
        if attempted:
            await cleanup(adapter, stop_id)
        await adapter.close()
        print("完成。执行器与实盘总开关未做任何改动。")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
