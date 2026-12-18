"""真实下单路径测试：FakeEx 捕获裸接口调用，验证合约张数换算、杠杆硬顶、
reduce-only 平仓、止损触发委托的撤旧挂新（全程无网络、无真实订单）。"""
import asyncio

from app.infrastructure.exchange.ccxt_gate import CcxtGateAdapter


def _raises(exc_type, fn, match=""):
    """零依赖的 raises 断言：期望 fn() 抛出 exc_type 且消息含 match。"""
    try:
        fn()
    except exc_type as e:
        assert match in str(e), f"异常消息不含 {match!r}: {e}"
        return
    raise AssertionError(f"未抛出预期的 {exc_type.__name__}")


class FakeEx:
    """模拟 Gate 裸接口（含私有账户/持仓），记录所有调用。"""

    def __init__(self, position=None, equity=1000.0, last=97000.0, confirm_stop=True):
        self.position = position       # 裸持仓 {"size": 300, "entry_price": "90000"} | None
        self.equity = equity
        self.last = last
        self.calls = []
        self.open_triggers = [{"id": "t1"}, {"id": "t2"}]
        self.confirm_stop = confirm_stop

    async def publicFuturesGetSettleContractsContract(self, params):
        self.calls.append(("contract_meta", params))
        return {"quanto_multiplier": "0.0001"}         # BTC_USDT：1 张 = 0.0001 BTC

    async def publicFuturesGetSettleTickers(self, params):
        self.calls.append(("ticker", params))
        return [{"last": str(self.last)}]

    async def privateFuturesGetSettlePositionsContract(self, params):
        self.calls.append(("get_position", params))
        return self.position or {"size": 0}

    async def privateFuturesGetSettleAccounts(self, params):
        self.calls.append(("accounts", params))
        return {"total": str(self.equity)}

    async def privateFuturesPostSettleOrders(self, body):
        self.calls.append(("post_order", body))
        return {"id": "o1", "status": "finished", "fill_price": "97001.5"}

    async def privateFuturesGetSettlePriceOrders(self, params):
        self.calls.append(("list_triggers", params))
        return self.open_triggers

    async def privateFuturesDeleteSettlePriceOrdersOrderId(self, params):
        self.calls.append(("del_trigger", params))
        self.open_triggers = [o for o in self.open_triggers if o["id"] != params["order_id"]]
        return {}

    async def privateFuturesPostSettlePriceOrders(self, body):
        self.calls.append(("post_trigger", body))
        if self.confirm_stop:
            self.open_triggers.append({"id": "s1", "status": "open", **body})
        return {"id": "s1"}


def _adapter(fake: FakeEx) -> CcxtGateAdapter:
    a = CcxtGateAdapter("k", "s")       # 构造不触网；随后替换底层 exchange
    a._ex = fake
    return a


def _posted(fake: FakeEx, name):
    return [c[1] for c in fake.calls if c[0] == name]


def test_dry_run_untouched():
    fake = FakeEx()
    a = _adapter(fake)
    r = asyncio.run(a.place_order("BTCUSDT", "long", 0.01, dry_run=True))
    assert r["status"] == "simulated" and r["dry_run"] is True
    assert fake.calls == []                       # dry-run 零外部调用
    r = asyncio.run(a.set_stop("BTCUSDT", 90000, dry_run=True))
    assert r["status"] == "simulated" and fake.calls == []
    print("dry_run tests passed")


def test_no_api_key_rejected():
    a = CcxtGateAdapter("", "")                   # 无 key
    a._ex = FakeEx()
    _raises(PermissionError,
            lambda: asyncio.run(a.place_order("BTCUSDT", "long", 0.01, dry_run=False)))
    _raises(PermissionError,
            lambda: asyncio.run(a.set_stop("BTCUSDT", 90000, dry_run=False)))
    print("no-key rejection tests passed")


def test_open_long_short():
    fake = FakeEx()
    a = _adapter(fake)
    r = asyncio.run(a.place_order("BTCUSDT", "long", 0.01, dry_run=False))
    body = _posted(fake, "post_order")[0]
    assert body["size"] == 100                    # 0.01 BTC / 0.0001 = 100 张
    assert body["price"] == "0" and body["tif"] == "ioc"    # 市价
    assert "reduce_only" not in body
    assert r["fill_price"] == 97001.5 and r["qty"] == 0.01 and r["dry_run"] is False

    fake2 = FakeEx()
    a2 = _adapter(fake2)
    asyncio.run(a2.place_order("BTCUSDT", "short", 0.02, dry_run=False))
    assert _posted(fake2, "post_order")[0]["size"] == -200  # 做空=负 size
    print("open long/short tests passed")


def test_leverage_cap():
    fake = FakeEx(equity=1000.0)                  # 硬顶 3x → 名义上限 3000
    a = _adapter(fake)
    _raises(PermissionError,
            lambda: asyncio.run(a.place_order("BTCUSDT", "long", 0.1, dry_run=False)),
            match="杠杆硬顶")                      # 9700 > 3000
    assert _posted(fake, "post_order") == []      # 拒单后不得落单
    print("leverage cap tests passed")


