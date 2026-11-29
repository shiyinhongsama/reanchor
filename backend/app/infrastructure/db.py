"""数据库连接（一期 SQLite，换 Postgres 仅需改 TP_DATABASE_URL）。"""
from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from ..core.config import get_settings
from .models import Base

engine = create_async_engine(get_settings().database_url, echo=False)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # 轻量迁移：executors 后加列（create_all 不会 alter 既有表；幂等）
        cols = {r[1] for r in (await conn.exec_driver_sql("PRAGMA table_info(executors)")).all()}
        if "equity_mode" not in cols:
            await conn.exec_driver_sql(
                "ALTER TABLE executors ADD COLUMN equity_mode VARCHAR(16) DEFAULT 'fixed'")
        if "equity_pct" not in cols:
            await conn.exec_driver_sql(
                "ALTER TABLE executors ADD COLUMN equity_pct FLOAT DEFAULT 1.0")


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with SessionLocal() as session:
        yield session
