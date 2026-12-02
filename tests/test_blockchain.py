"""Unit tests for wallets, transactions, blocks, validation and consensus.

Run:  python -m unittest discover -s tests -v
"""

import copy
import unittest

from simplechain.block import Block, merkle_root
from simplechain.blockchain import Blockchain, ValidationError
from simplechain.transaction import Transaction
from simplechain.wallet import Wallet, verify_signature

DIFF = 2  # low difficulty keeps tests fast


def funded_chain():
    bc = Blockchain(difficulty=DIFF)
    alice, bob, carol = Wallet("alice"), Wallet("bob"), Wallet("carol")
    bc.mine_block(alice.address)  # alice: 50
    return bc, alice, bob, carol


class WalletTests(unittest.TestCase):
    def test_sign_and_verify(self):
        w = Wallet("w")
        sig = w.sign(b"hello")
        self.assertTrue(verify_signature(w.public_key_hex, b"hello", sig))
        self.assertFalse(verify_signature(w.public_key_hex, b"hellO", sig))
        self.assertFalse(verify_signature(Wallet().public_key_hex, b"hello", sig))

    def test_save_and_load(self):
        import tempfile, os
        w = Wallet("x")
        path = os.path.join(tempfile.mkdtemp(), "w.json")
        w.save(path)
        self.assertEqual(Wallet.load(path).address, w.address)

    def test_addresses_unique(self):
        self.assertNotEqual(Wallet().address, Wallet().address)


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.bc, self.alice, self.bob, self.carol = funded_chain()

    def test_valid_transaction_accepted(self):
        tx = Transaction(self.alice.address, self.bob.address, 10, 1).sign(self.alice)
        self.bc.add_transaction(tx)
        self.assertIn(tx.txid, self.bc.mempool)
        self.assertEqual(self.bc.get_balance(self.alice.address, include_pending=True), 39)

    def test_unsigned_rejected(self):
        tx = Transaction(self.alice.address, self.bob.address, 10)
        with self.assertRaisesRegex(ValidationError, "not signed"):
            self.bc.add_transaction(tx)

    def test_cannot_sign_for_other_address(self):
        with self.assertRaises(ValueError):
            Transaction(self.alice.address, self.bob.address, 10).sign(self.bob)

    def test_forged_key_rejected(self):
        tx = Transaction(self.alice.address, self.bob.address, 10)
        tx.public_key = self.bob.public_key_hex
        tx.signature = self.bob.sign(tx.payload_bytes())
        with self.assertRaisesRegex(ValidationError, "does not match sender"):
            self.bc.add_transaction(tx)

    def test_tampered_amount_rejected(self):
        tx = Transaction(self.alice.address, self.bob.address, 1).sign(self.alice)
        tx.amount = 40
        with self.assertRaisesRegex(ValidationError, "invalid signature"):
            self.bc.add_transaction(tx)

    def test_tampered_recipient_rejected(self):
        tx = Transaction(self.alice.address, self.bob.address, 1).sign(self.alice)
        tx.recipient = self.carol.address
        with self.assertRaisesRegex(ValidationError, "invalid signature"):
            self.bc.add_transaction(tx)

    def test_insufficient_funds(self):
        tx = Transaction(self.bob.address, self.alice.address, 1).sign(self.bob)
        with self.assertRaisesRegex(ValidationError, "insufficient funds"):
            self.bc.add_transaction(tx)

    def test_fee_counts_towards_balance(self):
        tx = Transaction(self.alice.address, self.bob.address, 50, 0.01).sign(self.alice)
        with self.assertRaisesRegex(ValidationError, "insufficient funds"):
            self.bc.add_transaction(tx)

    def test_double_spend_in_mempool(self):
        self.bc.add_transaction(Transaction(self.alice.address, self.bob.address, 40).sign(self.alice))
        with self.assertRaisesRegex(ValidationError, "insufficient funds"):
            self.bc.add_transaction(Transaction(self.alice.address, self.carol.address, 40).sign(self.alice))

    def test_duplicate_and_replay(self):
        tx = Transaction(self.alice.address, self.bob.address, 5).sign(self.alice)
        self.bc.add_transaction(tx)
        with self.assertRaisesRegex(ValidationError, "already pending"):
            self.bc.add_transaction(copy.deepcopy(tx))
        self.bc.mine_block(self.carol.address)
        with self.assertRaisesRegex(ValidationError, "already confirmed"):
            self.bc.add_transaction(copy.deepcopy(tx))

    def test_bad_amounts(self):
        for amount, fee in ((0, 0), (-5, 0), (5, -1)):
            tx = Transaction(self.alice.address, self.bob.address, amount, fee).sign(self.alice)
            with self.assertRaises(ValidationError):
                self.bc.add_transaction(tx)

    def test_self_transfer_rejected(self):
        tx = Transaction(self.alice.address, self.alice.address, 5).sign(self.alice)
        with self.assertRaises(ValidationError):
            self.bc.add_transaction(tx)

    def test_coinbase_cannot_be_submitted(self):
        with self.assertRaisesRegex(ValidationError, "coinbase"):
            self.bc.add_transaction(Transaction.coinbase(self.bob.address, 1000, 99))

    def test_serialization_roundtrip(self):
        tx = Transaction(self.alice.address, self.bob.address, 5, 0.1).sign(self.alice)
        tx2 = Transaction.from_dict(tx.to_dict())
        self.assertEqual(tx.txid, tx2.txid)
        self.assertTrue(tx2.check_structure()[0])


