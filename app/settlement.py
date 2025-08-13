from typing import Optional
from web3 import Web3
from .db import settings

class SettlementClient:
    def __init__(self):
        self.rpc = settings.CHAIN_RPC_URL
        self.contract_address = settings.SETTLEMENT_CONTRACT_ADDRESS
        self.private_key = settings.SERVER_PRIVATE_KEY
        self.web3: Optional[Web3] = None
        self.contract = None

    def init(self, abi=None):
        if not self.rpc or not self.contract_address or self.contract_address == "0x0000000000000000000000000000000000000000":
            return
        self.web3 = Web3(Web3.HTTPProvider(self.rpc))
        if abi:
            self.contract = self.web3.eth.contract(address=Web3.to_checksum_address(self.contract_address), abi=abi)

    def settle_trade(self, base: str, quote: str, buyer: str, seller: str, amount: float, price: float) -> Optional[str]:
        # Optional: call SettlementMock.settle(...) and return tx hash
        if not self.web3 or not self.private_key or not self.contract:
            return None
        acct = self.web3.eth.account.from_key(self.private_key)
        fn = self.contract.functions.settle(base, quote, buyer, seller, int(amount*1e8), int(price*1e8))
        tx = fn.build_transaction({
            "from": acct.address,
            "nonce": self.web3.eth.get_transaction_count(acct.address),
            "gas": 500000,
            "maxFeePerGas": self.web3.to_wei("2", "gwei"),
            "maxPriorityFeePerGas": self.web3.to_wei("1", "gwei"),
        })
        signed = self.web3.eth.account.sign_transaction(tx, private_key=self.private_key)
        txh = self.web3.eth.send_raw_transaction(signed.rawTransaction)
        return self.web3.to_hex(txh)

settlement_client = SettlementClient()