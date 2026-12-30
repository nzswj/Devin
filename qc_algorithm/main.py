"""PR #39 Trial 01, standalone Lean backtest on mapped MNQ minute bars."""

try:
    from AlgorithmImports import *
except ModuleNotFoundError as error:
    if error.name != "AlgorithmImports":
        raise
    QCAlgorithm = FeeModel = ImmediateFillModel = object

from collections import deque
from dataclasses import dataclass
from datetime import date, timedelta
from math import floor, isfinite, nan


TICK = .25
POINT_VALUE = 2
COMMISSION = .62
ROUND_TRIP = 2 * (COMMISSION + TICK * POINT_VALUE)
START, END = date(2020, 1, 2), date(2026, 11, 27)
MOMENTUM = "rth_intraday_momentum"
BREAKOUT = "compression_breakout"
PULLBACK = "vwap_trend_pullback"
OPENING = "opening_hour_eod_runner"
PRIORITY = MOMENTUM, BREAKOUT, PULLBACK, OPENING
ROLL_BLACKLIST = frozenset(map(date.fromisoformat, """
2020-03-13 2020-06-15 2020-09-14 2020-12-11 2021-03-15 2021-06-11 2021-09-10
2021-12-10 2022-03-14 2022-06-13 2022-09-12 2022-12-12 2023-03-13 2023-06-12
2023-09-11 2023-12-11 2024-03-11 2024-06-17 2024-09-16 2024-12-17 2025-03-18
2025-06-16 2025-09-16 2025-12-16 2026-03-16 2026-06-15 2026-09-15
""".split()))


def minute(time):
    return time.hour * 60 + time.minute


def session(time):
    return (time + timedelta(hours=6)).date()


def early_close(day):
    def observed(month, day_of_month):
        holiday = date(day.year, month, day_of_month)
        return holiday + timedelta(days={5: -1, 6: 1}.get(holiday.weekday(), 0))

    month, d, w = day.month, day.day, day.weekday()
    if month == 7:
        return (d == 3 and w < 5) or day == observed(7, 4)
    if month == 6:
        return day.year >= 2022 and day == observed(6, 19)
    if month == 11:
        return (w == 3 and 22 <= d <= 28) or (w == 4 and 23 <= d <= 29)
    if month == 12:
        return d == 24 and w < 5
    return w == 0 and (
        (month in (1, 2) and 15 <= d <= 21)
        or (month == 5 and d >= 25) or (month == 9 and d <= 7)
    )


@dataclass
class Bar:
    time: object
    contract: object
    open: float
    high: float
    low: float
    close: float
    volume: float

    def extend(self, other):
        self.high = max(self.high, other.high)
        self.low = min(self.low, other.low)
        self.close = other.close
        self.volume += other.volume


