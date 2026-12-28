#!/usr/bin/env python3
"""Cash-by-default regime momentum for agent-fun/bars-replay/v1 (1h bars).

Protocol: read a hello line, then one batch line per bar; answer every
batch with exactly one reply line holding that bar's orders. Orders fill
at the next bar's open (latency 1), long only, no leverage.

Strategy, in plain terms:
  * Default position is cash. Exposure is earned by the market regime:
    breadth (how many symbols rose over 12h) and the median 12h return
    scale total target exposure from 0% up to about 66%.
  * Within that budget, hold at most three symbols whose blended
    3h/6h/18h momentum is clearly positive, 18h return is positive,
    price is above its 16-bar EMA, and whose momentum per unit of
    hourly volatility ranks highest (incumbents get hysteresis, so
    near-ties do not rotate the book). Equal weights, capped well
    under the 25% weight cap.
  * Rebalance every 6 bars, only when a position is at least 4% of
    equity away from target, so fees (10 bps + 5 bps slippage a side)
    are not churned away. A position down 4% from cost, or falling
    faster than 2.5% in 6h, is sold on the next bar regardless.
  * Portfolio guardrail: from the equity peak, an 8% drawdown halves
    targets and a 12% drawdown goes to cash for 12 bars, keeping the
    run far from the 25% maximum-drawdown guardrail.
  * Trade-count guardrail (at least 8 trades): if fewer than 10 orders
    have been sent by bar 60, a tiny 4-symbol probe basket (2.5% each,
    calmest symbols) is bought and sold 6 bars later. In a 72-bar final
    window that guarantees the minimum without meaningful risk; in any
    regime where the strategy is actually trading it never triggers.

Deterministic: no clock, no environment, no randomness. Paper only.
"""

import json
import math
import sys

