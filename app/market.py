import asyncio
import json
import websockets
from typing import Dict, Set
from .db import settings
from .utils import now_ts

class MarketHub:
    def __init__(self):
        self.symbol = settings.BINANCE_SYMBOL.lower()  # e.g., ETHUSDT
        self.clients: Set[asyncio.Queue] = set()
        self.last: dict | None = None
        self.task: asyncio.Task | None = None

    async def start(self):
        if self.task and not self.task.done():
            return
        self.task = asyncio.create_task(self._run())

    async def _run(self):
        url = f"wss://stream.binance.com:9443/ws/{self.symbol}@bookTicker"
        while True:
            try:
                async with websockets.connect(url) as ws:
                    async for msg in ws:
                        data = json.loads(msg)
                        self.last = {
                            "symbol": self.symbol.upper(),
                            "bid": float(data["b"]),
                            "ask": float(data["a"]),
                            "bidQty": float(data["B"]),
                            "askQty": float(data["A"]),
                            "ts": now_ts(),
                        }
                        await self._broadcast(self.last)
            except Exception:
                await asyncio.sleep(2)

    async def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self.clients.add(q)
        if self.last:
            await self.safe_put(q, self.last)
        return q

    async def unsubscribe(self, q: asyncio.Queue):
        self.clients.discard(q)

    async def _broadcast(self, payload: dict):
        stale = []
        for q in list(self.clients):
            try:
                await self.safe_put(q, payload)
            except Exception:
                stale.append(q)
        for q in stale:
            await self.unsubscribe(q)

    async def safe_put(self, q: asyncio.Queue, payload: dict):
        if q.full():
            try:
                _ = q.get_nowait()
            except Exception:
                pass
        await q.put(payload)

market_hub = MarketHub()