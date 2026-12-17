"""Gate 只读账户视图测试：字段口径、全持仓映射、未配置与安全失败（零外网）。"""
import asyncio

from fastapi import HTTPException

import app.api.v1.live as live_api
from app.infrastructure.exchange.ccxt_gate import CcxtGateAdapter


class FakeEx:
    def __init__(self):
        self.calls = []

    async def privateFuturesGetSettleAccounts(self, params):
        self.calls.append(("accounts", params))
        return {
            "total": "1000.25", "available": "420.5", "unrealised_pnl": "50",
            "position_margin": "400", "order_margin": "20", "currency": "USDT",
        }

    async def privateFuturesGetSettlePositions(self, params):
        self.calls.append(("positions", params))
        return [
            {"contract": "BTC_USDT", "size": 100, "entry_price": "90000",
             "mark_price": "91000", "unrealised_pnl": "12.5", "leverage": "3",
             "liq_price": "60000", "margin": "300", "value": "910"},
            {"contract": "ETH_USDT", "size": "-284.5", "entry_price": "3000",
             "mark_price": "2950", "unrealised_pnl": "1.5", "leverage": "0",
             "cross_leverage_limit": "5", "liq_price": "0", "margin": "120", "value": "59"},
            {"contract": "SOL_USDT", "size": 0},
        ]


async def _adapter_snapshot():
    adapter = CcxtGateAdapter("key", "secret")
    fake = FakeEx()
    adapter._ex = fake
    r = await adapter.get_account_snapshot()
    assert fake.calls == [
        ("accounts", {"settle": "usdt"}),
        ("positions", {"settle": "usdt", "holding": True}),
    ]
    # Gate total 不含浮盈；账户权益必须显式加上 unrealised_pnl。
    assert r["account"] == {
        "currency": "USDT", "equity": 1050.25, "wallet_balance": 1000.25,
        "available": 420.5, "unrealised_pnl": 50.0,
        "position_margin": 400.0, "order_margin": 20.0,
    }
    assert len(r["positions"]) == 2, "size=0 的仓位必须过滤"
    long, short = r["positions"]
    assert long["contract"] == "BTC_USDT" and long["side"] == "long"
    assert long["size"] == 100 and long["entry_price"] == 90000.0
    assert long["mark_price"] == 91000.0 and long["unrealised_pnl"] == 12.5
    assert long["leverage"] == 3.0 and long["liq_price"] == 60000.0
    assert short["contract"] == "ETH_USDT" and short["side"] == "short"
    assert short["size"] == -284.5 and short["leverage"] == 0.0
    assert short["cross_leverage_limit"] == 5.0
    # account_pct 定仓也使用含浮盈权益，不能只读钱包 total。
    assert await adapter.get_equity() == 1050.25
    print("adapter account snapshot tests passed")


class FakeAdapter:
    instances = []
    result = {
        "account": {"currency": "USDT", "equity": 100.0, "wallet_balance": 100.0,
                    "available": 80.0, "unrealised_pnl": 0.0,
                    "position_margin": 0.0, "order_margin": 0.0},
        "positions": [],
    }
    error = None

    def __init__(self, *args):
        self.args = args
        self.closed = False
        self.__class__.instances.append(self)

    async def get_account_snapshot(self):
        if self.error:
            raise self.error
        return self.result

    async def close(self):
        self.closed = True


async def _with_config(cfg, fn):
    original_config = live_api.ss.exchange_config
    original_factory = getattr(live_api, "_adapter_factory", None)
    live_api.ss.exchange_config = lambda: _async_value(cfg)
    live_api._adapter_factory = FakeAdapter
    FakeAdapter.instances = []
    FakeAdapter.error = None
    try:
        return await fn()
    finally:
        live_api.ss.exchange_config = original_config
        if original_factory is None:
            del live_api._adapter_factory
        else:
            live_api._adapter_factory = original_factory


def _async_value(value):
    async def result():
        return value
    return result()


async def _unconfigured():
    async def check():
        r = await live_api.account_snapshot()
        assert r["configured"] is False and r["account"] is None and r["positions"] == []
        assert FakeAdapter.instances == [], "未配置凭证时不得创建适配器或发送请求"
    await _with_config({"api_key": "", "api_secret": "", "sandbox": True,
                        "live_enabled": False}, check)
    print("unconfigured account tests passed")


async def _configured():
    async def check():
        r = await live_api.account_snapshot()
        assert r["configured"] is True and r["sandbox"] is True
        assert r["account"]["equity"] == 100.0 and r["as_of"].endswith("+00:00")
        assert len(FakeAdapter.instances) == 1
        adapter = FakeAdapter.instances[0]
        assert adapter.args == ("key", "secret", True) and adapter.closed
    # 只读查询不依赖实盘下单总开关。
    await _with_config({"api_key": "key", "api_secret": "secret", "sandbox": True,
                        "live_enabled": False}, check)
    print("configured account tests passed")


async def _safe_failure():
    async def check():
        FakeAdapter.error = RuntimeError("request failed with secret=do-not-leak")
        try:
            await live_api.account_snapshot()
            raise AssertionError("Gate 查询失败应返回 502")
        except HTTPException as e:
            assert e.status_code == 502
            assert "do-not-leak" not in str(e.detail) and "secret" not in str(e.detail)
            assert FakeAdapter.instances[0].closed
    await _with_config({"api_key": "key", "api_secret": "do-not-leak", "sandbox": False,
                        "live_enabled": False}, check)
    print("safe account failure tests passed")


async def _main():
    await _adapter_snapshot()
    await _unconfigured()
    await _configured()
    await _safe_failure()
    print("account tests passed")


if __name__ == "__main__":
    asyncio.run(_main())