class BlockAndChainTests(unittest.TestCase):
    def setUp(self):
        self.bc, self.alice, self.bob, self.carol = funded_chain()

    def test_mining_rewards_and_fees(self):
        self.bc.add_transaction(Transaction(self.alice.address, self.bob.address, 10, 2).sign(self.alice))
        block = self.bc.mine_block(self.carol.address)
        self.assertTrue(block.hash.startswith("0" * DIFF))
        self.assertEqual(self.bc.get_balance(self.alice.address), 38)
        self.assertEqual(self.bc.get_balance(self.bob.address), 10)
        self.assertEqual(self.bc.get_balance(self.carol.address), 52)
        self.assertEqual(len(self.bc.mempool), 0)
        self.assertTrue(self.bc.is_valid())

    def test_merkle_root(self):
        self.assertEqual(merkle_root(["a"]), "a")
        self.assertNotEqual(merkle_root(["a", "b"]), merkle_root(["b", "a"]))

    def _next_block(self):
        self.bc.add_transaction(Transaction(self.alice.address, self.bob.address, 5).sign(self.alice))
        blk = self.bc.build_candidate_block(self.carol.address)
        blk.mine()
        return blk

    def test_rejects_inflated_coinbase(self):
        blk = self._next_block()
        blk.transactions[0].amount = 1000
        blk.merkle_root = merkle_root([t.txid for t in blk.transactions])
        blk.mine()
        with self.assertRaisesRegex(ValidationError, "reward"):
            self.bc.add_block(blk)

    def test_rejects_tampered_transaction_in_block(self):
        blk = self._next_block()
        blk.transactions[1].amount = 45
        with self.assertRaisesRegex(ValidationError, "Merkle"):
            self.bc.add_block(blk)

    def test_rejects_bad_pow(self):
        blk = self._next_block()
        blk.nonce += 1
        blk.hash = blk.compute_hash()
        if not blk.meets_target():
            with self.assertRaisesRegex(ValidationError, "proof-of-work"):
                self.bc.add_block(blk)

    def test_rejects_wrong_parent(self):
        blk = self._next_block()
        blk.previous_hash = "f" * 64
        blk.mine()
        with self.assertRaisesRegex(ValidationError, "previous_hash"):
            self.bc.add_block(blk)

    def test_rejects_overspending_block(self):
        blk = self.bc.build_candidate_block(self.carol.address)
        blk.transactions.append(Transaction(self.alice.address, self.bob.address, 30).sign(self.alice))
        blk.transactions.append(Transaction(self.alice.address, self.carol.address, 30).sign(self.alice))
        blk.merkle_root = merkle_root([t.txid for t in blk.transactions])
        blk.mine()
        with self.assertRaisesRegex(ValidationError, "insufficient funds"):
            self.bc.add_block(blk)

    def test_chain_tamper_detected(self):
        self.bc.add_transaction(Transaction(self.alice.address, self.bob.address, 5).sign(self.alice))
        self.bc.mine_block(self.carol.address)
        self.assertTrue(self.bc.is_valid())
        self.bc.chain[1].transactions[0].recipient = self.bob.address  # rewrite history
        self.assertFalse(self.bc.is_valid())

    def test_block_serialization(self):
        blk = self._next_block()
        self.assertEqual(Block.from_dict(blk.to_dict()).compute_hash(), blk.hash)


class ConsensusTests(unittest.TestCase):
    def test_longest_valid_chain_wins_and_orphans_return_to_mempool(self):
        a, b = Blockchain(difficulty=DIFF), Blockchain(difficulty=DIFF)
        alice, bob = Wallet("alice"), Wallet("bob")
        a.mine_block(alice.address)
        b.replace_chain(a.chain)
        tx = Transaction(alice.address, bob.address, 5).sign(alice)
        a.add_transaction(tx)
        a.mine_block(alice.address)          # a: height 2, contains tx
        b.mine_block(bob.address)
        b.mine_block(bob.address)            # b: height 3, competing fork
        self.assertTrue(a.replace_chain(b.chain))
        self.assertEqual(a.tip.hash, b.tip.hash)
        self.assertIn(tx.txid, a.mempool)    # tx from orphaned block is pending again

    def test_shorter_chain_ignored(self):
        a, b = Blockchain(difficulty=DIFF), Blockchain(difficulty=DIFF)
        a.mine_block(Wallet().address); a.mine_block(Wallet().address)
        b.mine_block(Wallet().address)
        self.assertFalse(a.replace_chain(b.chain))

    def test_invalid_longer_chain_rejected(self):
        a, b = Blockchain(difficulty=DIFF), Blockchain(difficulty=DIFF)
        w = Wallet()
        for _ in range(3):
            b.mine_block(w.address)
        forged = [Block.from_dict(x.to_dict()) for x in b.chain]
        forged[2].transactions[0].amount = 999
        with self.assertRaises(ValidationError):
            a.replace_chain(forged)
        self.assertEqual(a.height, 0)


if __name__ == "__main__":
    unittest.main()
