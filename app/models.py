from __future__ import annotations
from typing import Optional, Literal, List, Dict
from pydantic import BaseModel, Field
from datetime import datetime

OrderSide = Literal["buy", "sell"]
OrderType = Literal["limit", "market"]
OrderStatus = Literal["open", "partial", "filled", "cancelled"]

class PlaceOrderRequest(BaseModel):
    symbol: str = Field(..., examples=["ETHUSDT"])
    side: OrderSide
    type: OrderType
    quantity: float
    price: Optional[float] = None
    user_address: str

class Order(BaseModel):
    id: str
    symbol: str
    side: OrderSide
    type: OrderType
    price: Optional[float]
    quantity: float
    remaining: float
    user_address: str
    status: OrderStatus
    ts: float
    seq: int

class Trade(BaseModel):
    id: str
    symbol: str
    price: float
    quantity: float
    buy_order_id: str
    sell_order_id: str
    buy_address: str
    sell_address: str
    ts: float
    tx_hash: Optional[str] = None

class OrderBookLevel(BaseModel):
    price: float
    quantity: float

class OrderBookSnapshot(BaseModel):
    symbol: str
    bids: List[OrderBookLevel]
    asks: List[OrderBookLevel]
    ts: float

class DepositRequest(BaseModel):
    user_address: str
    asset: str
    amount: float
    message: str
    signature: str

class Balance(BaseModel):
    user_address: str
    asset: str
    free: float
    locked: float

class CancelRequest(BaseModel):
    order_id: str
    user_address: str