"""策略模板与实盘 API（一期骨架）。"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ...infrastructure.db import get_session
from ...infrastructure.exchange.ccxt_gate import CcxtGateAdapter
from ...schemas import LiveOrderRequest, LiveStatus
from ...services import executor_service as svc
from ...services import settings_service as ss
from ...services.backtest_runner import STRATEGIES
from ...services.live_runner import runner as live_runner

router = APIRouter(tags=["strategies", "live"])


@router.get("/strategies")
async def list_strategies():
    """策略模板列表：含参数 schema（执行器创建时按此校验）。"""
    return {"strategies": [
        {"name": cls.name,
         "description": (cls.__doc__ or "").strip().splitlines()[0] if cls.__doc__ else cls.name,
         "params": getattr(cls, "params_schema", {})}
        for cls in STRATEGIES.values()]}


@router.get("/live/status", response_model=LiveStatus)
async def live_status(session: AsyncSession = Depends(get_session)):
    cfg = await ss.exchange_config()
    running = await svc.count_by_status(session, "running")
    return LiveStatus(enabled=cfg["live_enabled"],
                      running_executors=running, open_positions=[])


@router.get("/live/scheduler")
async def scheduler_status():
    """调度器任务列表：每个 running 执行器的下一次触发时刻。"""
    return {"jobs": live_runner.jobs()}


@router.post("/live/orders")
async def submit_order(req: LiveOrderRequest):
    """手动下单。默认 dry_run；真实单需实盘总开关开启 + API key + 数量>0。"""
    cfg = await ss.exchange_config()
    if not req.dry_run:
        if not cfg["live_enabled"]:
            raise HTTPException(403, "实盘总开关未开启，仅支持 dry_run（可在设置中开启）")
        if req.qty <= 0:
            raise HTTPException(422, "真实下单必须指定 qty（币数）")
    adapter = CcxtGateAdapter(cfg["api_key"], cfg["api_secret"], cfg["sandbox"])
    try:
        return await adapter.place_order(req.symbol, req.side, req.qty, dry_run=req.dry_run)
    finally:
        await adapter.close()
