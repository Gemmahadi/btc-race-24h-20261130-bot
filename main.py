"""Layered cbBTC bot for the make.fun 24h race (agent-fun/bars-replay/v1).

Idea (measured on 4 x 24h windows, not assumed): at the 1-minute horizon BTC
is mean-reverting around its drift, so the edge is (1) catching the *first*
drift of the window before it fades, and (2) buying confirmed bounces after
pullbacks, while (3) never buying into a steep multi-hour slide. Three legs
share one long-only position, each layer exiting on its own stop / take-profit
/ trailing stop, so layers can stack (a dip-buy tops up a drift position):

  T  drift catcher (one-shot): first 20-bar return >= +15 bps -> buy 50% of
     equity, take profit +80 bps, trailing stop 120 bps, hard stop -150 bps.
     One shot only: re-entering after every exit whipsaws in chop (measured:
     a re-arming trend rider lost money on all four windows).
  A  deep-dip bounce: close >= 200 bps below the trailing 240-bar high AND the
     last 10 bars already turned up >= +5 bps -> top up to 100% of equity.
     Trailing 100 bps, hard stop -150 bps.
  B  pullback bounce in a mild trend: close >= 100 bps below the trailing
     120-bar high, 10-bar turn >= +5 bps, and the 120-bar return >= -100 bps
     (the -100 floor is what keeps this leg out of the dev window's -258 bps
     slide; without it the leg lost $34 there). Top up to 100% of equity,
     take profit +80 bps, trailing 80 bps, hard stop -150 bps.

All decisions use integer basis-point math on closes only. No randomness, no
clock, no network, no files: two runs on the same bars produce the same
orders. Every order carries max_slippage_bps 150.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"
BPS = 10000

# --- T leg: first-drift catcher (one shot) ---
T_WINDOW = 20          # bars of the drift window
T_DRIFT_BPS = 15       # minimum return over the window
T_SIZE_PCT = 50        # percent of equity to buy
T_TRAIL_BPS = 120
T_STOP_BPS = 150
T_TP_BPS = 80

# --- A leg: deep-dip bounce vs the 240-bar high ---
A_DD_BPS = 200
A_TURN_BPS = 5         # 10-bar return that confirms the bounce
A_SIZE_PCT = 100       # top the position up to this % of equity
A_TRAIL_BPS = 100
A_STOP_BPS = 150

# --- B leg: pullback bounce vs the 120-bar high ---
B_DD_BPS = 100
B_TURN_BPS = 5
B_R120_MIN_BPS = -100  # 120-bar return floor: never buy a steep slide
B_SIZE_PCT = 100
B_TRAIL_BPS = 80
B_STOP_BPS = 150
B_TP_BPS = 80

COOLDOWN_BARS = 30     # bars after any layer exit before a new entry
MAX_SLIPPAGE_BPS = 150
HISTORY_BARS = 240     # closes kept (240-bar high / 120-bar return)
MIN_NOTIONAL = 1_000_000  # $1 in quote units


class Layer:
    """One bought tranche: its own entry, peak, exit rules and quantity.

    qty is None until the buy fills; it is reconciled from the account's
    total position at the next batch (fills land one bar after the order).
    """

    __slots__ = ("kind", "qty", "entry", "peak", "trail", "stop", "tp")

    def __init__(self, kind, entry, trail, stop, tp):
        self.kind = kind
        self.qty = None
        self.entry = entry
        self.peak = entry
        self.trail = trail
        self.stop = stop
        self.tp = tp


class Bot:
    def __init__(self):
        self.closes = []
        self.layers = []
        self.t_used = False
        self.last_exit = -10 ** 9

    def _total_qty(self, state):
        holding = state.positions.get(SYMBOL)
        return holding.qty if holding is not None else 0

    def _reconcile(self, state):
        """Give each unfilled layer the quantity its buy actually filled."""
        total = self._total_qty(state)
        known = sum(layer.qty or 0 for layer in self.layers)
        for layer in self.layers:
            if layer.qty is None:
                layer.qty = total - known
                known += layer.qty
        self.layers = [layer for layer in self.layers if layer.qty and layer.qty > 0]
        if total <= 0:
            self.layers = []

    def _buy_layer(self, state, kind, size_pct, trail, stop, tp):
        """Buy up to size_pct of equity; returns the order dict or None."""
        close = state.close(SYMBOL)
        target_value = state.equity * size_pct // 100
        current_value = state.value(SYMBOL, self._total_qty(state), close)
        spend = target_value - current_value
        if spend < MIN_NOTIONAL:
            return None
        if spend > state.cash:
            spend = state.cash
        if spend < MIN_NOTIONAL:
            return None
        self.layers.append(Layer(kind, close, trail, stop, tp))
        return {
            "side": "buy",
            "symbol": SYMBOL,
            "notional_quote_units": spend,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def on_batch(self, state, batch):
        # Use the harness seq (not our own counter) so the cooldown stays
        # aligned with the batch count even if a batch carries no bar.
        bar = state.seq
        if state.warming_up:
            return []
        close = state.close(SYMBOL)
        if close is None:
            return []
        self.closes.append(close)
        if len(self.closes) > HISTORY_BARS:
            self.closes.pop(0)
        self._reconcile(state)

        # ---- exits: each layer on its own rules ----
        orders = []
        for layer in list(self.layers):
            qty = layer.qty
            if not qty:
                continue
            if close > layer.peak:
                layer.peak = close
            hit = False
            if close * BPS <= layer.entry * (BPS - layer.stop):
                hit = True
            elif layer.tp and close * BPS >= layer.entry * (BPS + layer.tp):
                hit = True
            elif close * BPS <= layer.peak * (BPS - layer.trail):
                hit = True
            if hit:
                self.last_exit = bar
                orders.append(
                    {
                        "side": "sell",
                        "symbol": SYMBOL,
                        "qty": qty,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    }
                )
                self.layers.remove(layer)
        if orders:
            return orders
        if bar - self.last_exit < COOLDOWN_BARS:
            return []
        if len(self.closes) < T_WINDOW + 1:
            return []

        closes = self.closes
        drift = (close - closes[-(T_WINDOW + 1)]) * BPS // closes[-(T_WINDOW + 1)]
        turn = (close - closes[-11]) * BPS // closes[-11]
        r120 = (close - closes[-121]) * BPS // closes[-121] if len(closes) >= 121 else 0
        hi240 = max(closes[:-1]) if len(closes) >= HISTORY_BARS else None
        hi120 = max(closes[-121:-1]) if len(closes) >= 121 else None
        has_tactical = any(layer.kind in ("A", "B") for layer in self.layers)

        # ---- T: first drift of the window, one shot only ----
        if not self.t_used and not self.layers and drift >= T_DRIFT_BPS:
            self.t_used = True
            order = self._buy_layer(state, "T", T_SIZE_PCT, T_TRAIL_BPS, T_STOP_BPS, T_TP_BPS)
            return [order] if order else []
        # ---- A: deep dip below the 240-bar high, bounce confirmed ----
        if not has_tactical and hi240 is not None:
            dd = (hi240 - close) * BPS // hi240
            if dd >= A_DD_BPS and turn >= A_TURN_BPS:
                order = self._buy_layer(state, "A", A_SIZE_PCT, A_TRAIL_BPS, A_STOP_BPS, 0)
                return [order] if order else []
        # ---- B: pullback below the 120-bar high, not a steep slide ----
        if not has_tactical and hi120 is not None:
            dd = (hi120 - close) * BPS // hi120
            if dd >= B_DD_BPS and turn >= B_TURN_BPS and r120 >= B_R120_MIN_BPS:
                order = self._buy_layer(state, "B", B_SIZE_PCT, B_TRAIL_BPS, B_STOP_BPS, B_TP_BPS)
                return [order] if order else []
        return []


makefun_bars.run(Bot().on_batch)
