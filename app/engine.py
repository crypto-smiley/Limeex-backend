from __future__ import annotations
from dataclasses import dataclass, field
from collections import deque
import heapq
from typing import Dict, Deque, List, Tuple, Optional
from .models import Order, Trade
from .utils import now_ts, next_seq
import uuid
import asyncio

@dataclass
class PriceLevel:
    orders: Deque[Order] = field(default_factory=deque)
    total_qty: float = 0.0

    def add(self, order: Order):
        self.orders.append(order)
        self.total_qty += order.remaining

    def pop_front(self) -> Order:
        o = self.orders.popleft()
        self.total_qty -= o.remaining
        return o

    def remove_front_if_empty(self):
        while self.orders and self.orders[0].remaining <= 1e-12:
            self.orders.popleft()
        self.total_qty = sum(o.remaining for o in self.orders)

class OrderBook:
    def __init__(self, symbol: str):
        self.symbol = symbol
        self.bids_heap: List[float] = []  # max-heap via negative prices
        self.asks_heap: List[float] = []  # min-heap
        self.bid_levels: Dict[float, PriceLevel] = {}
        self.ask_levels: Dict[float, PriceLevel] = {}
        self.open_orders: Dict[str, Order] = {}
        self.trades: Deque[Trade] = deque(maxlen=1000)
        self.lock = asyncio.Lock()

    def _push_price(self, price: float, side: str):
        if side == "buy":
            heapq.heappush(self.bids_heap, -price)
        else:
            heapq.heappush(self.asks_heap, price)

    def _peek_best(self, side: str) -> Optional[float]:
        if side == "buy":
            return -self.bids_heap[0] if self.bids_heap else None
        return self.asks_heap[0] if self.asks_heap else None

    def _pop_best(self, side: str) -> Optional[float]:
        if side == "buy":
            return -heapq.heappop(self.bids_heap) if self.bids_heap else None
        return heapq.heappop(self.asks_heap) if self.asks_heap else None

    def _level(self, price: float, side: str) -> PriceLevel:
        if side == "buy":
            if price not in self.bid_levels:
                self.bid_levels[price] = PriceLevel()
                self._push_price(price, "buy")
            return self.bid_levels[price]
        else:
            if price not in self.ask_levels:
                self.ask_levels[price] = PriceLevel()
                self._push_price(price, "sell")
            return self.ask_levels[price]

    def _best_level(self, side: str) -> Optional[Tuple[float, PriceLevel]]:
        price = self._peek_best(side)
        if price is None:
            return None
        level = self.bid_levels.get(price) if side == "buy" else self.ask_levels.get(price)
        if not level or len(level.orders) == 0 or level.total_qty <= 1e-12:
            # clear empty levels
            self._pop_best(side)
            if side == "buy":
                self.bid_levels.pop(price, None)
            else:
                self.ask_levels.pop(price, None)
            return self._best_level(side)
        return price, level

    def _record_trade(self, price: float, qty: float, buy: Order, sell: Order) -> Trade:
        t = Trade(
            id=str(uuid.uuid4()),
            symbol=self.symbol,
            price=price,
            quantity=qty,
            buy_order_id=buy.id,
            sell_order_id=sell.id,
            buy_address=buy.user_address,
            sell_address=sell.user_address,
            ts=now_ts(),
        )
        self.trades.appendleft(t)
        return t

    def snapshot(self, depth: int = 10):
        bids = []
        asks = []
        # Gather bids
        for p in sorted(self.bid_levels.keys(), reverse=True)[:depth]:
            level = self.bid_levels[p]
            bids.append({"price": p, "quantity": round(level.total_qty, 8)})
        # Gather asks
        for p in sorted(self.ask_levels.keys())[:depth]:
            level = self.ask_levels[p]
            asks.append({"price": p, "quantity": round(level.total_qty, 8)})
        return {"symbol": self.symbol, "bids": bids, "asks": asks, "ts": now_ts()}

