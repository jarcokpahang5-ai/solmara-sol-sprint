"""Solmara SOL Sprint: a 6-hour Solana memecoin paper-trading bot.

Protocol: agent-fun/replay/v2 (pumpfun-replay/v2 harness). The grader runs this as
``python3 -P -s main.py`` with ``PYTHONHASHSEED=0``; the bot speaks newline-delimited
JSON on stdin/stdout through the vendored ``vendor/makefun_bot.py`` shim.

Strategy (early-momentum with tight exits), written from scratch for this
competition and calibrated on the kit's dev window:

* Watch every new pump.fun coin from its CreateEvent. A coin becomes a buy
  candidate once its curve holds enough real SOL that one order may spend at
  least MIN_BUY (real reserves >= 2 SOL): at that point the coin has shown
  real buying interest, and the round trip counts toward the 20-coin
  guardrail. No run-up requirement: dev data shows coins bought the moment
  they cross that reserve line, at whatever price, have a positive first-hit
  expectancy, while waiting for a big rise only buys local tops.
* Buy one fixed stake (STAKE) per coin, at most MAX_POSITIONS open at once, and
  never re-enter a coin already traded. Because one order may spend only 1%
  of the curve's real SOL, a first buy is often below STAKE, so the bot scales
  in: it tops a young position up toward STAKE as the curve grows, but only
  while the price is still near its trigger, never chasing a runaway coin.
* Exit discipline, all measured against the blended entry price (cost/tokens,
  fees included): sell half at TP1 (+50%) and the rest at TP2 (+100%), cut
  everything at STOP_LOSS (-20%), trail the peak once it is up 20% (sell at
  70% of the peak, so a runner is ridden until it turns), and time-exit stale
  coins that never moved after STALE_SLOTS. No shorts, no leverage, no
  martingale, no dip-buying: dip-buying tested negative on the dev window, so
  it is not used.

Everything here is deterministic: no clock, no environment, no unseeded random.
Prices are ratios of the curve's virtual reserves as the harness reports them,
so the same replay always yields the same orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script directory off sys.path)

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- sizing -----------------------------------------------------------------
STAKE_LAMPORTS = SOL // 5        # 0.20 SOL per coin
MIN_BUY_LAMPORTS = SOL // 50     # 0.02 SOL: smallest buy that counts as a round trip
MAX_POSITIONS = 5                # harness cap; also enforced by the harness

# --- entry ------------------------------------------------------------------
ENTRY_RISE_BPS = 0               # no run-up requirement: buy at the reserve line
ENTRY_WINDOW_SLOTS = 6000        # ... within 6000 slots of creation (~40 minutes)
MIN_TRADES = 3                   # ... with at least this many trades seen
BUY_SLIPPAGE_BPS = 1000          # 10%: a fast coin moves; reject worse fills
ACCUM_MAX_MULT = 1.30            # scale in only while the price is still early
                                 # in its move (below 1.30x the trigger price)

# --- exits (multiples of the entry price per token) --------------------------
TP1_MULT = 1.50                  # sell half at +50%
TP2_MULT = 2.00                  # sell the rest at +100%
STOP_MULT = 0.80                 # cut everything at -20%
TRAIL_PEAK_MULT = 1.20           # trailing stop arms once the peak is +20%
TRAIL_MULT = 0.70                # ... then sell if price falls to 70% of the peak
STALE_SLOTS = 1200               # ~8 minutes with no real move -> exit
STALE_MULT = 1.10                # ... unless it is already up at least +10%
SELL_SLIPPAGE_BPS = 2000         # 20%: when we exit, we want out

# --- per-mint bookkeeping ----------------------------------------------------
# candidates: mint -> [created_slot, creation_price, trades_seen]
candidates = {}
# held: mint -> [entry_price, peak_price, entry_slot, trigger_price]
held = {}
# mints already traded once (bought and fully exited, or bought and completed):
# never re-enter them, so each coin is one disciplined round trip at most.
done = set()
# trigger price of the buy that opened each position (first_price at decision).
buy_trigger = {}


def reset_state():
    """Clear all per-run bookkeeping (used by the offline simulator)."""
    candidates.clear()
    held.clear()
    done.clear()
    buy_trigger.clear()


def pending_buys(state):
    """Mints with a buy order decided but not yet reported back in a fill."""
    return {
        p.order["mint"]
        for p in state.pending.values()
        if p.order["side"] == "buy"
    }


def price_of(curve):
    """Current price in SOL per token unit, as a float ratio of virtual reserves."""
    if curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def sync_positions(state):
    """Reconcile our held book with the harness account.

    A position the harness reports but we have no entry price for is a fresh
    fill: record its entry price from cost/tokens (fees included, so the
    multiples below are measured against what we actually paid). The entry
    price is refreshed every batch: cost falls proportionally on a partial
    sell, so cost/tokens stays the blended entry price of what is still held,
    and it rises as we scale in at higher prices.
    """
    for mint, holding in state.positions.items():
        if holding.token_amount > 0 and holding.cost_lamports > 0:
            entry = holding.cost_lamports / holding.token_amount
            if mint not in held:
                held[mint] = [
                    entry,
                    entry,
                    state.slot,
                    False,
                    buy_trigger.get(mint, entry),
                ]
            else:
                held[mint][0] = entry
    for mint in list(held):
        if mint not in state.positions:
            # Position closed (sold out, completed, or flattened): never re-enter.
            done.add(mint)
            buy_trigger.pop(mint, None)
            del held[mint]

def on_batch(state, batch):
    sync_positions(state)
    orders = []
    slot = state.slot
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    slots_free = caps["max_open_positions"] - state.committed_position_count()

    # --- exits first: free a position slot before deciding new entries ------
    for mint in list(held):
        entry, peak, entry_slot, tp1_done, _trigger = held[mint]
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        price = price_of(curve)
        if price <= 0.0:
            continue
        if price > peak:
            held[mint][1] = price
            peak = price
        holding = state.positions.get(mint)
        if holding is None or holding.token_amount <= 0:
            continue
        tokens = holding.token_amount
        sell = 0
        if price <= entry * STOP_MULT:
            sell = tokens
        elif not tp1_done and price >= entry * TP1_MULT:
            sell = tokens // 2
            held[mint][3] = True
        elif tp1_done and price >= entry * TP2_MULT:
            sell = tokens
        elif peak >= entry * TRAIL_PEAK_MULT and price <= peak * TRAIL_MULT:
            sell = tokens
        elif slot - entry_slot > STALE_SLOTS and price < entry * STALE_MULT:
            sell = tokens
        if sell > 0:
            orders.append(
                {
                    "side": "sell",
                    "mint": mint,
                    "token_amount": sell,
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                }
            )

    # --- scale in: top up a young position while it is still early ---------
    # A first buy is often capped tiny (1% of the curve's real SOL), so add to
    # it as the curve grows, but only while the price is still near the
    # trigger: never chase a coin that has already run away.
    buying = pending_buys(state)
    for mint in list(held):
        if len(orders) >= caps["max_orders_per_batch"]:
            break
        if mint in buying:
            continue
        entry, peak, entry_slot, tp1_done, trigger = held[mint]
        holding = state.positions.get(mint)
        if holding is None or holding.cost_lamports >= STAKE_LAMPORTS:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        price = price_of(curve)
        if price < trigger or price >= trigger * ACCUM_MAX_MULT:
            continue
        cap = state.max_buy_lamports(mint)
        amount = min(cap, STAKE_LAMPORTS - holding.cost_lamports)
        if amount < MIN_BUY_LAMPORTS or free < amount + tx:
            continue
        orders.append(
            {
                "side": "buy",
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            }
        )
        buying.add(mint)
        free -= amount + tx

    # --- track new coins and watch candidates --------------------------------
    for event in batch["events"]:
        mint = event["mint"]
        kind = event["event"]
        if kind == "CreateEvent":
            curve = state.curves.get(mint)
            if curve is not None and mint not in done and mint not in held:
                candidates[mint] = [slot, price_of(curve), 0]
        elif kind == "TradeEvent":
            cand = candidates.get(mint)
            if cand is not None:
                cand[2] += 1

    # --- entries: candidates in first-seen order, cheapest checks first -----
    if slots_free > 0 and len(orders) < caps["max_orders_per_batch"]:
        for mint in list(candidates):
            if slots_free <= 0 or len(orders) >= caps["max_orders_per_batch"]:
                break
            created_slot, first_price, trades = candidates[mint]
            if slot - created_slot > ENTRY_WINDOW_SLOTS:
                del candidates[mint]
                continue
            if mint in held or mint in buying or mint in done:
                del candidates[mint]
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete or trades < MIN_TRADES:
                continue
            cap = state.max_buy_lamports(mint)
            if cap < MIN_BUY_LAMPORTS:
                continue
            price = price_of(curve)
            if first_price <= 0.0 or price < first_price * (1.0 + ENTRY_RISE_BPS / 10000.0):
                continue
            amount = min(cap, STAKE_LAMPORTS)
            if amount < MIN_BUY_LAMPORTS or free < amount + tx:
                continue
            orders.append(
                {
                    "side": "buy",
                    "mint": mint,
                    "quote_lamports": amount,
                    "max_slippage_bps": BUY_SLIPPAGE_BPS,
                }
            )
            buy_trigger[mint] = first_price
            buying.add(mint)
            del candidates[mint]
            free -= amount + tx
            slots_free -= 1

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
