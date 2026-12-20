"""C2 small-account replay. Independent collateral per leg, no exchange access."""
from dataclasses import dataclass, field
from math import ceil, floor

import numpy as np
import pandas as pd
from app.domain.sizing import ReanchorStop, SizingConfig, position_size, vt_scalar
from app.domain.strategy import StrategyParams
from app.strategies.ema_pullback_v1 import EmaPullbackV1
from run import Signals, prepare

from funding import ARCHIVES, ROOT

# Gate USDT contracts, public snapshot 2026-12-20. Base units per minimum lot,
# price tick, maintenance margin rate. Always floor quantity for risk control.
SPECS = {"BTC": (.0001, .1, .003), "ETH": (.001, .01, .003), "SOL": (.1, .01, .005)}
START = pd.Timestamp("2020-11-14", tz="UTC")
END = pd.Timestamp("2026-11-01", tz="UTC")
FX = 7.0
FEE = .00075


def size_for_lot(qty, lot):
    return floor(qty / lot + 1e-10) * lot if lot else qty


def inputs(symbol):
    bars = pd.read_csv(ROOT.parent / "cycle" / f"{symbol}.csv.gz",
                       index_col=0, parse_dates=[0]).loc["2020-09-15":]
    expected = pd.date_range(START - pd.Timedelta(days=60), END, freq="h", inclusive="left")
    if not bars.index.equals(expected) or bars.isna().any().any():
        raise ValueError(f"{symbol}: incomplete hourly prices")
    files = sorted(ARCHIVES.glob(symbol + "USDT-*.zip"))
    if len(files) != 73:
        raise ValueError("Run funding.py first")
    f = pd.concat(map(pd.read_csv, files), ignore_index=True)
    f.index = pd.to_datetime(f.calc_time, unit="ms", utc=True).dt.round("h")
    f = f.sort_index().loc[START:END]
    if (f.index.has_duplicates or f.index[0] != START or f.index[-1] != END
            or not np.isfinite(f.last_funding_rate).all()):
        raise ValueError(f"{symbol}: invalid funding series")
    wide = f.index.to_series().diff() > pd.Timedelta(hours=8)
    if wide.any():
        raise ValueError(f"{symbol}: funding gap {f.index[wide][:5]}")
    prices = bars.loc[START:]
    rates = f.last_funding_rate.reindex(prices.index + pd.Timedelta(hours=1), fill_value=0)
    print(symbol, len(f)-1, "settlements", f.last_funding_rate.sum(), flush=True)
    return bars, list(zip(prices.itertuples(), rates))


