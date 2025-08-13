import asyncio
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from typing import Dict, Any
from .db import db, settings, create_indexes
from .engine import MatchingEngine
from .models import PlaceOrderRequest, CancelRequest, DepositRequest
from .market import market_hub
from .auth import verify_signature
from .utils import now_ts
import orjson

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.ALLOWED_ORIGINS.split(",")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

engine = MatchingEngine()

@app.on_event("startup")
async def startup():
    await create_indexes()
    await market_hub.start()

def symbol_assets(symbol: str) -> tuple[str, str]:
    s = symbol.upper()
    # This could be dynamic; for now we parse simple "ETHUSDT"
    if len(s) < 6:
        raise HTTPException(400, "Invalid symbol")
    # naive split: last 4 as quote if endswith USDT/USDC/BUSD
    if s.endswith("USDT") or s.endswith("USDC") or s.endswith("BUSD"):
        return s[:-4], s[-4:]
    if s.endswith("USD"):
        return s[:-3], s[-3:]
    # fallback: first 3 as base, rest quote
    return s[:3], s[3:]

async def get_balance(user: str, asset: str) -> Dict[str, float]:
    doc = await db.balances.find_one({"user_address": user.lower(), "asset": asset.upper()})
    if not doc:
        return {"free": 0.0, "locked": 0.0}
    return {"free": float(doc["free"]), "locked": float(doc["locked"])}

async def set_balance(user: str, asset: str, free: float, locked: float):
    await db.balances.update_one(
        {"user_address": user.lower(), "asset": asset.upper()},
        {"$set": {"free": float(free), "locked": float(locked)}},
        upsert=True
    )

async def adjust_balance(user: str, asset: str, d_free: float = 0.0, d_locked: float = 0.0):
    bal = await get_balance(user, asset)
    free = bal["free"] + d_free
    locked = bal["locked"] + d_locked
    if free < -1e-12 or locked < -1e-12:
        raise HTTPException(400, "Insufficient balance")
    await set_balance(user, asset, max(0.0, free), max(0.0, locked))

@app.get("/health")
async def health():
    return {"ok": True, "ts": now_ts()}

@app.get("/orderbook")
async def get_orderbook(symbol: str):
    ob = engine.get_book(symbol)
    async with ob.lock:
        snap = ob.snapshot()
    return snap

@app.get("/trades")
async def get_trades(symbol: str, limit: int = 100):
    ob = engine.get_book(symbol)
    async with ob.lock:
        items = list(ob.trades)[:limit]
    return [t.__dict__ for t in items]

@app.get("/balances/{address}")
async def balances(address: str):
    docs = db.balances.find({"user_address": address.lower()})
    out = []
    async for d in docs:
        out.append({"asset": d["asset"], "free": d["free"], "locked": d["locked"]})
    return {"user_address": address, "balances": out}

@app.post("/balances/deposit")
async def deposit(req: DepositRequest):
    if not verify_signature(req.message, req.signature, req.user_address):
        raise HTTPException(401, "Invalid signature")
    if f"Deposit {req.amount} {req.asset}".lower() not in req.message.lower():
        raise HTTPException(400, "Invalid message format")
    await adjust_balance(req.user_address, req.asset, d_free=req.amount)
    return {"ok": True}

