"""Ledger: chain of blocks, mempool, validation rules and consensus.

Validation rules
----------------
Transaction (before it enters the mempool or a block):
  * well-formed, positive amount, non-negative fee, sender != recipient
  * public key hashes to the sender address, ECDSA signature is valid
  * not already confirmed or pending (replay / duplicate protection)
  * sender's spendable balance (confirmed balance minus pending outgoing)
    covers amount + fee (double-spend protection)

Block:
  * index = previous index + 1, previous_hash links to the previous block
  * stored hash equals the recomputed header hash and meets the PoW target
  * difficulty equals the network difficulty, timestamp not before the parent
  * Merkle root matches the transactions
  * first transaction is the only coinbase and pays at most reward + fees
  * every other transaction passes the transaction rules, applied in order

Chain:
  * genesis block identical to ours and every block valid on top of its parent
  * consensus: the longest valid chain wins
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict

from .block import Block
from .transaction import COINBASE, Transaction

DIFFICULTY = 4            # leading hex zeros required in a block hash
MINING_REWARD = 50.0      # new coins created per block
MAX_TXS_PER_BLOCK = 100   # excluding the coinbase
GENESIS_TIMESTAMP = 1733097600.0  # fixed so every node builds the same genesis


def create_genesis_block(difficulty: int = DIFFICULTY) -> Block:
    genesis = Block(index=0, previous_hash="0" * 64, transactions=[],
                    difficulty=difficulty, timestamp=GENESIS_TIMESTAMP, miner="genesis")
    genesis.hash = genesis.compute_hash()
    return genesis


class ValidationError(Exception):
    pass


class Blockchain:
    def __init__(self, difficulty: int = DIFFICULTY, reward: float = MINING_REWARD):
        self.difficulty = difficulty
        self.reward = reward
        self.lock = threading.RLock()
        self.chain: list[Block] = [create_genesis_block(difficulty)]
        self.mempool: dict[str, Transaction] = {}
        self._balances: dict[str, float] = defaultdict(float)
        self._confirmed_txids: set[str] = set()

    # ================================================================ queries
    @property
    def tip(self) -> Block:
        return self.chain[-1]

    @property
    def height(self) -> int:
        return len(self.chain) - 1

    def get_balance(self, address: str, include_pending: bool = False) -> float:
        with self.lock:
            bal = self._balances.get(address, 0.0)
            if include_pending:
                for tx in self.mempool.values():
                    if tx.sender == address:
                        bal -= tx.amount + tx.fee
                    if tx.recipient == address:
                        bal += tx.amount
            return round(bal, 8)

    def spendable_balance(self, address: str) -> float:
        """Confirmed balance minus everything this address already has pending."""
        with self.lock:
            pending_out = sum(tx.amount + tx.fee for tx in self.mempool.values() if tx.sender == address)
            return round(self._balances.get(address, 0.0) - pending_out, 8)

    def history(self, address: str) -> list[dict]:
        out = []
        with self.lock:
            for block in self.chain:
                for tx in block.transactions:
                    if address in (tx.sender, tx.recipient):
                        d = tx.to_dict()
                        d["block"] = block.index
                        out.append(d)
        return out

    def to_dict(self) -> dict:
        with self.lock:
            return {"length": len(self.chain), "difficulty": self.difficulty,
                    "chain": [b.to_dict() for b in self.chain]}

    # ======================================================== transactions
    def validate_transaction(self, tx: Transaction, balances: dict[str, float] | None = None,
                             seen_txids: set[str] | None = None, check_pending: bool = True) -> None:
        """Raise ValidationError if `tx` may not be added. See module docstring."""
        if tx.is_coinbase:
            raise ValidationError("coinbase transactions cannot be submitted directly")
        ok, reason = tx.check_structure()
        if not ok:
            raise ValidationError(reason)
        seen = self._confirmed_txids if seen_txids is None else seen_txids
        if tx.txid in seen:
            raise ValidationError("duplicate transaction (already confirmed)")
        if balances is None:  # validating for the mempool
            if check_pending and tx.txid in self.mempool:
                raise ValidationError("duplicate transaction (already pending)")
            available = self.spendable_balance(tx.sender) if check_pending else self._balances.get(tx.sender, 0.0)
        else:                 # validating inside a block
            available = balances.get(tx.sender, 0.0)
        if available + 1e-9 < tx.amount + tx.fee:
            raise ValidationError(
                f"insufficient funds: has {available:.8g}, needs {tx.amount + tx.fee:.8g}")

    def add_transaction(self, tx: Transaction) -> str:
        """Validate and add to the mempool. Returns the txid."""
        with self.lock:
            self.validate_transaction(tx)
            self.mempool[tx.txid] = tx
            return tx.txid

    # =============================================================== mining
    def build_candidate_block(self, miner_address: str) -> Block:
        """Pick valid pending transactions (highest fee first) and add a coinbase."""
        with self.lock:
            balances = dict(self._balances)
            seen = set(self._confirmed_txids)
            selected: list[Transaction] = []
            for tx in sorted(self.mempool.values(), key=lambda t: (-t.fee, t.timestamp)):
                if len(selected) >= MAX_TXS_PER_BLOCK:
                    break
                try:
                    self.validate_transaction(tx, balances, seen)
                except ValidationError:
                    continue
                self._apply_tx(tx, balances)
                seen.add(tx.txid)
                selected.append(tx)
            fees = sum(tx.fee for tx in selected)
            coinbase = Transaction.coinbase(miner_address, self.reward + fees, self.height + 1)
            return Block(index=self.height + 1, previous_hash=self.tip.hash,
                         transactions=[coinbase] + selected, difficulty=self.difficulty,
                         timestamp=max(time.time(), self.tip.timestamp), miner=miner_address)

    def mine_block(self, miner_address: str, stop_flag=None) -> Block | None:
        """Build, mine and append a block. Returns None if mining was interrupted
        or the chain tip changed while mining (a peer won the race)."""
        candidate = self.build_candidate_block(miner_address)
        if not candidate.mine(stop_flag):
            return None
        try:
            self.add_block(candidate)
        except ValidationError:
            return None
        return candidate

    # ============================================================== blocks
    @staticmethod
    def _apply_tx(tx: Transaction, balances: dict[str, float]) -> None:
        if not tx.is_coinbase:
            balances[tx.sender] = round(balances.get(tx.sender, 0.0) - tx.amount - tx.fee, 8)
        balances[tx.recipient] = round(balances.get(tx.recipient, 0.0) + tx.amount, 8)

    def validate_block(self, block: Block, previous: Block,
                       balances: dict[str, float], seen_txids: set[str]) -> None:
        """Raise ValidationError if `block` is not a valid successor of `previous`.
        On success `balances` and `seen_txids` are updated with the block's effects."""
        if block.index != previous.index + 1:
            raise ValidationError(f"bad index {block.index}, expected {previous.index + 1}")
        if block.previous_hash != previous.hash:
            raise ValidationError("previous_hash does not link to the parent block")
        if block.difficulty != self.difficulty:
            raise ValidationError("wrong difficulty")
        if block.hash != block.compute_hash():
            raise ValidationError("block hash does not match its contents (tampered?)")
        if not block.meets_target():
            raise ValidationError("block hash does not satisfy proof-of-work")
        if block.timestamp < previous.timestamp:
            raise ValidationError("timestamp earlier than parent block")
        if block.timestamp > time.time() + 7200:
            raise ValidationError("timestamp too far in the future")
        from .block import merkle_root
        if block.merkle_root != merkle_root([tx.txid for tx in block.transactions]):
            raise ValidationError("Merkle root does not match transactions")
        if not block.transactions or not block.transactions[0].is_coinbase:
            raise ValidationError("first transaction must be the coinbase")
        if any(tx.is_coinbase for tx in block.transactions[1:]):
            raise ValidationError("only one coinbase transaction allowed")
        if len(block.transactions) - 1 > MAX_TXS_PER_BLOCK:
            raise ValidationError("too many transactions in block")

        working = dict(balances)
        seen = set(seen_txids)
        for tx in block.transactions[1:]:
            try:
                self.validate_transaction(tx, working, seen)
            except ValidationError as e:
                raise ValidationError(f"invalid transaction {tx.txid[:12]}: {e}") from None
            self._apply_tx(tx, working)
            seen.add(tx.txid)

        coinbase = block.transactions[0]
        ok, reason = coinbase.check_structure()
        if not ok:
            raise ValidationError(f"bad coinbase: {reason}")
        fees = sum(tx.fee for tx in block.transactions[1:])
        if coinbase.amount > self.reward + fees + 1e-9:
            raise ValidationError("coinbase pays more than reward + fees")
        if coinbase.txid in seen:
            raise ValidationError("duplicate coinbase")
        self._apply_tx(coinbase, working)
        seen.add(coinbase.txid)

        balances.clear(); balances.update(working)
        seen_txids.clear(); seen_txids.update(seen)

    def add_block(self, block: Block) -> None:
        """Append a block received from a peer (or mined locally)."""
        with self.lock:
            self.validate_block(block, self.tip, self._balances, self._confirmed_txids)
            self.chain.append(block)
            for tx in block.transactions:
                self.mempool.pop(tx.txid, None)
            self._purge_invalid_mempool()

    def _purge_invalid_mempool(self) -> None:
        """Drop pending transactions that are no longer valid (e.g. now overspent)."""
        pending = sorted(self.mempool.values(), key=lambda t: t.timestamp)
        self.mempool = {}
        for tx in pending:
            try:
                self.validate_transaction(tx)
                self.mempool[tx.txid] = tx
            except ValidationError:
                pass

    # =========================================================== consensus
    def validate_chain(self, chain: list[Block]) -> tuple[dict[str, float], set[str]]:
        """Validate a full chain from genesis. Returns its resulting ledger state."""
        if not chain:
            raise ValidationError("empty chain")
        genesis = create_genesis_block(self.difficulty)
        if chain[0].hash != genesis.hash or chain[0].compute_hash() != genesis.hash:
            raise ValidationError("genesis block mismatch")
        balances: dict[str, float] = {}
        seen: set[str] = set()
        for prev, block in zip(chain, chain[1:]):
            try:
                self.validate_block(block, prev, balances, seen)
            except ValidationError as e:
                raise ValidationError(f"block {block.index}: {e}") from None
        return balances, seen

    def is_valid(self) -> bool:
        try:
            self.validate_chain(self.chain)
            return True
        except ValidationError:
            return False

    def replace_chain(self, candidate: list[Block]) -> bool:
        """Longest-valid-chain rule. Returns True if our chain was replaced."""
        with self.lock:
            if len(candidate) <= len(self.chain):
                return False
            balances, seen = self.validate_chain(candidate)  # raises if invalid
            # Transactions from blocks we are abandoning go back to the mempool.
            ours = {tx.txid: tx for b in self.chain for tx in b.transactions if not tx.is_coinbase}
            self.chain = list(candidate)
            self._balances = defaultdict(float, balances)
            self._confirmed_txids = seen
            for txid, tx in ours.items():
                if txid not in seen:
                    self.mempool[txid] = tx
            self._purge_invalid_mempool()
            return True
