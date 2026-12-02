"""Blocks, Merkle roots and proof-of-work."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field

from .transaction import Transaction


def sha256(data: str) -> str:
    return hashlib.sha256(data.encode()).hexdigest()


def merkle_root(txids: list[str]) -> str:
    """Compute a Bitcoin-style Merkle root over transaction ids."""
    if not txids:
        return sha256("")
    level = list(txids)
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])  # duplicate last hash on odd levels
        level = [sha256(level[i] + level[i + 1]) for i in range(0, len(level), 2)]
    return level[0]


@dataclass
class Block:
    index: int
    previous_hash: str
    transactions: list[Transaction]
    difficulty: int
    timestamp: float = field(default_factory=time.time)
    nonce: int = 0
    miner: str = ""
    merkle_root: str = ""
    hash: str = ""

    def __post_init__(self):
        if not self.merkle_root:
            self.merkle_root = merkle_root([tx.txid for tx in self.transactions])

    # -------------------------------------------------------- hashing / PoW
    def header(self) -> str:
        return json.dumps({
            "index": self.index,
            "previous_hash": self.previous_hash,
            "merkle_root": self.merkle_root,
            "timestamp": self.timestamp,
            "difficulty": self.difficulty,
            "nonce": self.nonce,
            "miner": self.miner,
        }, sort_keys=True, separators=(",", ":"))

    def compute_hash(self) -> str:
        return sha256(self.header())

    def meets_target(self, block_hash: str | None = None) -> bool:
        return (block_hash or self.hash).startswith("0" * self.difficulty)

    def mine(self, stop_flag=None) -> bool:
        """Search for a nonce whose header hash has `difficulty` leading zeros.

        `stop_flag` is an optional threading.Event; mining aborts (returns False)
        if it is set, e.g. because a peer already found the next block.
        """
        self.nonce = 0
        while True:
            h = self.compute_hash()
            if h.startswith("0" * self.difficulty):
                self.hash = h
                return True
            self.nonce += 1
            if stop_flag is not None and self.nonce % 5000 == 0 and stop_flag.is_set():
                return False

    # ------------------------------------------------------- serialization
    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "previous_hash": self.previous_hash,
            "timestamp": self.timestamp,
            "difficulty": self.difficulty,
            "nonce": self.nonce,
            "miner": self.miner,
            "merkle_root": self.merkle_root,
            "hash": self.hash,
            "transactions": [tx.to_dict() for tx in self.transactions],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Block":
        return cls(
            index=int(data["index"]),
            previous_hash=data["previous_hash"],
            transactions=[Transaction.from_dict(t) for t in data["transactions"]],
            difficulty=int(data["difficulty"]),
            timestamp=data["timestamp"],
            nonce=int(data["nonce"]),
            miner=data.get("miner", ""),
            merkle_root=data.get("merkle_root", ""),
            hash=data.get("hash", ""),
        )
