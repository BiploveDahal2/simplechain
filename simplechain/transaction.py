"""Transactions.

A normal transaction moves `amount` coins (plus an optional `fee` for the miner)
from `sender` to `recipient`. It is signed with the sender's private key and
carries the sender's public key so that anyone can verify it.

A coinbase transaction has sender == COINBASE, no signature, and creates the
block reward (plus collected fees) for the miner.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import asdict, dataclass, field

from .wallet import Wallet, address_from_public_key_hex, verify_signature

COINBASE = "COINBASE"


@dataclass
class Transaction:
    sender: str
    recipient: str
    amount: float
    fee: float = 0.0
    timestamp: float = field(default_factory=time.time)
    tx_nonce: str = field(default_factory=lambda: uuid.uuid4().hex)  # makes every tx unique
    public_key: str = ""
    signature: str = ""

    # ------------------------------------------------------------ hashing
    def payload(self) -> dict:
        """The fields covered by the signature (everything except the signature)."""
        return {
            "sender": self.sender,
            "recipient": self.recipient,
            "amount": round(float(self.amount), 8),
            "fee": round(float(self.fee), 8),
            "timestamp": self.timestamp,
            "tx_nonce": self.tx_nonce,
            "public_key": self.public_key,
        }

    def payload_bytes(self) -> bytes:
        return json.dumps(self.payload(), sort_keys=True, separators=(",", ":")).encode()

    @property
    def txid(self) -> str:
        return hashlib.sha256(self.payload_bytes()).hexdigest()

    # ------------------------------------------------------------ signing
    def sign(self, wallet: Wallet) -> "Transaction":
        if wallet.address != self.sender:
            raise ValueError("Wallet does not own the sender address")
        self.public_key = wallet.public_key_hex
        self.signature = wallet.sign(self.payload_bytes())
        return self

    @property
    def is_coinbase(self) -> bool:
        return self.sender == COINBASE

    def check_structure(self) -> tuple[bool, str]:
        """Stateless checks: format, amounts, ownership and signature.

        Balance / double-spend checks need ledger state and live in Blockchain.
        """
        try:
            amount, fee = float(self.amount), float(self.fee)
        except (TypeError, ValueError):
            return False, "amount and fee must be numbers"
        if amount <= 0:
            return False, "amount must be positive"
        if fee < 0:
            return False, "fee cannot be negative"
        if not self.recipient or not isinstance(self.recipient, str):
            return False, "missing recipient"
        if self.is_coinbase:
            return True, "ok"
        if self.sender == self.recipient:
            return False, "sender and recipient must differ"
        if not self.public_key or not self.signature:
            return False, "transaction is not signed"
        try:
            derived = address_from_public_key_hex(self.public_key)
        except ValueError:
            return False, "malformed public key"
        if derived != self.sender:
            return False, "public key does not match sender address"
        if not verify_signature(self.public_key, self.payload_bytes(), self.signature):
            return False, "invalid signature"
        return True, "ok"

    # ------------------------------------------------------ serialization
    def to_dict(self) -> dict:
        d = asdict(self)
        d["txid"] = self.txid
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "Transaction":
        fields = {k: data[k] for k in (
            "sender", "recipient", "amount", "fee", "timestamp", "tx_nonce", "public_key", "signature"
        ) if k in data}
        return cls(**fields)

    @classmethod
    def coinbase(cls, miner_address: str, amount: float, height: int) -> "Transaction":
        # tx_nonce includes the height so coinbase txids are unique per block
        return cls(sender=COINBASE, recipient=miner_address, amount=amount,
                   tx_nonce=f"coinbase-{height}-{uuid.uuid4().hex[:8]}")
