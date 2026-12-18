"""Gate.io 适配器：ccxt.async_support 实现统一接口（设计决策 #7/8）。

- 行情走公共接口，无需 API key；
- 合约固定 defaultType="swap"（USDT-M 永续）；
- 非原生周期（2d）在适配层内重采样，调用方拿到的永远是目标周期；
- 真实下单走 Gate 裸私有接口（设计决策 #12）：合约元信息用单合约公共接口
  轻量获取，避开 ccxt load_markets 的全量拉取（国内直连常超时）；
- 安全闸：dry_run 默认；真实单需 API key + TP_LIVE_ENABLED；按实际合约张数计算的
  开仓名义价值超过正权益 × live_max_leverage 直接拒单；止损先挂新并确认，再撤旧。
"""
from __future__ import annotations

import asyncio
import math
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import time

import ccxt.async_support as ccxt
import pandas as pd

from ...domain.timeframes import TIMEFRAMES, timeframe_ms


def normalize_symbol(symbol: str) -> str:
    """'BTCUSDT' / 'BTC/USDT' -> 'BTC/USDT:USDT'（ccxt 永续统一格式）。"""
    s = symbol.upper().replace("_", "/")
    if ":" in s:
        return s
    if "/" not in s:
        for q in ("USDT", "USDC"):
            if s.endswith(q):
                s = s[: -len(q)] + "/" + q
                break
    base, _, quote = s.partition("/")
    return f"{base}/{quote}:{quote}"


def gate_contract(symbol: str) -> str:
    """'BTC/USDT:USDT' -> 'BTC_USDT'（Gate 裸接口合约名）。"""
    return normalize_symbol(symbol).split(":")[0].replace("/", "_")


def _margin_settings(row: dict) -> tuple[str, float]:
    """Gate 新版字段优先，兼容旧版 leverage=0 表示全仓。"""
    legacy = float(row.get("leverage") or 0)
    mode = row.get("pos_margin_mode") or ("isolated" if legacy else "cross")
    fallback = row.get("cross_leverage_limit") if mode == "cross" else legacy
    return mode, float(row.get("lever") or fallback or 0)


