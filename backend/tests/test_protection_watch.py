"""Gate 小数张、实盘巡检与异常状态（无网络）。"""
import asyncio
from types import SimpleNamespace
from datetime import timedelta
from unittest.mock import AsyncMock, patch, MagicMock

from tests.test_real_orders import FakeEx, _adapter, _posted


class EthEx(FakeEx):
    async def publicFuturesGetSettleContractsContract(self, params):
        return {"quanto_multiplier": "0.01", "order_size_min": "0.1", "enable_decimal": True}


async def main():
    fake = EthEx(position={"size": "-2.1", "entry_price": "1449.42", "lever": "200",
                           "pos_margin_mode": "cross", "initial_margin": "0.17",
                           "value": "30.43"}, equity=395.83, last=1449)
    a = _adapter(fake)
    await a.place_order("ETHUSDT", "short", 0.021038, dry_run=False)
    assert _posted(fake, "post_order")[0]["size"] == "-2.1"
    await a.set_stop("ETHUSDT", 1750.3, dry_run=False)
    assert _posted(fake, "post_trigger")[0]["initial"]["size"] == 0
    await a.place_order("ETHUSDT", "close", 1, dry_run=False)
    assert _posted(fake, "post_order")[1]["size"] == "2.1"

    from app.services.protection_watch import inspect_position
    m = SimpleNamespace(symbol="ETHUSDT", max_leverage=3, equity_mode="account_pct",
                        equity_pct=.333, state={"position": {"side": -1, "qty": .021,
                                                            "current_stop": 1750.3}})
    fake.calls.clear()
    order = fake.open_triggers[-1]
    order["initial"]["is_reduce_only"] = order["initial"].pop("reduce_only")
    r = await inspect_position(a, m)
    assert r["status"] == "verified" and r["stop_id"] == "s1"
    assert r["stop_kind"] == "position" and r["covered"] == 2.1
    m.state["position"]["stop_id"] = "other"
    assert (await inspect_position(a, m))["status"] == "missing"
    m.state["position"].pop("stop_id")
    assert r["leverage_warning"] and r["leverage"] == 200
    assert abs(r["allocated"] - 395.83 * .333) < 1e-8
    for part, key, value in [("initial", "size", "2"), ("initial", "size", "-2.1"),
                             ("initial", "is_reduce_only", False), ("trigger", "rule", 2),
                             ("trigger", "price", "1700"), ("trigger", "price_type", 1)]:
        old = order[part][key]
        order[part][key] = value
        assert (await inspect_position(a, m))["status"] == "missing"
        order[part][key] = old
    order["order_type"] = ""
    order["initial"].update(size="2.1", close=False)
    legacy = await inspect_position(a, m)
    assert legacy["status"] == "verified" and legacy["stop_kind"] == "conditional"
    # 实盘巡检独立于交易任务，异常必须替换此前的绿色快照。
    from app.services import protection_watch as watch
    m.id = "eth"
    sf = MagicMock()
    sf.return_value.__aenter__.return_value.scalars = AsyncMock(return_value=[m])
    cfg = dict(live_enabled=True, api_key="k", api_secret="s", sandbox=True)
    fake.close = AsyncMock()
    with patch.object(watch, "exchange_config", AsyncMock(return_value=cfg)), \
            patch.object(watch, "CcxtGateAdapter", return_value=a) as ctor:
        await watch.poll(sf)
        assert watch.snapshot(m)["status"] == "verified"
        key, checked, result = watch._cache[m.id]
        watch._cache[m.id] = key, checked - timedelta(minutes=3), result
        assert watch.snapshot(m)["status"] == "stale"
        with patch.object(a, "find_stop", AsyncMock(side_effect=TimeoutError)):
            await watch.poll(sf)
        assert watch.snapshot(m)["status"] == "unknown"
        assert "stop_id" not in watch.snapshot(m)
        cfg["live_enabled"] = False
        await watch.poll(sf)
        assert ctor.call_count == 2 and fake.close.await_count == 2
        assert watch.snapshot(m) is None
    fake.open_triggers.clear()
    assert (await inspect_position(a, m))["status"] == "missing"
    fake.position = None
    assert (await inspect_position(a, m))["status"] == "mismatch"
    assert not any(name.startswith(("post", "del")) for name, _ in fake.calls)
    print("protection watch tests passed")


if __name__ == "__main__":
    asyncio.run(main())
