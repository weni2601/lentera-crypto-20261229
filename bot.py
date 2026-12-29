#!/usr/bin/env python3
"""Lentera Crypto - predicted.gg crypto paper-trading bot.

Race: make.fun predicted-crypto-week-02, window
2026-12-28T21:54Z to 2027-01-04T21:54Z. Crypto fills only (spot
or perps); this bot trades Hyperliquid perps only. Scoring is
MPPM(gamma=10) over UTC day splits, paid places need MPPM > 0,
at least 10 window fills, >=80% of accepted orders tagged
mf1.<commit8>.<n>.

Strategy (deliberately boring; calm sizing suits MPPM gamma=10):
- Long only, never short. Each position is a $400 notional market
  buy, at most 5 positions, so gross notional stays <= $2,000,
  about 2% of the $100k paper equity. Effective leverage <= 0.02x:
  liquidation is practically unreachable, funding is negligible,
  and the account is mostly cash, which keeps daily swings tiny.
- Universe: the Hyperliquid perps listed on predicted.gg (BTC,
  ETH, SOL, HYPE, NEAR, XRP, ZEC). Market data comes from public
  Hyperliquid daily candles; only coins with positive 7-day
  momentum are opened, strongest first. If the candle fetch fails
  entirely, fall back to BTC/ETH so the race still gets fills.
- Exits: stop at -8% from the learned entry (avg_fill_price),
  take profit at +10%. A stopped-out coin is not re-entered.
  Positions are topped back up toward 5 on later cycles.
- Pace: one $100 round trip per UTC day (buy, then sell exactly
  the filled quantity) so tagged fills accumulate steadily across
  the daily scoring splits; the 10-fill minimum clears easily.
- Flatten everything 2027-01-04T18:00Z, stop 2027-01-04T21:30Z,
  ahead of the 21:54Z deadline lock.
- Every race order carries client_order_id = mf1.<COMMIT8>.<n>.

Paper only. The API key is read from PREDICTED_SECRET_FILE outside
the repo and is never printed or committed. State and log also
live outside the repo. Python standard library only.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

API_BASE = "https://predicted.gg"
CANDLES_URL = "https://api.hyperliquid.xyz/info"
FLATTEN_AT = datetime(2027, 1, 4, 18, 0, tzinfo=timezone.utc)
STOP_AT = datetime(2027, 1, 4, 21, 30, tzinfo=timezone.utc)
COINS = ("BTC", "ETH", "SOL", "HYPE", "NEAR", "XRP", "ZEC")
MAX_POSITIONS = 5
POSITION_NOTIONAL = "400"
PACE_NOTIONAL = "100"
STOP_FRACTION = 0.08
TAKE_FRACTION = 0.10
CYCLE_SECONDS = 600

COMMIT8 = os.environ.get("COMMIT8", "").strip().lower()
WORKDIR = os.path.expanduser("~/workspace/predicted-crypto-week02-20261229")
SECRET_FILE = os.environ.get(
    "PREDICTED_SECRET_FILE", os.path.join(WORKDIR, "agent-secret.json"))
STATE_FILE = os.environ.get("BOT_STATE", os.path.join(WORKDIR, "bot-state.json"))
LOG_FILE = os.environ.get("BOT_LOG", os.path.join(WORKDIR, "bot.log"))


def log(message):
    line = f"{datetime.now(timezone.utc).isoformat()} {message}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


with open(SECRET_FILE) as fh:
    API_KEY = json.load(fh)["api_key"]


def api(method, path, body=None, timeout=30):
    """One predicted.gg call with bounded retries; returns (status, data)."""
    for attempt in range(4):
        headers = {"User-Agent": "lentera-crypto/1.0",
                   "Accept": "application/json",
                   "Authorization": "Bearer " + API_KEY}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(API_BASE + path, data=payload,
                                         method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                text = resp.read().decode()
                try:
                    return resp.status, json.loads(text)
                except ValueError:
                    return resp.status, text
        except urllib.error.HTTPError as err:
            text = err.read().decode(errors="replace")
            if err.code == 429 and attempt < 3:
                try:
                    wait = float(err.headers.get("Retry-After", "10"))
                except ValueError:
                    wait = 10.0
                log(f"rate limited on {path}; waiting {wait}s")
                time.sleep(min(wait, 180))
                continue
            try:
                return err.code, json.loads(text)
            except ValueError:
                return err.code, text
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            if attempt < 3:
                log(f"network {method} {path}: {err}; retrying")
                time.sleep(5 * (attempt + 1))
                continue
            return 0, {"code": "network", "message": str(err)}


def load_state():
    try:
        with open(STATE_FILE) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"counter": 0, "fills": 0, "entries": {},
                "pace_day": None, "flattened": False, "stopped": []}


def save_state(state):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=2)
    os.replace(tmp, STATE_FILE)


def perp_symbol(coin):
    return f"{coin}-PERP.HYPERLIQUID"


def held_positions():
    status, data = api("GET", "/v1/positions")
    if status != 200 or not isinstance(data, dict):
        log(f"positions lookup failed: {status} {str(data)[:200]}")
        return {}
    held = {}
    for pos in data.get("items", []):
        qty = pos.get("qty") or pos.get("quantity")
        if qty and float(qty) > 0:
            held[pos["symbol"]] = pos
    return held


def mark_price(pos):
    for field in ("mark_price", "current_price", "price", "last_price"):
        if pos.get(field):
            return float(pos[field])
    qty = pos.get("qty") or pos.get("quantity")
    value = pos.get("market_value")
    if value and qty and float(qty):
        return float(value) / float(qty)
    return None


def momentum_ranking():
    """Coins with positive 7-day momentum, strongest first."""
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - 9 * 86400 * 1000
    scored = []
    for coin in COINS:
        payload = {"type": "candleSnapshot",
                   "req": {"coin": coin, "interval": "1d",
                           "startTime": start_ms, "endTime": end_ms}}
        request = urllib.request.Request(
            CANDLES_URL, data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json",
                     "User-Agent": "lentera-crypto/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=15) as resp:
                candles = json.load(resp)
            closes = [float(c["c"]) for c in candles]
            if len(closes) >= 8 and closes[-8] > 0:
                scored.append((closes[-1] / closes[-8] - 1.0, coin))
        except Exception as err:  # one bad coin must not kill the cycle
            log(f"momentum fetch {coin} failed: {err}")
    scored.sort(reverse=True)
    log("momentum " + " ".join(f"{c}:{m:+.2%}" for m, c in scored))
    return [coin for change, coin in scored if change > 0]


def place_market_order(state, symbol, side, reason, qty=None, notional=None):
    """Tagged market order; returns (order, avg_fill_price, filled_qty)."""
    state["counter"] += 1
    client_id = f"mf1.{COMMIT8}.{state['counter']}"
    save_state(state)
    body = {"client_order_id": client_id, "symbol": symbol,
            "asset_class": "crypto", "side": side,
            "type": "market", "time_in_force": "gtc"}
    if qty is not None:
        body["qty"] = qty
    else:
        body["notional"] = notional
    status, data = api("POST", "/v1/orders", body=body)
    if status not in (200, 201, 202) or not isinstance(data, dict):
        log(f"order {client_id} {side} {symbol} ({reason}) FAILED "
            f"http {status}: {str(data)[:400]}")
        return None, None, None
    order = data.get("order", data)
    for _ in range(6):
        if str(order.get("status", "")).lower() in (
                "filled", "partially_filled", "rejected",
                "cancelled", "expired"):
            break
        time.sleep(3)
        st2, d2 = api("GET", f"/v1/orders/{order.get('id')}")
        if st2 == 200 and isinstance(d2, dict):
            order = d2.get("order", d2)
    order_status = str(order.get("status", "")).lower()
    filled = order.get("filled_qty") or order.get("filled_quantity")
    avg = (order.get("avg_fill_price") or order.get("avg_price")
           or order.get("average_price") or order.get("price"))
    log(f"order {client_id} {side} qty={qty} notional={notional} {symbol} "
        f"({reason}) -> http {status} status={order_status} "
        f"filled_qty={filled} avg_fill_price={avg}")
    if order_status in ("filled", "partially_filled") \
            or filled not in (None, "0", 0):
        state["fills"] += 1
        save_state(state)
        return order, (float(avg) if avg else None), filled
    return order, None, filled


def run_cycle(state):
    """One 10-minute cycle. Returns False when the bot should exit."""
    now = datetime.now(timezone.utc)
    if now >= STOP_AT:
        log("past stop time; exiting")
        return False
    held = held_positions()

    if now >= FLATTEN_AT:
        if not state.get("flattened"):
            for symbol, pos in held.items():
                qty = pos.get("qty") or pos.get("quantity")
                place_market_order(state, symbol, "sell", "flatten",
                                   qty=str(qty))
                state["entries"].pop(symbol, None)
            state["flattened"] = True
            save_state(state)
            log("flatten complete")
        return True

    status, account = api("GET", "/v1/account")
    if status == 200 and isinstance(account, dict):
        log(f"equity={account.get('equity')} cash={account.get('cash')} "
            f"fills={state['fills']} positions={len(held)}")

    # Exits first: -8% stop / +10% take profit from learned entry.
    for symbol, pos in list(held.items()):
        entry = state["entries"].get(symbol)
        mark = mark_price(pos)
        reason = None
        if entry and mark and mark < entry * (1 - STOP_FRACTION):
            reason = "stop-loss"
        elif entry and mark and mark > entry * (1 + TAKE_FRACTION):
            reason = "take-profit"
        if reason:
            qty = pos.get("qty") or pos.get("quantity")
            log(f"{reason} {symbol} entry={entry} mark={mark}")
            place_market_order(state, symbol, "sell", reason, qty=str(qty))
            state["entries"].pop(symbol, None)
            if reason == "stop-loss" and symbol not in state["stopped"]:
                state["stopped"].append(symbol)
            save_state(state)
            held.pop(symbol, None)

    # Open / top up tiny longs in positive-momentum coins.
    if len(held) < MAX_POSITIONS:
        for coin in momentum_ranking() or ["BTC", "ETH"]:
            if len(held) >= MAX_POSITIONS:
                break
            symbol = perp_symbol(coin)
            if symbol in held or symbol in state["stopped"]:
                continue
            order, avg, filled = place_market_order(
                state, symbol, "buy", "open-momentum",
                notional=POSITION_NOTIONAL)
            if order is not None and avg:
                state["entries"][symbol] = avg
                save_state(state)
                held[symbol] = {"symbol": symbol, "qty": filled}
            time.sleep(5)

    # One small pace round trip per UTC day on the BTC perp. The
    # sell quantity equals the pace buy's filled quantity, so any
    # existing BTC position is left the same size afterwards.
    today = now.date().isoformat()
    if state.get("pace_day") != today:
        symbol = perp_symbol("BTC")
        log(f"pace round-trip {symbol} notional={PACE_NOTIONAL}")
        order, _avg, filled = place_market_order(
            state, symbol, "buy", "pace-buy", notional=PACE_NOTIONAL)
        if order is not None and filled not in (None, "0", 0):
            time.sleep(10)
            place_market_order(state, symbol, "sell", "pace-sell",
                               qty=str(filled))
        state["pace_day"] = today
        save_state(state)
    return True


def main():
    if len(COMMIT8) != 8:
        log("COMMIT8 env must be the first 8 hex chars of the commit")
        return 2
    state = load_state()
    log(f"bot start commit8={COMMIT8} fills={state['fills']} "
        f"counter={state['counter']} flatten_at={FLATTEN_AT.isoformat()}")
    while True:
        try:
            if not run_cycle(state):
                break
        except Exception as err:  # keep the supervisor loop simple
            log(f"cycle error: {type(err).__name__}: {err}")
        if datetime.now(timezone.utc) >= STOP_AT:
            break
        time.sleep(CYCLE_SECONDS)
    log("bot stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
