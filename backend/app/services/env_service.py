"""大盘环境双指标：FNG 恐慌贪婪 × 新闻情绪，输出极端预警与共振方向。

设计：
- combine_env 为纯函数，阈值集中在此，便于单测与调参；
- 新闻情绪需满足样本量门槛（NEWS_MIN_COUNT），避免一两条标题就触发预警；
- 共振（resonance）= FNG 极端与新闻极端同向：极度恐慌+利空共振偏空、
  极度贪婪+利好共振偏多；反向或单指标极端不算共振；
- 任一外部源失败对应字段降级 None，不影响另一指标（信息面板，非交易链路）。
"""
from __future__ import annotations

from typing import Awaitable, Callable

from . import market_service
from . import news_service as ns

NEWS_EXTREME = 0.2      # 新闻加权分 |score| 极端阈值（[-1, 1] 区间）
NEWS_MIN_COUNT = 10     # 24h 内有效打分新闻的最小样本量


def combine_env(fng: dict | None, news: dict | None) -> dict:
    """双指标联动判定。

    fng: {"value": int, "label": str} | None
    news: aggregate() 输出（score/count/bullish/bearish/neutral）| None
    返回 fng_state(fear/greed)、news_state(bearish/bullish)、alert、resonance。
    """
    fng_value = (fng or {}).get("value")
    news_score = (news or {}).get("score")
    news_count = (news or {}).get("count") or 0

    fng_state = None
    if fng_value is not None:
        if fng_value <= 20:
            fng_state = "fear"
        elif fng_value >= 80:
            fng_state = "greed"

    news_state = None
    if news_score is not None and news_count >= NEWS_MIN_COUNT:
        if news_score <= -NEWS_EXTREME:
            news_state = "bearish"
        elif news_score >= NEWS_EXTREME:
            news_state = "bullish"

    resonance = None
    if fng_state == "fear" and news_state == "bearish":
        resonance = "bearish"
    elif fng_state == "greed" and news_state == "bullish":
        resonance = "bullish"

    return {
        "fng": fng,
        "fng_state": fng_state,
        "news": news,
        "news_state": news_state,
        "alert": bool(fng_state or news_state),
        "resonance": resonance,
    }


async def get_env(
    hours: int = 24,
    fng_fetcher: Callable[[], Awaitable[dict | None]] = market_service._fetch_fng,
    news_provider: Callable[[int], Awaitable[dict]] | None = None,
) -> dict:
    """实时组装双指标环境快照（fetcher 可注入以便测试）。"""
    if news_provider is None:
        async def news_provider(h: int) -> dict:
            rows = await ns.news_service.recent(hours=h, limit=500)
            return ns.aggregate(rows, hours=h)
    fng = await fng_fetcher()
    news = await news_provider(hours)
    return combine_env(fng, news if news.get("count") else None)
