"""运行时设置测试：配置覆盖、脱敏、运行中安全锁及启动/修改竞态（独立临时库）。"""
import asyncio
import tempfile

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.infrastructure.models import Base
from app.schemas import ExecutorCreate, ExecutorUpdate
from app.services import executor_service as svc
from app.services import settings_service as ss

_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
engine = create_async_engine(f"sqlite+aiosqlite:///{_tmp.name}")
Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


def test_mask_key():
    assert ss.mask_key("") == ""
    assert ss.mask_key("short") == "****"
    assert ss.mask_key("abcdefghijklmnop") == "abcd****mnop"
    print("mask tests passed")


async def _expect_locked(coro):
    try:
        await coro
    except ValueError as e:
        assert "暂停全部执行器" in str(e), e
        return
    raise AssertionError("运行中的执行器未阻止实盘配置变更")


async def test_roundtrip():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # 空库：回落环境变量默认（live 关闭、无 key）
    cfg0 = await ss.exchange_config(Session)
    assert cfg0["live_enabled"] is False and cfg0["api_key"] == ""

    v1 = await ss.save_exchange("gatekey123456789", "topsecret", True, Session)
    assert v1["api_key_masked"] == "gate****6789"
    assert v1["has_key"] and v1["has_secret"] and v1["sandbox"] is True
    assert "topsecret" not in str(v1)                  # 视图绝不外泄密钥

    cfg = await ss.exchange_config(Session)
    assert cfg["api_key"] == "gatekey123456789"
    assert cfg["api_secret"] == "topsecret"
    assert cfg["sandbox"] is True and cfg["live_enabled"] is False

    # secret 留空 = 保留原值；只改 key 与沙盒
    await ss.save_exchange("newkey987654321", "", False, Session)
    cfg2 = await ss.exchange_config(Session)
    assert cfg2["api_key"] == "newkey987654321"
    assert cfg2["api_secret"] == "topsecret"           # 未被清空
    assert cfg2["sandbox"] is False
    print("roundtrip tests passed")

    # 实盘开关：运行时生效，DB 覆盖 env
    v2 = await ss.set_live(True, Session)
    assert v2["live_enabled"] is True
    assert (await ss.exchange_config(Session))["live_enabled"] is True
    await ss.set_live(False, Session)
    assert (await ss.exchange_config(Session))["live_enabled"] is False
    print("live toggle tests passed")


async def test_running_config_guard_and_start_race():
    async with Session() as s:
        m = await svc.create_executor(s, ExecutorCreate(symbol="BTCUSDT", equity_budget=1000))
        eid = m.id
        await svc.update_executor(s, eid, ExecutorUpdate(status="running"))

    # 任何 running 执行器都阻止 live/环境/凭证变化，包括 dry-run → live。
    await _expect_locked(ss.set_live(True, Session))
    await _expect_locked(ss.save_exchange("different-key", "", False, Session))
    await _expect_locked(ss.save_exchange("newkey987654321", "different-secret", False, Session))

    # 完全相同的配置和留空 secret 不算变更，刷新设置页仍可正常保存。
    unchanged = await ss.save_exchange("newkey987654321", "", False, Session)
    assert unchanged["live_enabled"] is False and unchanged["sandbox"] is False
    unchanged_live = await ss.set_live(False, Session)
    assert unchanged_live["live_enabled"] is False
    assert (await ss.exchange_config(Session))["api_key"] == "newkey987654321"

    async with Session() as s:
        await svc.update_executor(s, eid, ExecutorUpdate(status="paused"))
    await ss.set_live(True, Session)

    # 配置写入持锁期间，启动操作必须等待；最终启动使用已经提交的新配置。
    original_guard = ss._ensure_no_running
    entered = asyncio.Event()
    release = asyncio.Event()

    async def delayed_guard(session):
        entered.set()
        await release.wait()
        await original_guard(session)

    ss._ensure_no_running = delayed_guard
    try:
        save_task = asyncio.create_task(ss.set_live(False, Session))
        await entered.wait()
        async with Session() as s:
            start_task = asyncio.create_task(
                svc.update_executor(s, eid, ExecutorUpdate(status="running")))
            await asyncio.sleep(0)
            assert not start_task.done(), "启动操作未等待配置切换锁"
            release.set()
            await save_task
            started = await start_task
            assert started.status == "running"
    finally:
        ss._ensure_no_running = original_guard
    assert (await ss.exchange_config(Session))["live_enabled"] is False

    # 新启动的执行器同样会阻止下一次配置切换。
    await _expect_locked(ss.set_live(True, Session))
    async with Session() as s:
        await svc.update_executor(s, eid, ExecutorUpdate(status="paused"))
    await ss.set_live(True, Session)

    # 已暂停但仍有本地持仓也不能切换：否则真实持仓会被当成 dry-run，反之亦然。
    async with Session() as s:
        positioned = await svc.get_executor(s, eid)
        positioned.state = {"cash": 1000.0, "position": {
            "side": 1, "qty": 0.01, "entry_px": 100.0,
            "entry_stop": 90.0, "current_stop": 95.0}}
        await s.commit()
    await _expect_locked(ss.set_live(False, Session))
    await _expect_locked(ss.save_exchange("another-key", "", False, Session))
    async with Session() as s:
        flat = await svc.get_executor(s, eid)
        flat.state = {"cash": 1000.0, "position": None}
        await s.commit()
    await ss.set_live(False, Session)
    print("running config guard + start race tests passed")


if __name__ == "__main__":
    test_mask_key()
    asyncio.run(test_roundtrip())
    asyncio.run(test_running_config_guard_and_start_race())
    print("settings tests passed")
