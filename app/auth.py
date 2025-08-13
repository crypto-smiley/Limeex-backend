from eth_account.messages import encode_defunct
from eth_account import Account

def verify_signature(message: str, signature: str, expected_address: str) -> bool:
    try:
        msg = encode_defunct(text=message)
        recovered = Account.recover_message(msg, signature=signature)
        return recovered.lower() == expected_address.lower()
    except Exception:
        return False