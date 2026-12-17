"""执行器补检的纯时间/状态策略；不访问数据库、调度器或交易所。"""
from datetime import datetime, timedelta, timezone

from ..domain.timeframes import timeframe_ms

RETRY_DELAY_S = 300


def _utc(now: datetime) -> datetime:
    if now.tzinfo is None:
        raise ValueError("now 必须带时区")
    return now.astimezone(timezone.utc)


def closed_bar_open_at(timeframe: str, now: datetime) -> datetime:
    """当前最新已收盘 K 线的理论开盘时刻；2d 按 UTC 两日边界对齐。"""
    now = _utc(now)
    if timeframe == "1w":
        current_open = (now - timedelta(days=now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0)
        return current_open - timedelta(weeks=1)
    tf_ms = timeframe_ms(timeframe)
    now_ms = int(now.timestamp() * 1000)
    open_ms = (now_ms // tf_ms - 1) * tf_ms
    return datetime.fromtimestamp(open_ms / 1000, tz=timezone.utc)


def build_retry_state(previous: dict | None, timeframe: str,
                      error: str, now: datetime) -> dict:
    """生成可持久化补检状态；进入新周期时失败次数从一开始。"""
    now = _utc(now)
    bar = closed_bar_open_at(timeframe, now).isoformat()
    same_bar = previous and previous.get("bar_open_time") == bar
    attempts = int(previous.get("failed_attempts", 0)) + 1 if same_bar else 1
    return {
        "bar_open_time": bar,
        "next_retry_at": (now + timedelta(seconds=RETRY_DELAY_S)).isoformat(),
        "failed_attempts": attempts,
        "last_error": error,
    }