class Bucket:
    def __init__(self, period):
        self.period = period
        self.bar = None
        self.clock = None

    def push(self, bar):
        clock = bar.time.replace(minute=bar.time.minute // self.period * self.period)
        previous = self.bar
        if previous and previous.contract == bar.contract and self.clock == clock:
            previous.extend(bar)
            return None, False
        start = bar.time if clock == self.clock else clock
        self.bar = Bar(start, bar.contract, bar.open, bar.high, bar.low, bar.close, bar.volume)
        self.clock = clock
        fresh = (previous is not None and session(previous.time) == session(start)
                 and start - previous.time == timedelta(minutes=self.period))
        return previous, fresh


class Average:
    def __init__(self, period, ema=False):
        self.alpha = 2 / (period + 1) if ema else 1 / period
        self.period = period
        self.count = 0
        self.value = nan

    def update(self, value):
        if isfinite(value):
            self.value = value if not self.count else (1 - self.alpha) * self.value + self.alpha * value
            self.count += 1
        return self.value if self.count >= self.period else nan


def true_range(high, low, previous):
    return max(high - low, abs(high - previous), abs(low - previous))


@dataclass(frozen=True)
class Decision:
    side: int = 0
    risk: float = 0
    exit: bool = False
    exit_if_unprofitable: bool = False
    close: float = 0


class OpeningHourEodRunner:
    or_minutes = 15
    min_efficiency = .64
    stop_atr_mult = 1.55
    trail_atr_mult = 5.

    def __init__(self):
        self.atr = Average(14)
        self.daily_atr = Average(14)
        self.daily_ema = Average(20, ema=True)
        self.previous = self.prior_close = self.prior_trend = self.prior_atr = nan
        self.day = self.rth = None

    def update(self, bar, basis):
        m, day = minute(bar.time), session(bar.time)
        high, low, close, opening = (price + basis for price in (bar.high, bar.low, bar.close, bar.open))
        atr = self.atr.update(true_range(high, low, self.previous))
        self.previous = close
        if self.day != day:
            if self.rth is not None:
                h, l, c = self.rth
                self.prior_atr = self.daily_atr.update(true_range(h, l, self.prior_close))
                self.prior_trend = self.daily_ema.update(c)
                self.prior_close = c
            self.day, self.rth, self.opening = day, None, nan
            self.or_count, self.or_high, self.or_low = 0, -float("inf"), float("inf")
        if not (570 <= m < 960 and m % 5 == 0):
            return Decision(), atr
        if self.rth is not None:
            high_day, low_day = max(high, self.rth[0]), min(low, self.rth[1])
        else:
            high_day, low_day = high, low
        self.rth = high_day, low_day, close
        if m == 570:
            self.opening = opening
        if m < 570 + self.or_minutes:
            self.or_count += 1
            self.or_high, self.or_low = max(self.or_high, high), min(self.or_low, low)
            return Decision(), atr
        eligible = (
            m <= 625 and self.or_count == self.or_minutes // 5 and not early_close(day)
            and self.prior_atr > 0 and .12 <= (self.or_high - self.or_low) / self.prior_atr <= .70
            and high_day > low_day and abs(close - self.opening) / (high_day - low_day) >= self.min_efficiency
            and atr > 0
        )
        if eligible:
            gap = self.opening - self.prior_close
            side = (int(close > self.or_high and gap > 0 and self.prior_close > self.prior_trend)
                    - int(close < self.or_low and gap < 0 and self.prior_close < self.prior_trend))
            if side:
                return Decision(side, max(TICK, floor(atr * self.stop_atr_mult / TICK) * TICK)), atr
        return Decision(), atr


class FifteenMinuteSignals:
    def __init__(self):
        self.atr, self.slow_atr, self.ema = Average(14), Average(60), Average(240, ema=True)
        self.gains, self.losses = Average(2), Average(2)
        self.ema_lag, self.highs, self.compression = deque(maxlen=24), deque(maxlen=20), deque(maxlen=4)
        self.previous = self.day = None
        self.rth = None
        self.prior_close = nan
        self.history = deque(maxlen=14)

    def update(self, bar, basis):
        m, day = minute(bar.time), session(bar.time)
        regular = m % 15 == 0 and not early_close(day)
        high, low, close, opening = (price + basis for price in (bar.high, bar.low, bar.close, bar.open))
        previous = self.previous
        same_day = day == self.day
        if not same_day:
            if self.rth is not None:
                h, l, c, moves = self.rth
                if len(moves) == 26 and not early_close(self.day):
                    self.history.append((h - l, moves))
                self.prior_close = c
            self.day, self.rth, self.opening, self.raw_open = day, None, nan, nan
            self.volume = self.notional = self.rth_volume = self.rth_notional = 0.
        prior_raw = bar.open if previous is None or previous.contract != bar.contract else previous.close
        tr = true_range(bar.high, bar.low, prior_raw)
        atr, slow, ema = self.atr.update(tr), self.slow_atr.update(tr), self.ema.update(close)
        delta = close - self.previous_close if previous else nan
        gain, loss = self.gains.update(max(delta, 0)), self.losses.update(max(-delta, 0))
        rsi = 100 * gain / (gain + loss) if gain + loss > 0 else nan
        ibs = (close - low) / (high - low) if high > low else nan
        typical = (high + low + close) / 3
        self.volume += bar.volume
        self.notional += typical * bar.volume
        vwap = self.notional / self.volume if self.volume else nan
        deep = vwap - close >= .75 * atr and (rsi < 15 or ibs < .25)
        eligible = regular and .00035 <= atr / bar.close <= .00450 and atr > 0
        trending = len(self.ema_lag) == 24 and close > ema > self.ema_lag[0]
        pr15 = eligible and 570 <= m < 900 and trending
        squeeze = len(self.compression) == 4 and all(map(isfinite, self.compression)) and min(self.compression) < .85
        breakout = pr15 and squeeze and len(self.highs) == 20 and close > max(self.highs) and ibs >= .70
        pullback = (pr15 and same_day and self.deep and close > self.mid
                    and delta > .10 * self.previous_atr and close > opening and ibs >= .65)
        checkpoint = regular and m == 930
        momentum = self.momentum(bar, high, low, close, opening, typical, basis, eligible)
        self.ema_lag.append(ema)
        self.highs.append(high)
        self.compression.append(atr / slow if slow > 0 else nan)
        self.previous, self.previous_close, self.previous_atr = bar, close, atr
        self.deep, self.mid = deep, (high + low) / 2
        return {
            BREAKOUT: Decision(int(breakout), max(TICK, 2.50 * atr), exit_if_unprofitable=checkpoint, close=bar.close),
            PULLBACK: Decision(int(pullback), max(TICK, 1.55 * atr), exit_if_unprofitable=checkpoint, close=bar.close),
            MOMENTUM: Decision(*momentum, exit=checkpoint),
        }, atr

    def momentum(self, bar, high, low, close, opening, typical, basis, eligible):
        m = minute(bar.time)
        if not (570 <= m < 960 and m % 15 == 0):
            return 0, 0
        if m == 570:
            self.opening, self.raw_open = opening, bar.open
        if self.rth is None:
            h, l, moves = high, low, {}
        else:
            h, l, _, moves = self.rth
        moves[m] = abs(close - self.opening) / self.raw_open
        self.rth = max(high, h), min(low, l), close, moves
        self.rth_volume += bar.volume
        self.rth_notional += typical * bar.volume
        if not (eligible and 600 <= m + 15 <= 900 and (m + 15) % 30 == 0 and len(self.history) == 14):
            return 0, 0
        width = 1.30 * sum(moves[m] for _, moves in self.history) / 14
        distance = .12 * sum(day_range for day_range, _ in self.history) / 14
        vwap = self.rth_notional / self.rth_volume - basis if self.rth_volume else nan
        upper, lower = max(self.opening, self.prior_close) - basis, min(self.opening, self.prior_close) - basis
        side = (int(bar.close > upper * (1 + width) and bar.close > vwap)
                - int(bar.close < lower * (1 - width) and bar.close < vwap))
        return (side, max(TICK, distance)) if distance > 0 and side else (0, 0)


STOP_RULES = {
    MOMENTUM: (1.50, 0., 3.00, 1., None, 0.),
    BREAKOUT: (1.75, 0., 2.75, .75, 2.75, 1.75),
    PULLBACK: (1.25, 0., 2.25, .75, 1.90, 1.25),
    OPENING: (1., 0., 2., 1., OpeningHourEodRunner.trail_atr_mult, 2.),
}


class StagedStopManager:
    def __init__(self, engine, side, entry, risk):
        self.rules = STOP_RULES[engine]
        self.side, self.entry, self.risk = side, entry, risk
        self.extreme, self.stop = entry, entry - side * risk

    def on_bar(self, bar, atr):
        side = self.side
        if (side == 1 and bar.low <= self.stop) or (side == -1 and bar.high >= self.stop):
            return min(bar.open, self.stop) if side == 1 else max(bar.open, self.stop)
        tighten = max if side == 1 else min
        self.extreme = tighten(self.extreme, bar.high if side == 1 else bar.low)
        excursion = side * (self.extreme - self.entry) / self.risk
        stage1, lock1, stage2, lock2, trail, activation = self.rules
        if excursion >= stage2:
            self.stop = tighten(self.stop, self.entry + side * lock2 * self.risk)
        elif excursion >= stage1:
            self.stop = tighten(self.stop, self.entry + side * lock1 * self.risk)
        if trail is not None and excursion >= activation and atr > 0:
            self.stop = tighten(self.stop, self.extreme - side * trail * atr)
        return None


class SingleSlotArbiter:
    def __init__(self):
        self.owner = self.day = None
        self.filled = set()
        self.halted = False

    @staticmethod
    def cap(engine):
        return BREAKOUT if engine == PULLBACK else engine

    def select(self, day, m, requests):
        if day != self.day:
            self.day, self.filled, self.halted = day, set(), False
        if self.owner or day in ROLL_BLACKLIST or m >= 985:
            return None
        for engine in PRIORITY:
            if engine not in requests or not requests[engine].side or self.cap(engine) in self.filled:
                continue
            if (engine == OPENING and 570 <= m <= 630) or (engine != OPENING and not self.halted):
                return engine
        return None

    def fill(self, engine):
        self.owner = engine
        self.filled.add(self.cap(engine))

    def close(self, net):
        if self.owner != OPENING and net < 0:
            self.halted = True
        self.owner = None


@dataclass(frozen=True)
class Fill:
    contract: object
    quantity: int
    price: float
    engine: str
    reason: str


class Trial01:
    def __init__(self):
        self.arbiter = SingleSlotArbiter()
        self.opening, self.fifteen = OpeningHourEodRunner(), FifteenMinuteSignals()
        self.buckets = {5: Bucket(5), 15: Bucket(15)}
        self.atr = {5: nan, 15: nan}
        self.previous, self.stop, self.basis = None, None, 0.

    def on_bar(self, bar):
        day, m = session(bar.time), minute(bar.time)
        if day.weekday() >= 5 or not START <= day <= END or bar.time.hour == 17:
            return []
        previous = self.previous
        rolled = previous is not None and previous.contract != bar.contract
        fills = []

        def close(contract, price, reason):
            stop = self.stop
            fills.append(Fill(contract, -stop.side, price, self.arbiter.owner, reason))
            self.arbiter.close(stop.side * (price - stop.entry) * POINT_VALUE - ROUND_TRIP)
            self.stop = None

        if self.stop and (rolled or day != session(previous.time)):
            close(previous.contract, previous.close, "roll" if rolled else "session")
        requests = {}
        for tf, bucket in self.buckets.items():
            closed, fresh = bucket.push(bar)
            if not closed:
                continue
            if tf == 5:
                decision, self.atr[tf] = self.opening.update(closed, self.basis)
                orders = {OPENING: decision}
            else:
                orders, self.atr[tf] = self.fifteen.update(closed, self.basis)
            if fresh:
                requests.update(orders)
        if rolled:
            self.basis += previous.close - bar.open
        self.previous = bar
        if self.stop:
            decision = requests.get(self.arbiter.owner, Decision())
            if m >= 1000:
                close(bar.contract, bar.open, "16:40 ET flat")
            elif decision.exit or (decision.exit_if_unprofitable
                                   and self.stop.side * (decision.close - self.stop.entry) <= 0):
                close(bar.contract, bar.open, "engine exit")
        elif not rolled:
            engine = self.arbiter.select(day, m, requests)
            if engine:
                order = requests[engine]
                self.arbiter.fill(engine)
                self.stop = StagedStopManager(engine, order.side, bar.open, order.risk)
                fills.append(Fill(bar.contract, order.side, bar.open, engine, "entry"))
        if self.stop:
            touched = self.stop.on_bar(bar, self.atr[5 if self.arbiter.owner == OPENING else 15])
            if touched is not None:
                close(bar.contract, touched, "stop")
        return fills


class MnqFeeModel(FeeModel):
    @staticmethod
    def commission(quantity):
        return abs(quantity) * COMMISSION

    def get_order_fee(self, parameters):
        return OrderFee(CashAmount(self.commission(float(parameters.order.quantity)), "USD"))


class MnqSlippageModel:
    @staticmethod
    def points():
        return TICK

    def get_slippage_approximation(self, asset, order):
        return self.points()


class MinuteReplayFillModel(ImmediateFillModel):
    """Backtest-only: replay completed-bar OHLC, never trade this model live."""

    def __init__(self, algorithm):
        super().__init__()
        self.algorithm = algorithm

    def market_fill(self, asset, order):
        fill = self.algorithm._replay_fill
        if fill is None or asset.symbol != fill.contract or order.quantity != fill.quantity:
            raise RuntimeError("unexpected market order outside the Trial 01 replay")
        event = OrderEvent(order, self.algorithm.utc_time, OrderFee.ZERO)
        event.status = OrderStatus.FILLED
        event.fill_quantity = order.quantity
        event.fill_price = fill.price + fill.quantity * float(
            asset.slippage_model.get_slippage_approximation(asset, order)
        )
        return event


class ThreeEngineArbiter1mQC(QCAlgorithm):
    def initialize(self):
        if self.live_mode:
            raise RuntimeError("Trial 01 minute replay is backtest-only")
        self.set_time_zone("America/New_York")
        self.set_start_date(2020, 1, 1)
        self.set_end_date(2026, 11, 27)
        self.set_cash(10000)
        self.core = Trial01()
        self._replay_fill = None
        self.subscribed = set()
        mnq = getattr(Futures.Indices, "NASDAQ_100_E_MINI_MICRO", None)
        if mnq is None:
            mnq = Futures.Indices.MICRO_NASDAQ_100_E_MINI
        self.future = self.add_future(
            mnq, Resolution.MINUTE,
            fill_forward=False, extended_market_hours=True,
            data_mapping_mode=DataMappingMode.OPEN_INTEREST, data_normalization_mode=DataNormalizationMode.RAW,
        )

    def subscribe(self, symbol):
        if symbol is None or symbol == self.future.symbol or symbol in self.subscribed:
            return
        security = self.add_future_contract(
            symbol, Resolution.MINUTE, fill_forward=False, extended_market_hours=True)
        security.set_fee_model(MnqFeeModel())
        security.set_slippage_model(MnqSlippageModel())
        security.set_fill_model(MinuteReplayFillModel(self))
        self.subscribed.add(symbol)

    def on_data(self, data):
        symbol = self.future.mapped
        self.subscribe(symbol)
        if symbol not in self.subscribed or not data.bars.contains_key(symbol):
            return
        raw = data.bars[symbol]
        start = self.time - timedelta(minutes=1)
        bar = Bar(start, symbol, *(float(value) for value in (raw.open, raw.high, raw.low, raw.close, raw.volume)))
        for fill in self.core.on_bar(bar):
            self._replay_fill = fill
            try:
                ticket = self.market_order(fill.contract, fill.quantity, tag=f"{fill.engine}: {fill.reason}")
                if ticket.status != OrderStatus.FILLED:
                    raise RuntimeError(f"MNQ replay order {ticket.order_id} was not filled: {ticket.status}")
            finally:
                self._replay_fill = None

    def on_symbol_changed_events(self, events):
        if events.contains_key(self.future.symbol):
            # The actual raw bar, not the mapping event clock, drives the handoff.
            self.subscribe(events[self.future.symbol].new_symbol)