class CcxtGateAdapter:
    name = "gate"
    _COLS = ["open_time", "open", "high", "low", "close", "volume"]

    def __init__(self, api_key: str = "", api_secret: str = "", sandbox: bool = False):
        self.api_key = api_key
        self._pending_stops = {}
        self._ex = ccxt.gate({
            "apiKey": api_key,
            "secret": api_secret,
            "options": {"defaultType": "swap"},
            "headers": {"X-Gate-Size-Decimal": "1"},
            "enableRateLimit": True,
            "timeout": 30_000,          # 国内直连 gate 延迟偏高，默认 10s 容易超时
        })
        if sandbox:
            self._ex.set_sandbox_mode(True)

    async def klines(self, symbol: str, timeframe: str,
                     since_ms: int | None = None, until_ms: int | None = None) -> pd.DataFrame:
        """直接调 Gate 裸接口拿 K 线（绕过 ccxt load_markets——它要拉全市场合约清单，
        国内直连经常超时；裸 candlesticks 接口轻量且无需鉴权）。"""
        if timeframe not in TIMEFRAMES:
            raise ValueError(f"不支持的周期 {timeframe}，可选：{list(TIMEFRAMES)}")
        fetch_tf, _ = TIMEFRAMES[timeframe]
        contract = gate_contract(symbol)
        tf_s = timeframe_ms(fetch_tf) // 1000
        until_s = int(until_ms // 1000) if until_ms else int(time.time())
        since_s = int(since_ms // 1000) if since_ms is not None else until_s - 1000 * tf_s

        rows: list[dict] = []
        cursor = since_s
        while cursor < until_s:
            params = {"settle": "usdt", "contract": contract, "interval": fetch_tf,
                      "from": cursor, "to": until_s}
            batch = None
            for attempt in range(3):            # 国内直连偶发超时，退避重试
                try:
                    batch = await self._ex.publicFuturesGetSettleCandlesticks(params)
                    break
                except Exception:
                    if attempt == 2:
                        raise
                    await asyncio.sleep(2 * (attempt + 1))
            if not batch:
                break
            rows.extend(batch)
            last_t = max(int(r["t"]) for r in batch)
            if last_t <= cursor:
                break
            cursor = last_t + tf_s
            if len(batch) < 2000:      # Gate 单页上限 2000 根
                break

        if not rows:
            return pd.DataFrame(columns=self._COLS)
        df = pd.DataFrame([{
            "ts": int(r["t"]) * 1000, "open": float(r["o"]), "high": float(r["h"]),
            "low": float(r["l"]), "close": float(r["c"]), "volume": float(r.get("v") or 0),
        } for r in rows])
        df = df.drop_duplicates(subset="ts").sort_values("ts")
        df["open_time"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
        df = df[self._COLS].reset_index(drop=True)

        if fetch_tf != timeframe:  # 非原生周期：适配层内重采样（2d）
            groups = df.set_index("open_time").resample("48h", origin="epoch",
                                                        label="left", closed="left")
            candles = groups.agg({"open": "first", "high": "max", "low": "min",
                                  "close": "last", "volume": "sum"})
            df = candles.loc[groups.size() == 2].dropna().reset_index()
        return df

    async def _contract_meta(self, symbol: str) -> dict:
        """单合约元信息（公共裸接口，轻量、无需鉴权）：quanto_multiplier=每张合约的币数。"""
        info = await self._ex.publicFuturesGetSettleContractsContract(
            {"settle": "usdt", "contract": gate_contract(symbol)})
        quanto = float(info.get("quanto_multiplier") or 0)
        if not math.isfinite(quanto) or quanto <= 0:
            raise ValueError(f"无法获取 {symbol} 的合约乘子")
        step = Decimal(str(info.get("order_size_min") or 1))
        if not step.is_finite() or step <= 0:
            raise ValueError("无效合约最小数量")
        return {"quanto": quanto, "minimum": step,
                "price_tick": Decimal(str(info.get("order_price_round") or 0)),
                "decimal": info.get("enable_decimal", step < 1) is True}

    @staticmethod
    def _wire_size(size: Decimal) -> int | str:
        # Gate 小数张按十进制字符串传输，平仓与止损直接沿用真实持仓张数。
        return int(size) if size == int(size) else format(size, "f")

    @staticmethod
    def _to_contracts(qty: float, quanto: float) -> int:
        """币数 → 合约张数（Gate 下单单位为张）。"""
        size = int(round(qty / quanto))
        if size < 1:
            raise ValueError(f"数量 {qty} 小于最小合约单位（1 张 = {quanto} 币）")
        return size

    async def _last_price(self, symbol: str) -> float:
        rows = await self._ex.publicFuturesGetSettleTickers(
            {"settle": "usdt", "contract": gate_contract(symbol)})
        return float(rows[0]["last"])

    async def place_order(self, symbol: str, side: str, qty: float, *,
                          dry_run: bool = True) -> dict:
        if dry_run:
            return {"symbol": normalize_symbol(symbol), "side": side, "qty": qty,
                    "dry_run": True, "status": "simulated"}
        if not self.api_key:
            raise PermissionError("未配置 Gate.io API key，仅支持 dry_run")
        contract = gate_contract(symbol)
        if side == "close":
            pos = await self.get_position(symbol)   # 以交易所实际持仓为准
            if not pos:
                return {"symbol": contract, "side": side, "dry_run": False,
                        "status": "no_position"}
            quanto = pos["quanto"]
            size = self._wire_size(-Decimal(str(pos["contracts"])))   # 平多=负 size，平空=正
            body = {"contract": contract, "size": size, "price": "0",
                    "tif": "ioc", "reduce_only": True}
        else:
            if side not in ("long", "short"):
                raise ValueError(f"非法 side: {side}")
            meta = await self._contract_meta(symbol)
            quanto = meta["quanto"]
            if meta["decimal"]:
                step = meta["minimum"]
                size = (Decimal(str(qty)) // (Decimal(str(quanto)) * step)) * step
                if size < step:
                    raise ValueError("数量小于最小合约单位")
            else:
                size = Decimal(self._to_contracts(qty, quanto))
                if size < meta["minimum"]:
                    raise ValueError("数量小于最小合约单位")
            # 杠杆硬顶按实际下单张数计算，不能用取整前偏小的数量绕过限制。
            from ...core.config import get_settings
            max_lev = float(get_settings().live_max_leverage)
            equity = await self.get_equity()
            if equity <= 0:
                raise PermissionError(f"拒单：账户权益 {equity:.2f} USDT 必须大于 0")
            notional = float(size) * quanto * await self._last_price(symbol)
            if not all(math.isfinite(v) and v > 0 for v in (equity, max_lev, notional)):
                raise PermissionError("拒单：无效权益、杠杆或名义价值")
            if notional > equity * max_lev:
                raise PermissionError(
                    f"拒单：名义价值 {notional:.0f} USDT 超过权益 {equity:.0f} × {max_lev}x 杠杆硬顶")
            body = {"contract": contract, "size": self._wire_size(size if side == "long" else -size),
                    "price": "0", "tif": "ioc"}       # price=0 + ioc = 市价单

        r = await self._ex.privateFuturesPostSettleOrders({"settle": "usdt", **body})
        fill = float(r.get("fill_price") or 0) or None
        return {"id": r.get("id"), "symbol": contract, "side": side,
                "size": body["size"], "qty": abs(float(body["size"])) * quanto,
                "fill_price": fill, "status": r.get("status"), "dry_run": False}

    async def set_stop(self, symbol: str, stop_px: float, *, dry_run: bool = True,
                       previous_id: str | None = None, previous_px: float | None = None) -> dict:
        if dry_run:
            return {"symbol": normalize_symbol(symbol), "stop_px": stop_px,
                    "dry_run": True, "status": "simulated"}
        if not self.api_key:
            raise PermissionError("未配置 Gate.io API key，仅支持 dry_run")
        if not math.isfinite(stop_px) or stop_px <= 0:
            raise ValueError("无效止损价")
        contract = gate_contract(symbol)
        pos = await self.get_position(symbol)
        if not pos:
            return {"symbol": contract, "dry_run": False, "status": "no_position"}
        if pos["position_mode"] != "single":
            raise RuntimeError("原生持仓止损仅支持单向持仓模式")
        contracts = pos["contracts"]
        order_type = "close-long-position" if contracts > 0 else "close-short-position"
        rule = 2 if contracts > 0 else 1
        tick = pos["price_tick"]
        if tick:
            # 对齐合约价格精度，向保护更紧的一侧取整。
            rounding = ROUND_CEILING if contracts > 0 else ROUND_FLOOR
            stop_px = float((Decimal(str(stop_px)) / tick).to_integral_value(rounding=rounding) * tick)
            if stop_px <= 0:
                raise ValueError("止损价低于最小价格步长")
        params = {"settle": "usdt", "contract": contract, "status": "open"}
        key = (contract, contracts, stop_px, previous_id)
        order_id = self._pending_stops.get(key)
        if not order_id:
            existing = list(await self._ex.privateFuturesGetSettlePriceOrders(params.copy()))
            for order in existing:
                if order.get("order_type") != order_type:
                    continue
                trigger = order.get("trigger") or {}
                if str(trigger.get("rule")) == str(3 - rule):
                    continue  # 另一侧为止盈
                if not self._owned_stop(order, contract, contracts, previous_id, previous_px):
                    raise RuntimeError("已有未归属或被修改的持仓止损，请人工核查 Gate")
            # Gate 单向持仓按全仓数量动态平仓，size=0 必须同时指定 close。
            body = {
                "settle": "usdt", "order_type": order_type,
                "initial": {"contract": contract, "size": 0, "close": True,
                            "price": "0", "tif": "ioc", "reduce_only": True},
                "trigger": {"strategy_type": 0, "price_type": 0,
                            "price": str(stop_px), "rule": rule},
            }
            response = await self._ex.privateFuturesPostSettlePriceOrders(body)
            order_id = response.get("id")
            if not order_id or str(order_id) == str(previous_id) or any(
                    str(o.get("id")) == str(order_id) for o in existing):
                raise RuntimeError("止损委托未确认：未返回新的订单号")
            # 同一 tick 回读或撤旧失败，有限重试只复查已提交的 ID。
            self._pending_stops[key] = order_id

        orders = await self._ex.privateFuturesGetSettlePriceOrders(params.copy())
        matched = next((o for o in orders if str(o.get("id")) == str(order_id)), None)
        if not matched or matched.get("order_type") != order_type or not self.matches_stop(
                matched, contract, contracts, stop_px):
            raise RuntimeError(f"原生持仓止损委托未确认：id={order_id} stop={stop_px}")

        cancelled = 0
        if previous_id and str(previous_id) != str(order_id):
            old = next((o for o in orders if str(o.get("id")) == str(previous_id)), None)
            if old:
                if not self._owned_stop(old, contract, contracts, previous_id, previous_px):
                    raise RuntimeError(f"旧止损已变化，保留两单，请核查 Gate：{previous_id} / {order_id}")
                await self._ex.privateFuturesDeleteSettlePriceOrdersOrderId(
                    {"settle": "usdt", "order_id": old["id"]})
                cancelled = 1
        self._pending_stops.pop(key, None)
        return {"id": str(order_id), "symbol": contract, "stop_px": stop_px,
                "cancelled": cancelled, "status": "open", "dry_run": False,
                "verified": True}

    @classmethod
    def _owned_stop(cls, order, contract, contracts, previous_id, previous_px):
        return (bool(previous_id) and str(order.get("id")) == str(previous_id)
                and previous_px is not None
                and (order.get("initial") or {}).get("text") in (None, "", "api")
                and cls.matches_stop(order, contract, contracts, previous_px))

    @staticmethod
    def matches_stop(order, contract, contracts, stop_px):
        """核对原生持仓止损，兼容旧版按固定张数平仓的独立条件单。"""
        initial, trigger = order.get("initial") or {}, order.get("trigger") or {}
        reduce = initial.get("is_reduce_only", initial.get("reduce_only"))
        try:
            size = Decimal(str(initial["size"]))
            kind = order.get("order_type")
            if kind:
                expected = "close-long-position" if contracts > 0 else "close-short-position"
                # Gate 回读可能将 close=true 规范化为 auto_size=close、is_close=false。
                full_close = (initial.get("is_close", initial.get("close")) is True
                              or initial.get("auto_size") == "close")
                if kind != expected or size != 0 or not full_close:
                    return False
            elif size != -Decimal(str(contracts)):
                return False
            return bool(order.get("id") and order.get("status") == "open"
                        and initial.get("contract") == contract and reduce is True
                        and float(initial["price"]) == 0 and initial["tif"] == "ioc"
                        and int(trigger["rule"]) == (2 if contracts > 0 else 1)
                        and int(trigger["strategy_type"]) == int(trigger["price_type"]) == 0
                        and math.isclose(float(trigger["price"]), float(stop_px),
                                         rel_tol=1e-9, abs_tol=1e-8))
        except (KeyError, ArithmeticError, TypeError, ValueError):
            return False

    async def find_stop(self, symbol, contracts, stop_px, stop_id=None):
        contract = gate_contract(symbol)
        orders = await self._ex.privateFuturesGetSettlePriceOrders(
            {"settle": "usdt", "contract": contract, "status": "open"})
        return next((o for o in orders if (not stop_id or str(o.get("id")) == str(stop_id))
                     and self.matches_stop(o, contract, contracts, stop_px)), None)

    async def get_position(self, symbol: str) -> dict | None:
        # 裸私有接口（同决策 #12：避开 fetch_position 隐式 load_markets 的全量拉取）
        try:
            r = await self._ex.privateFuturesGetSettlePositionsContract(
                {"settle": "usdt", "contract": gate_contract(symbol)})
        except Exception as e:  # noqa: BLE001 - Gate 单仓模式下无持仓会报 POSITION_NOT_FOUND
            if "POSITION_NOT_FOUND" in str(e):
                return None
            raise
        # Gate 持仓 size 可能是小数字符串（如 ETH 的 "284.5"）；保留原始精度，
        # 不能用 int() 强转，也不能 int(float()) 截断真实持仓。
        size = float(r.get("size") or 0)
        if size == 0:
            return None
        meta = await self._contract_meta(symbol)
        quanto = meta["quanto"]
        mode, leverage = _margin_settings(r)
        return {"contracts": size, "quanto": quanto, "mode": mode,
                "position_mode": r.get("mode", "single"), "price_tick": meta["price_tick"],
                "leverage": leverage,
                "margin": float(r.get("initial_margin") or r.get("margin") or 0),
                "value": abs(float(r.get("value") or 0)),
                "side": 1 if size > 0 else -1,          # Gate：正 size=多，负=空
                "qty": abs(size) * quanto,
                "entry_px": float(r.get("entry_price") or 0)}

    async def get_equity(self) -> float:
        # 裸私有接口（fetch_balance 同样会触发 load_markets，一并绕开）。
        # Gate total 不含未实现盈亏；定仓权益必须包含浮盈，与 account_pct 设计口径一致。
        r = await self._ex.privateFuturesGetSettleAccounts({"settle": "usdt"})
        return float(r.get("total") or 0.0) + float(r.get("unrealised_pnl") or 0.0)

    async def get_account_snapshot(self) -> dict:
        """USDT 合约账户与全部实际持仓（只读裸接口，不触发 load_markets）。

        Gate 的 total 是钱包余额，不含未实现盈亏；对外权益统一为 total + unrealised_pnl。
        持仓数量保留 Gate 原生张数（正多负空），避免为换算币数而逐个请求合约元信息。
        """
        account = await self._ex.privateFuturesGetSettleAccounts({"settle": "usdt"})
        rows = await self._ex.privateFuturesGetSettlePositions(
            {"settle": "usdt", "holding": True})

        def number(row: dict, key: str) -> float:
            return float(row.get(key) or 0.0)

        wallet = number(account, "total")
        unrealised = number(account, "unrealised_pnl")
        positions = []
        for row in rows or []:
            # 与 get_position 一致：Gate 可能返回小数张数，展示时不得取整或截断。
            size = float(row.get("size") or 0)
            if size == 0:
                continue
            mode, leverage = _margin_settings(row)
            positions.append({
                "contract": row.get("contract") or "",
                "side": "long" if size > 0 else "short",
                "size": size,
                "entry_price": number(row, "entry_price"),
                "mark_price": number(row, "mark_price"),
                "unrealised_pnl": number(row, "unrealised_pnl"),
                "leverage": 0.0 if mode == "cross" else leverage,
                "cross_leverage_limit": leverage if mode == "cross" else 0.0,
                "liq_price": number(row, "liq_price"),
                "margin": number(row, "initial_margin" if row.get("initial_margin") is not None else "margin"),
                "value": number(row, "value"),
            })
        return {
            "account": {
                "currency": account.get("currency") or "USDT",
                "equity": wallet + unrealised,
                "wallet_balance": wallet,
                "available": number(account, "available"),
                "unrealised_pnl": unrealised,
                "position_margin": number(account, "position_margin"),
                "order_margin": number(account, "order_margin"),
            },
            "positions": positions,
        }

    async def close(self) -> None:
        await self._ex.close()