def test_min_size():
    a = _adapter(FakeEx())
    _raises(ValueError,
            lambda: asyncio.run(a.place_order("BTCUSDT", "long", 0.00001, dry_run=False)),
            match="最小合约单位")
    print("min size tests passed")


def test_close_reduce_only():
    fake = FakeEx(position={"size": 300, "entry_price": "90000"})
    a = _adapter(fake)
    r = asyncio.run(a.place_order("BTCUSDT", "close", 0.01, dry_run=False))  # qty 参数被实际持仓覆盖
    body = _posted(fake, "post_order")[0]
    assert body["size"] == -300 and body["reduce_only"] is True
    assert r["qty"] == 0.03 or abs(r["qty"] - 0.03) < 1e-12

    empty = FakeEx(position=None)                 # 无持仓 → 不落单
    a2 = _adapter(empty)
    r2 = asyncio.run(a2.place_order("BTCUSDT", "close", 0.01, dry_run=False))
    assert r2["status"] == "no_position" and _posted(empty, "post_order") == []
    print("close reduce-only tests passed")


def test_non_positive_equity_rejected():
    """权益为零或负数不能绕过杠杆硬顶。"""
    for equity in (0.0, -10.0):
        fake = FakeEx(equity=equity)
        a = _adapter(fake)
        _raises(PermissionError,
                lambda: asyncio.run(a.place_order("BTCUSDT", "long", 0.01, dry_run=False)),
                match="权益")
        assert _posted(fake, "post_order") == []
    print("non-positive equity rejection tests passed")


def test_rounded_contract_notional_cap():
    """硬顶按取整后的实际合约数量计算，不能用取整前较小名义价值放行。"""
    fake = FakeEx(equity=1000.75)  # 上限 3002.25；取整前 3002.247，310 张实际为 3007
    a = _adapter(fake)
    _raises(PermissionError,
            lambda: asyncio.run(a.place_order("BTCUSDT", "long", 0.030951, dry_run=False)),
            match="杠杆硬顶")
    assert _posted(fake, "post_order") == []
    print("rounded contract leverage cap tests passed")


def test_set_stop_replace_semantics():
    long_fake = FakeEx(position={"size": 200, "entry_price": "90000"})
    a = _adapter(long_fake)
    long_fake.open_triggers[0].update(
        status="open", order_type="close-long-position",
        initial=dict(contract="BTC_USDT", size="0", auto_size="close", is_close=False,
                     price="0", tif="ioc", is_reduce_only=True, text="api"),
        trigger=dict(price="90000", rule=2, price_type=0, strategy_type=0))
    r = asyncio.run(a.set_stop("BTCUSDT", 91000.5, dry_run=False,
                               previous_id="t1", previous_px=90000))
    assert [p["order_id"] for p in _posted(long_fake, "del_trigger")] == ["t1"]
    assert any(o["id"] == "t2" for o in long_fake.open_triggers)
    body = _posted(long_fake, "post_trigger")[0]
    assert body["trigger"]["rule"] == 2                     # 多损：价格 ≤ stop
    assert body["trigger"]["price"] == "91000.5"
    assert body["order_type"] == "close-long-position"
    assert body["initial"]["size"] == 0 and body["initial"]["close"] is True
    assert body["initial"]["reduce_only"] is True
    assert r["cancelled"] == 1
    names = [name for name, _params in long_fake.calls]
    post_idx = names.index("post_trigger")
    assert names[post_idx + 1] == "list_triggers", "新止损必须先回读确认"
    assert names.index("del_trigger") > post_idx + 1, "确认新止损前不得撤旧止损"
    assert all(p["order_id"] != "s1" for p in _posted(long_fake, "del_trigger"))
    assert any(o["id"] == "s1" for o in long_fake.open_triggers)

    short_fake = FakeEx(position={"size": -200, "entry_price": "90000"})
    a2 = _adapter(short_fake)
    asyncio.run(a2.set_stop("BTCUSDT", 89000, dry_run=False))
    body2 = _posted(short_fake, "post_trigger")[0]
    assert body2["trigger"]["rule"] == 1 and body2["initial"]["size"] == 0
    assert body2["order_type"] == "close-short-position"
    assert body2["initial"]["close"] and body2["initial"]["reduce_only"]
    assert not _posted(short_fake, "del_trigger")

    none_fake = FakeEx(position=None)
    a3 = _adapter(none_fake)
    r3 = asyncio.run(a3.set_stop("BTCUSDT", 90000, dry_run=False))
    assert r3["status"] == "no_position" and _posted(none_fake, "post_trigger") == []
    print("set_stop safe replacement tests passed")


def test_set_stop_requires_readback_confirmation():
    """新止损回读失败必须报错，并保留旧止损，不能留下无保护仓位。"""
    fake = FakeEx(position={"size": 200, "entry_price": "90000"}, confirm_stop=False)
    a = _adapter(fake)
    _raises(RuntimeError, lambda: asyncio.run(a.set_stop("BTCUSDT", 91000.5, dry_run=False)),
            match="止损委托未确认")
    assert _posted(fake, "del_trigger") == [], "新止损未确认时不得撤旧止损"
    assert {o["id"] for o in fake.open_triggers} == {"t1", "t2"}
    print("stop readback confirmation tests passed")


