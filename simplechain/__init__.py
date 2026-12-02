"""SimpleChain - a small educational blockchain written in Python.

Modules
-------
wallet       ECDSA (secp256k1) key pairs, addresses and signatures
transaction  signed value transfers and coinbase (mining reward) transactions
block        block structure, Merkle root and proof-of-work hashing
blockchain   ledger state, mempool, transaction/block/chain validation, consensus
node         HTTP peer-to-peer node (Flask) that gossips transactions and blocks
"""

__version__ = "1.0.0"