@app.post("/orders")
async def place_order(req: PlaceOrderRequest):
    symbol = req.symbol.upper()
    base, quote = symbol_assets(symbol)
    # Balance checks and locks
    if req.type == "limit":
        if req.side == "buy":
            if not req.price:
                raise HTTPException(400, "Price required for limit buy")
            cost = req.price * req.quantity
            bal = await get_balance(req.user_address, quote)
            if bal["free"] + 1e-12 < cost:
                raise HTTPException(400, "Insufficient quote")
            await adjust_balance(req.user_address, quote, d_free=-cost, d_locked=+cost)
        else:
            bal = await get_balance(req.user_address, base)
            if bal["free"] + 1e-12 < req.quantity:
                raise HTTPException(400, "Insufficient base")
            await adjust_balance(req.user_address, base, d_free=-req.quantity, d_locked=+req.quantity)

    # Match
    order, trades = await engine.place_order(symbol, req.side, req.type, req.quantity, req.price, req.user_address)

    # Apply balance changes for trades
    for t in trades:
        # amounts
        base_amt = t.quantity
        quote_amt = t.quantity * t.price
        # update buyer
        await adjust_balance(t.buy_address, base, d_free=+base_amt)
        if order.type == "limit" and order.side == "buy" and t.buy_address.lower() == req.user_address.lower():
            # reduce locked quote
            await adjust_balance(t.buy_address, quote, d_locked=-quote_amt)
        else:
            # for market buy or if taker is not this request (edge), just reduce free quote
            await adjust_balance(t.buy_address, quote, d_free=-quote_amt)
        # update seller
        await adjust_balance(t.sell_address, quote, d_free=+quote_amt)
        if order.type == "limit" and order.side == "sell" and t.sell_address.lower() == req.user_address.lower():
            await adjust_balance(t.sell_address, base, d_locked=-base_amt)
        else:
            await adjust_balance(t.sell_address, base, d_free=-base_amt)

        # persist trade
        await db.trades.insert_one(t.__dict__)

    # For limit orders: refund unused locked if order filled at better price or after fills
    if req.type == "limit":
        if req.side == "buy":
            # remaining locked equals original lock - sum(filled costs)
            # We computed per trade; any leftover locked after final status should be unlocked if order is filled or cancelled.
            if order.status in ("filled", "cancelled"):
                bal = await get_balance(req.user_address, quote)
                # Any residual locked due to better price? Aggregate trade cost:
                cost_used = sum(t.quantity * t.price for t in trades if t.buy_address.lower() == req.user_address.lower())
                originally_locked = req.price * req.quantity
                refund = max(0.0, originally_locked - cost_used)
                if refund > 0:
                    await adjust_balance(req.user_address, quote, d_locked=-refund, d_free=+refund)
        else:
            if order.status in ("filled", "cancelled"):
                # For seller, if fully filled, all locked consumed; if cancelled, unlock remainder.
                remaining = order.remaining
                if remaining > 1e-12:
                    await adjust_balance(req.user_address, base, d_locked=-remaining, d_free=+remaining)

    # Persist order
    await db.orders.insert_one(order.__dict__)

    # Broadcast orderbook snapshot update (simple approach)
    ob = engine.get_book(symbol)
    async with ob.lock:
        snap = ob.snapshot()
    # You can push via a WS hub if desired; here we return the snapshot
    return {"order": order.__dict__, "trades": [t.__dict__ for t in trades], "orderbook": snap}

@app.post("/orders/cancel")
async def cancel(req: CancelRequest, symbol: str):
    ok = await engine.cancel_order(symbol, req.order_id, req.user_address)
    if not ok:
        raise HTTPException(400, "Cannot cancel order")
    # unlock balances
    symbol = symbol.upper()
    base, quote = symbol_assets(symbol)
    doc = await db.orders.find_one({"id": req.order_id})
    if doc and doc["status"] == "open":
        # mark cancelled for record
        await db.orders.update_one({"id": req.order_id}, {"$set": {"status": "cancelled"}})
    if doc:
        side = doc["side"]
        if side == "buy":
            price = doc["price"]
            rem = doc["remaining"]
            await adjust_balance(req.user_address, quote, d_locked=-(price*rem), d_free=+(price*rem))
        else:
            rem = doc["remaining"]
            await adjust_balance(req.user_address, base, d_locked=-rem, d_free=+rem)
    return {"ok": True}

@app.websocket("/ws/market")
async def ws_market(ws: WebSocket):
    await ws.accept()
    q = await market_hub.subscribe()
    try:
        while True:
            data = await q.get()
            await ws.send_bytes(orjson.dumps({"type": "ticker", "data": data}))
    except WebSocketDisconnect:
        await market_hub.unsubscribe(q)

@app.websocket("/ws/orderbook")
async def ws_orderbook(ws: WebSocket, symbol: str):
    await ws.accept()
    ob = engine.get_book(symbol)
    try:
        while True:
            # simple periodic push: 250ms
            await asyncio.sleep(0.25)
            async with ob.lock:
                snap = ob.snapshot()
            await ws.send_bytes(orjson.dumps({"type": "orderbook", "data": snap}))
    except WebSocketDisconnect:
        return