def signals(bars, h):
    b = bars.resample(f"{h}h").agg(dict(open="first", high="max", low="min",
                                        close="last", volume="sum")).reset_index()
    params = StrategyParams(dict(ema_n=15, slope_k=8))
    strategy = EmaPullbackV1() if h == 24 else Signals(prepare(b, 30, 3., 1, 0))
    d = strategy.prepare(b, params)
    # Only completed bars feed signals and initial stops. The final row is
    # used only to mark the trailing stop at the end of the last interval.
    return [(strategy.entry_signal(d, t, params),
             strategy.exit_signal(d, t, 1, params),
             strategy.exit_signal(d, t, -1, params),
             d.close.iloc[t-1], d.atr.iloc[t-1]) for t in range(60*24//h, len(b)+1)]


@dataclass
class Account:
    cash: float
    start: float = 0.
    qty: float = 0.
    basis: float = 0.
    last: float = 0.
    stop: ReanchorStop | None = None
    history: list = field(default_factory=list)
    fees: float = 0.
    slip: float = 0.
    funding: float = 0.
    opened: int = 0
    skipped: int = 0
    liquidations: int = 0

    @property
    def value(self):
        return self.cash + self.qty * (self.last - self.basis)

    def trade(self, change, price, fee, slip):
        fill = price * (1 + slip if change > 0 else 1 - slip)
        cost = abs(change) * fill * fee
        self.fees += cost
        self.slip += abs(change) * abs(fill-price)
        self.cash -= cost
        if self.qty:
            assert change == -self.qty
            self.cash += self.qty * (fill - self.basis)
        else:
            self.opened += 1
        self.qty += change
        self.basis = fill

    def step(self, bar, rate, signal, spec, cfg, mult, slip, final):
        lot, tick, maintenance = spec
        if signal is not None:
            go, exit_long, exit_short, close, atr = signal
            if self.qty:
                exit_signal = exit_long if self.qty > 0 else exit_short
                if exit_signal:
                    self.trade(-self.qty, bar.open, FEE, slip)
                else:
                    self.stop.update(close, atr)
            elif go and self.cash > 0:
                distance = mult * atr
                initial = close - go * distance
                qty = position_size(self.cash, bar.open*(1 + go*slip), distance,
                                    vt_scalar(self.history, cfg), cfg)
                qty = size_for_lot(qty, lot)
                if qty > 0 and initial > 0:
                    self.trade(qty*go, bar.open, FEE, slip)
                    self.stop = ReanchorStop(go, initial, mult)
                else:
                    self.skipped += 1
        self.last = bar.close
        if not self.qty:
            return
        long = self.qty > 0
        stop = (ceil if long else floor)(self.stop.current / tick) * tick
        # Continuous move reaches the nearer barrier first. A gap through
        # maintenance at the open takes priority over the stop.
        liq = (self.basis - self.cash/self.qty) / (1 - (maintenance if long else -maintenance))
        barrier = max(stop, liq) if long else min(stop, liq)
        if (bar.low <= barrier if long else bar.high >= barrier):
            px = min(bar.open, barrier) if long else max(bar.open, barrier)
            if (px <= liq if long else px >= liq):
                self.liquidations += 1
                self.cash = self.qty = 0.
                return
            self.trade(-self.qty, px, FEE, slip)
            self.cash = max(0., self.cash)
        else:
            amount = self.qty * bar.close * rate
            self.cash -= amount
            self.funding += amount
            if self.value <= abs(self.qty)*bar.close*maintenance:
                self.liquidations += 1
                self.cash = self.qty = 0.
            elif final:
                self.trade(-self.qty, bar.close, FEE, slip)


def transfer(accounts, deposit):
    # Split incoming cash equally per coin within each strategy. Rebalance
    # the two strategy budgets using free collateral only, never resize trades.
    for group, weight in [(accounts[:3], .3), (accounts[3:], .7)]:
        for a in group:
            a.cash += deposit * weight / 3
    shift = .3 * sum(a.value for a in accounts) - sum(a.value for a in accounts[:3])
    source, dest = accounts[3:], accounts[:3]
    if shift < 0:
        source, dest = dest, source
    free = [max(0., min(a.cash, a.value - abs(a.qty)*a.last/3)) for a in source]
    amount = min(abs(shift), sum(free))
    if amount:
        for a, v in zip(source, free):
            a.cash -= amount * v / sum(free)
        total = sum(a.value for a in dest)
        for a in dest:
            a.cash += amount * (a.value/total if total else 1/3)


def replay(data, monthly, risk=.05, slip=.0002, fractional=False, recent=False,
           funding_shock=False):
    accounts = [Account(1000/FX*w/3) for w in (.3, .7) for _ in SPECS]
    legs = []
    for a, (symbol, h, bars, sig) in zip(accounts, data):
        cfg = SizingConfig(risk_frac=risk, vol_target=1.25, bars_per_year=365*24/h)
        spec = SPECS[symbol]
        if fractional:
            spec = (0., *spec[1:])
        legs.append((a, h, bars, sig, spec, cfg, 3. if h == 24 else 1.5))
    records = []
    nav = 1.
    capital = 1000.
    prev = 1000/FX
    n = len(legs[0][2])
    first = (END - pd.Timedelta(days=365) - START).days*24 if recent else 0
    for i in range(first, n):
        for a, h, bars, sig, spec, cfg, mult in legs:
            if i % h == 0:
                a.start = a.value
            bar, rate = bars[i]
            if funding_shock and rate:
                # Force every nonzero settlement to cost at least 3bp, either side.
                side = a.qty if a.qty else (sig[i//h][0] if i%h == 0 else 0)
                rate = max(abs(rate), .0003) * np.sign(side)
            a.step(bar, rate, sig[i//h] if i%h == 0 else None, spec, cfg, mult, slip, i == n-1)
            if (i+1)%h == 0 and i >= first+h and a.start > 0:
                a.history.append(a.value/a.start - 1)
        if (i+1)%24:
            continue
        day = bar.Index.normalize()
        balance = sum(a.value for a in accounts)
        ret = balance/prev - 1
        nav *= 1 + ret
        if not balance > 0:
            raise ValueError("Historical portfolio exhausted")
        gross = sum(abs(a.qty)*a.last for a in accounts)/balance
        if day.is_month_end:
            transfer(accounts, monthly/FX)
            capital += monthly
            balance += monthly/FX
        prev = sum(a.value for a in accounts)
        assert abs(prev-balance) < 1e-7
        records.append((day, ret, nav, capital, prev*FX, gross))
    frame = pd.DataFrame(records, columns="day ret nav paid assets gross".split()).set_index("day")
    detail = pd.DataFrame([dict(symbol=key[0], hours=key[1], opened=a.opened, skipped=a.skipped,
                                liquidations=a.liquidations, fees=a.fees*FX, slip=a.slip*FX,
                                funding=a.funding*FX) for a, key in zip(accounts, data)])
    return frame, detail
