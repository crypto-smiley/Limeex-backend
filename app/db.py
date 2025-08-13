import motor.motor_asyncio
from pydantic_settings import BaseSettings
from typing import Any
from dotenv import load_dotenv
import os
load_dotenv()
class Settings(BaseSettings):
    MONGO_URI: str = os.getenv("MONGO_URI", "mongodb://localhost:27017")
    MONGO_DB: str = os.getenv("MONGO_DB", "limeex")
    ALLOWED_ORIGINS: str = os.getenv("ALLOWED_ORIGINS", "http://localhost:5173")
    BINANCE_SYMBOL: str = os.getenv("BINANCE_SYMBOL", "ETHUSDT")
    SETTLEMENT_CONTRACT_ADDRESS: str = os.getenv("SETTLEMENT_CONTRACT_ADDRESS", "0x070f8c6980134Eb6DCc591A90b29ca6606104a08")
    CHAIN_RPC_URL: str = os.getenv("CHAIN_RPC_URL", "https://sepolia.infura.io/v3/99233ea3d8ae41768fb6aef6c2e96319")
    SERVER_PRIVATE_KEY: str = os.getenv("SERVER_PRIVATE_KEY", "6430cde3c096b76144240b34a82141276d39e316dffb7ae773c8419e84cef935")

settings = Settings()  # loads from env

client = motor.motor_asyncio.AsyncIOMotorClient(settings.MONGO_URI)
db = client[settings.MONGO_DB]

async def create_indexes() -> None:
    await db.orders.create_index([("symbol", 1), ("status", 1)])
    await db.trades.create_index([("symbol", 1), ("ts", -1)])
    await db.balances.create_index([("user_address", 1), ("asset", 1)], unique=True)
