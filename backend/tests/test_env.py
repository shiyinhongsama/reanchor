"""双指标环境快照测试：极端阈值 / 样本量门槛 / 同向共振 / 降级（纯函数 + 注入假数据源）。"""
import asyncio

from app.services import env_service as es


def _news(score, count=30):
    return {"hours": 24, "score": score, "count": count,
            "bullish": 0, "bearish": 0, "neutral": count}


def test_fng_extreme():
    assert es.combine_env({"value": 13}, None)["fng_state"] == "fear"
    assert es.combine_env({"value": 85}, None)["fng_state"] == "greed"
    assert es.combine_env({"value": 50}, None)["fng_state"] is None
    assert es.combine_env({"value": 13}, None)["alert"] is True
    assert es.combine_env({"value": 50}, None)["alert"] is False
    print("fng extreme tests passed")


def test_news_extreme_and_sample_gate():
    assert es.combine_env(None, _news(-0.35))["news_state"] == "bearish"
    assert es.combine_env(None, _news(0.25))["news_state"] == "bullish"
    assert es.combine_env(None, _news(0.05))["news_state"] is None
    # 样本量不足：即使分数极端也不判极端、不触发预警
    low = es.combine_env(None, _news(-0.9, count=3))
    assert low["news_state"] is None and low["alert"] is False
    # 分数缺失（全未打分）不触发
    assert es.combine_env(None, {"score": None, "count": 0})["alert"] is False
    print("news extreme/sample gate tests passed")


def test_resonance():
    # 极度恐慌 + 利空新闻 → 空头共振
    r = es.combine_env({"value": 10}, _news(-0.4))
    assert r["resonance"] == "bearish" and r["alert"] is True
    # 极度贪婪 + 利好新闻 → 多头共振
    r = es.combine_env({"value": 90}, _news(0.4))
    assert r["resonance"] == "bullish"
    # 反向不算共振（恐慌但新闻利好）
    assert es.combine_env({"value": 10}, _news(0.4))["resonance"] is None
    # 单指标极端不算共振
    assert es.combine_env({"value": 10}, _news(0.0))["resonance"] is None
    assert es.combine_env({"value": 50}, _news(-0.4))["resonance"] is None
    # 双指标都平静
    calm = es.combine_env({"value": 50}, _news(0.0))
    assert calm["alert"] is False and calm["resonance"] is None
    print("resonance tests passed")


async def test_get_env_with_fakes():
    async def fake_fng():
        return {"value": 12, "label": "Extreme Fear"}

    async def fake_news(hours):
        return _news(-0.5)

    env = await es.get_env(fng_fetcher=fake_fng, news_provider=fake_news)
    assert env["fng_state"] == "fear" and env["news_state"] == "bearish"
    assert env["resonance"] == "bearish"

    # FNG 源失败降级 None，新闻指标仍独立生效
    async def fng_fail():
        return None

    env2 = await es.get_env(fng_fetcher=fng_fail, news_provider=fake_news)
    assert env2["fng"] is None and env2["news_state"] == "bearish"
    assert env2["alert"] is True and env2["resonance"] is None

    # 新闻库为空（count=0）→ news 置 None，不触发新闻侧判定
    async def empty_news(hours):
        return _news(None, count=0)

    env3 = await es.get_env(fng_fetcher=fake_fng, news_provider=empty_news)
    assert env3["news"] is None and env3["news_state"] is None
    assert env3["fng_state"] == "fear"
    print("get_env tests passed")


if __name__ == "__main__":
    test_fng_extreme()
    test_news_extreme_and_sample_gate()
    test_resonance()
    asyncio.run(test_get_env_with_fakes())
    print("env tests passed")
