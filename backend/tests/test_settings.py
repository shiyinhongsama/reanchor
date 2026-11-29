"""运行时设置测试：DB 覆盖环境变量 / 脱敏回显 / secret 留空保留 / 实盘开关（独立临时库）。"""
import asyncio
import tempfile

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.infrastructure.models import Base
from app.services import settings_service as ss

_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
engine = create_async_engine(f"sqlite+aiosqlite:///{_tmp.name}")
Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


def test_mask_key():
    assert ss.mask_key("") == ""
    assert ss.mask_key("short") == "****"
    assert ss.mask_key("abcdefghijklmnop") == "abcd****mnop"
    print("mask tests passed")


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


if __name__ == "__main__":
    test_mask_key()
    asyncio.run(test_roundtrip())
    print("settings tests passed")