def test_native_retry_and_manual_orders():
    fake = FakeEx(position={"size": -2, "entry_price": "1449"}, confirm_stop=False)
    a = _adapter(fake)
    def submit():
        return asyncio.run(a.set_stop("ETHUSDT", 1750.3, dry_run=False))
    _raises(RuntimeError, submit, "未确认")
    body = _posted(fake, "post_trigger")[0]
    order = dict(body, id="s1", status="open", is_stop_order=False)
    order["initial"] = dict(contract="ETH_USDT", size="0", auto_size="close",
                            is_close=False, is_reduce_only=True, price="0", tif="ioc")
    fake.open_triggers.append(order)
    order["order_type"] = ""
    _raises(RuntimeError, submit, "未确认")
    order["order_type"] = "close-short-position"
    assert submit()["verified"]
    assert len(_posted(fake, "post_trigger")) == 1
    assert not _posted(fake, "del_trigger")
    # 同向手工原生止损不可覆盖，改价后也不可认领。
    order["initial"]["text"] = "app"
    _raises(RuntimeError, submit)
    assert len(_posted(fake, "post_trigger")) == 1
    assert not _posted(fake, "del_trigger")


def test_tick_rounding_and_preserved_orders():
    class TickEx(FakeEx):
        async def publicFuturesGetSettleContractsContract(self, params):
            return {"quanto_multiplier": "0.01", "order_price_round": "0.05"}

    for size, price in [(-2, 1750.3), (2, 1750.35)]:
        fake = TickEx(position={"size": size, "mode": "single"})
        adapter = _adapter(fake)
        result = asyncio.run(adapter.set_stop("ETHUSDT", 1750.321, dry_run=False))
        assert result["stop_px"] == price
        assert not _posted(fake, "del_trigger")
        order = fake.open_triggers[-1]
        # 原生止盈与止损共享 order_type，仅触发方向相反。
        order["id"] = "manual-tp"
        order["trigger"]["rule"] = 3 - order["trigger"]["rule"]
        order["initial"]["text"] = "app"
        asyncio.run(adapter.set_stop("ETHUSDT", price, dry_run=False))
        assert not _posted(fake, "del_trigger")
        assert any(o["id"] == "manual-tp" for o in fake.open_triggers)

    fake = TickEx(position={"size": 2, "mode": "dual_long"})
    _raises(RuntimeError, lambda: asyncio.run(_adapter(fake).set_stop("ETHUSDT", 900, dry_run=False)))
    assert not _posted(fake, "post_trigger")


def test_smoke_cleanup_scope():
    from scripts.live_smoke import cleanup
    fake = FakeEx()
    adapter = _adapter(fake)
    asyncio.run(cleanup(adapter, None))
    assert not _posted(fake, "del_trigger")
    asyncio.run(cleanup(adapter, "t1"))
    assert [t["id"] for t in fake.open_triggers] == ["t2"]
    fake.position = {"size": 1}  # 模拟平仓回读仍有仓位
    asyncio.run(cleanup(adapter, "t2"))
    assert [t["id"] for t in fake.open_triggers] == ["t2"]


def test_fractional_position_size():
    """Gate 可能返回小数字符串形式的合约持仓；读取时必须保留真实数量。"""
    fake = FakeEx(position={"size": "284.5", "entry_price": "3000"})
    a = _adapter(fake)
    pos = asyncio.run(a.get_position("ETHUSDT"))
    assert pos["side"] == 1
    assert abs(pos["qty"] - 0.02845) < 1e-12, pos
    assert pos["entry_px"] == 3000.0
    print("fractional position size tests passed")


def test_position_not_found():
    class NotFoundEx(FakeEx):
        async def privateFuturesGetSettlePositionsContract(self, params):
            raise Exception('gate {"label":"POSITION_NOT_FOUND"}')
    a = _adapter(NotFoundEx())
    assert asyncio.run(a.get_position("BTCUSDT")) is None   # 无持仓=正常，不算错误

    class AuthEx(FakeEx):   # 其他异常（如鉴权失败）必须上抛，不得吞掉
        async def privateFuturesGetSettlePositionsContract(self, params):
            raise Exception('gate {"label":"INVALID_KEY"}')
    a2 = _adapter(AuthEx())
    _raises(Exception, lambda: asyncio.run(a2.get_position("BTCUSDT")), match="INVALID_KEY")
    print("position-not-found tests passed")


if __name__ == "__main__":
    test_dry_run_untouched()
    test_no_api_key_rejected()
    test_open_long_short()
    test_leverage_cap()
    test_non_positive_equity_rejected()
    test_rounded_contract_notional_cap()
    test_min_size()
    test_close_reduce_only()
    test_set_stop_replace_semantics()
    test_set_stop_requires_readback_confirmation()
    test_native_retry_and_manual_orders()
    test_tick_rounding_and_preserved_orders()
    test_smoke_cleanup_scope()
    test_fractional_position_size()
    test_position_not_found()
    print("real orders tests passed")