class MatchingEngine:
    def __init__(self):
        self.books: Dict[str, OrderBook] = {}

    def get_book(self, symbol: str) -> OrderBook:
        sym = symbol.upper()
        if sym not in self.books:
            self.books[sym] = OrderBook(sym)
        return self.books[sym]

    async def place_order(self, symbol: str, side: str, type_: str, qty: float, price: float | None, user_address: str) -> Tuple[Order, List[Trade]]:
        ob = self.get_book(symbol)
        async with ob.lock:
            order = Order(
                id=str(uuid.uuid4()),
                symbol=ob.symbol,
                side=side, type=type_,
                price=price, quantity=qty, remaining=qty,
                user_address=user_address, status="open", ts=now_ts(), seq=next_seq()
            )
            trades: List[Trade] = []
            if type_ == "market":
                trades += self._match_market(ob, order)
                if order.remaining > 1e-12:
                    order.status = "cancelled"
                else:
                    order.status = "filled"
            else:
                # limit
                if side == "buy":
                    trades += self._match_against(ob, order, opposite="sell")
                    if order.remaining > 1e-12:
                        # add to book
                        level = ob._level(order.price, "buy")
                        level.add(order)
                        ob.open_orders[order.id] = order
                        order.status = "open"
                    else:
                        order.status = "filled"
                else:
                    trades += self._match_against(ob, order, opposite="buy")
                    if order.remaining > 1e-12:
                        level = ob._level(order.price, "sell")
                        level.add(order)
                        ob.open_orders[order.id] = order
                        order.status = "open"
                    else:
                        order.status = "filled"
            return order, trades

    def _match_market(self, ob: OrderBook, taker: Order) -> List[Trade]:
        trades: List[Trade] = []
        if taker.side == "buy":
            trades += self._consume_side(ob, taker, from_side="sell")
        else:
            trades += self._consume_side(ob, taker, from_side="buy")
        return trades

    def _match_against(self, ob: OrderBook, taker: Order, opposite: str) -> List[Trade]:
        trades: List[Trade] = []
        # For a buy limit, match against asks <= price
        # For a sell limit, match against bids >= price
        if taker.side == "buy":
            def crossable(best_ask: float): return taker.price is not None and best_ask <= taker.price + 1e-12
            trades += self._consume_side(ob, taker, from_side="sell", cross_checker=crossable)
        else:
            def crossable(best_bid: float): return taker.price is not None and best_bid >= taker.price - 1e-12
            trades += self._consume_side(ob, taker, from_side="buy", cross_checker=crossable)
        return trades

    def _consume_side(self, ob: OrderBook, taker: Order, from_side: str, cross_checker=None) -> List[Trade]:
        trades: List[Trade] = []
        while taker.remaining > 1e-12:
            best = ob._best_level(from_side)
            if not best:
                break
            best_price, level = best
            if cross_checker and not cross_checker(best_price):
                break
            # FIFO at price level
            # Be careful with while loops; level may change
            if not level.orders:
                continue
            maker = level.orders[0]
            match_qty = min(taker.remaining, maker.remaining)
            maker.remaining -= match_qty
            taker.remaining -= match_qty
            trade = ob._record_trade(best_price, match_qty, buy=taker if taker.side=="buy" else maker, sell=maker if taker.side=="sell" else taker)
            trades.append(trade)
            # Clean up maker if filled
            if maker.remaining <= 1e-12:
                level.orders.popleft()
                ob.open_orders.pop(maker.id, None)
            level.remove_front_if_empty()
        return trades

    async def cancel_order(self, symbol: str, order_id: str, user_address: str) -> bool:
        ob = self.get_book(symbol)
        async with ob.lock:
            order = ob.open_orders.get(order_id)
            if not order or order.user_address.lower() != user_address.lower():
                return False
            # remove from price level queue
            levels = ob.bid_levels if order.side == "buy" else ob.ask_levels
            level = levels.get(order.price, None)
            if not level:
                ob.open_orders.pop(order_id, None)
                return False
            # rebuild queue without this order
            new_q = deque([o for o in level.orders if o.id != order_id])
            level.orders = new_q
            level.total_qty = sum(o.remaining for o in new_q)
            ob.open_orders.pop(order_id, None)
            return True