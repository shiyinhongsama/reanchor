"""设置 API：交易所凭证（脱敏）、实盘总开关、连接测试。全部需登录令牌。"""
from fastapi import APIRouter
from pydantic import BaseModel

from ...infrastructure.exchange.ccxt_gate import CcxtGateAdapter
from ...services import settings_service as ss

router = APIRouter(prefix="/settings", tags=["settings"])

_adapter_factory = CcxtGateAdapter      # 测试注入点：替换为假适配器


class ExchangeSettingsIn(BaseModel):
    api_key: str = ""
    api_secret: str = ""               # 留空 = 保留已保存的密钥
    sandbox: bool = False


class LiveToggleIn(BaseModel):
    enabled: bool


@router.get("/exchange")
async def get_exchange():
    """脱敏后的交易所配置视图（secret 永不回显）。"""
    return ss.public_view(await ss.exchange_config())


@router.put("/exchange")
async def put_exchange(req: ExchangeSettingsIn):
    return await ss.save_exchange(req.api_key, req.api_secret, req.sandbox)


@router.post("/exchange/test")
async def test_exchange():
    """连接测试：用当前凭证读取合约账户 USDT 权益（不落单）。"""
    cfg = await ss.exchange_config()
    if not cfg["api_key"] or not cfg["api_secret"]:
        return {"ok": False, "error": "未配置完整的 API key/secret"}
    adapter = _adapter_factory(cfg["api_key"], cfg["api_secret"], cfg["sandbox"])
    try:
        equity = await adapter.get_equity()
        return {"ok": True, "equity": equity, "sandbox": cfg["sandbox"]}
    except Exception as e:  # noqa: BLE001 - 连接/鉴权失败如实回报，不外泄密钥
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}
    finally:
        await adapter.close()


@router.post("/live")
async def toggle_live(req: LiveToggleIn):
    """实盘总开关：开启后执行器与手动单走真实下单（需已配置凭证）。"""
    return await ss.set_live(req.enabled)