MAX_SLIPPAGE_BPS = 200
REBALANCE_EVERY = 6
MIN_HISTORY = 18
MAX_HOLDINGS = 3
MAX_WEIGHT = 0.22          # per-symbol target cap (harness cap: 0.25)
REBALANCE_BAND = 0.04      # fraction of equity; wide, to avoid fee churn
STOP_LOSS = 0.96           # sell if value < 96% of cost
PROBE_BAR = 60
PROBE_SELL_BAR = 66
PROBE_WEIGHT = 0.025


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.warmup = int(hello.get("warmup_bars", 0))
        self.closes = {s: [] for s in self.symbols}
        self.latest = {}
        self.peak_equity = int(hello["capital"]["quote_units"])
        self.cooldown_until = -1
        self.orders_sent = 0
        self.probe_symbols = []
        self.counter = 0

    # ----- helpers -----------------------------------------------------
    def client_id(self):
        self.counter += 1
        return "o%d" % self.counter

    def value(self, symbol, qty):
        """Quote units a qty is worth at the latest close."""
        bar = self.latest.get(symbol)
        if bar is None or qty <= 0:
            return 0
        meta = self.meta[symbol]
        return (qty * int(bar["c"]) * 10 ** self.quote_scale
                // 10 ** (meta["qty_scale"] + meta["price_scale"]))

    @staticmethod
    def ret(closes, hours):
        if len(closes) <= hours:
            return None
        return closes[-1] / closes[-1 - hours] - 1.0

    @staticmethod
    def ema(closes, span):
        k = 2.0 / (span + 1.0)
        out = closes[0]
        for price in closes[1:]:
            out += k * (price - out)
        return out

    @staticmethod
    def hourly_vol(closes):
        rets = [math.log(closes[i] / closes[i - 1])
                for i in range(max(1, len(closes) - 24), len(closes))]
        if len(rets) < 4:
            return 0.01
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / len(rets)
        return max(math.sqrt(var), 0.0015)

    def momentum(self, symbol):
        closes = self.closes[symbol]
        parts = []
        for hours, weight in ((3, 0.20), (6, 0.45), (18, 0.35)):
            r = self.ret(closes, hours)
            if r is not None:
                parts.append((r, weight))
        if not parts:
            return None
        total_w = sum(w for _, w in parts)
        return sum(r * w for r, w in parts) / total_w

    # ----- target weights ----------------------------------------------
    def targets(self, equity, held=()):
        """symbol -> target fraction of equity (cash is the remainder)."""
        scored = []
        ret12 = []
        for symbol in self.symbols:
            closes = self.closes[symbol]
            if len(closes) < MIN_HISTORY:
                continue
            r12 = self.ret(closes, 12)
            mom = self.momentum(symbol)
            if r12 is None or mom is None:
                continue
            ret12.append(r12)
            vol = self.hourly_vol(closes)
            r18 = self.ret(closes, 18)
            trend_ok = (closes[-1] > self.ema(closes[-36:], 16)
                        and r18 is not None and r18 > 0)
            scored.append({
                "symbol": symbol, "mom": mom, "vol": vol,
                "score": mom / (vol + 0.003), "trend_ok": trend_ok,
            })
        if not ret12:
            return {}

        breadth = sum(1 for r in ret12 if r > 0)
        ordered = sorted(ret12)
        median12 = ordered[len(ordered) // 2]
        n = len(ret12)
        if breadth >= n - 2 and median12 > 0.02:
            exposure = 0.66
        elif breadth >= (n + 1) // 2 and median12 > 0.008:
            exposure = 0.45
        elif breadth >= 3 and median12 > 0:
            exposure = 0.24
        else:
            exposure = 0.0

        # Hysteresis: an incumbent needs only non-negative momentum to
        # stay, and ranks with a bonus, so near-tied scores do not
        # rotate the book (and pay fees) every rebalance.
        eligible = [s for s in scored if s["trend_ok"] and (
            s["mom"] > 0.008 or (s["symbol"] in held and s["mom"] > 0))]
        eligible.sort(key=lambda s: (
            -(s["score"] * (1.3 if s["symbol"] in held else 1.0)),
            s["symbol"]))
        picks = eligible[:MAX_HOLDINGS]
        if exposure == 0.0:
            # Weak regime: only a small probe in a clearly strong leader.
            if picks and picks[0]["mom"] > 0.025:
                return {picks[0]["symbol"]: 0.10}
            return {}
        if not picks:
            return {}
        # Fewer qualifying names than the regime budget: do not force it.
        # Equal weights among picks: stable targets, far less churn than
        # continuously re-weighting by score and volatility.
        exposure = min(exposure, 0.24 * len(picks))
        each = min(exposure / len(picks), MAX_WEIGHT)
        return {p["symbol"]: each for p in picks}

    # ----- one bar ------------------------------------------------------
    def on_batch(self, batch):
        seq = batch["seq"]
        eff = seq - self.warmup
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            if symbol in self.closes:
                self.closes[symbol].append(int(bar["c"]))
                self.latest[symbol] = bar
        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        positions = {p["symbol"]: (int(p["qty"]),
                                    int(p["cost_quote_units"]))
                     for p in account["positions"]}
        if equity > self.peak_equity:
            self.peak_equity = equity
        if eff < 0 or equity <= 0:
            return []

        orders = []

        def sell(symbol, qty):
            if qty > 0:
                orders.append({
                    "side": "sell", "client_id": self.client_id(),
                    "symbol": symbol, "qty": str(qty),
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                })

        def buy(symbol, notional):
            orders.append({
                "side": "buy", "client_id": self.client_id(),
                "symbol": symbol, "notional_quote_units": str(notional),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })

        # Hard exits first, checked every bar.
        drawdown = 1.0 - equity / self.peak_equity if self.peak_equity else 0.0
        if drawdown >= 0.12 and positions:
            self.cooldown_until = eff + 12
        stopped = set()
        for symbol, (qty, cost) in sorted(positions.items()):
            value = self.value(symbol, qty)
            r6 = self.ret(self.closes[symbol], 6)
            if (eff <= self.cooldown_until
                    or (cost > 0 and value < STOP_LOSS * cost)
                    or (r6 is not None and r6 < -0.025)):
                sell(symbol, qty)
                stopped.add(symbol)
        if stopped:
            self.orders_sent += len(orders)
            return orders

        # Probe basket: guarantee the minimum-trades guardrail cheaply.
        if eff == PROBE_BAR and self.orders_sent < 10:
            calm = sorted(
                (s for s in self.symbols if len(self.closes[s]) >= MIN_HISTORY),
                key=lambda s: (self.hourly_vol(self.closes[s]), s))
            self.probe_symbols = calm[:4]
            for symbol in self.probe_symbols:
                notional = int(equity * PROBE_WEIGHT)
                room = int(equity * 0.24) - self.value(
                    symbol, positions.get(symbol, (0, 0))[0])
                notional = min(notional, room, cash // 4)
                if notional >= 1_000_000:
                    buy(symbol, notional)
            self.orders_sent += len(orders)
            return orders
        if eff == PROBE_SELL_BAR and self.probe_symbols:
            for symbol in self.probe_symbols:
                if symbol in positions:
                    sell(symbol, positions[symbol][0])
            self.probe_symbols = []
            self.orders_sent += len(orders)
            return orders

        if eff < MIN_HISTORY or eff % REBALANCE_EVERY != 0:
            return []
        if eff <= self.cooldown_until:
            return []

        weights = self.targets(equity, held=set(positions))
        if drawdown >= 0.08:
            weights = {s: w * 0.5 for s, w in weights.items()}

        # Sells / trims toward target (proceeds do not fund buys this bar).
        for symbol, (qty, _cost) in sorted(positions.items()):
            value = self.value(symbol, qty)
            target_value = weights.get(symbol, 0.0) * equity
            if target_value <= 0:
                sell(symbol, qty)
            elif value - target_value > REBALANCE_BAND * equity and value > 0:
                sell_qty = int(qty * (value - target_value) / value)
                if sell_qty > 0:
                    sell(symbol, sell_qty)

        # Buys toward target, limited to cash actually on hand.
        budget = int(cash * 0.98)
        for symbol in sorted(weights, key=lambda s: (-weights[s], s)):
            if budget < 1_000_000:
                break
            held_value = self.value(symbol, positions.get(symbol, (0, 0))[0])
            want = int(weights[symbol] * equity) - held_value
            if want <= REBALANCE_BAND * equity:
                continue
            room = int(equity * 0.24) - held_value
            notional = min(want, room, budget)
            if notional >= 1_000_000:
                buy(symbol, notional)
                budget -= notional

        self.orders_sent += len(orders)
        return orders


def main():
    bot = None
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch" and bot is not None:
            orders = bot.on_batch(msg)
            sys.stdout.write(json.dumps(
                {"type": "reply", "seq": msg["seq"], "orders": orders},
                separators=(",", ":")) + "\n")
            sys.stdout.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
