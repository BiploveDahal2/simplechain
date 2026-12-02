# SimpleChain — a simple multi-user blockchain in Python

SimpleChain is a small but complete blockchain system:

| Requirement | How SimpleChain meets it |
|---|---|
| **Runs for multiple users** | Every user owns an ECDSA (secp256k1) wallet. Any number of users submit transactions to any node of a peer-to-peer network of nodes. |
| **Generate and send chain blocks** | Nodes mine blocks with proof-of-work, then broadcast them over HTTP to all peers. Lagging nodes catch up with the longest-valid-chain consensus rule. |
| **Validate transactions** | Signatures, address ownership, amounts, balances, double spends and replays are checked before a transaction enters the mempool **and** again inside every received block. |

## Project layout

```
simplechain/
  wallet.py        key pairs, addresses, ECDSA signatures
  transaction.py   signed transfers and coinbase (reward) transactions
  block.py         block header, Merkle root, proof-of-work
  blockchain.py    ledger state, mempool, validation rules, consensus
  node.py          Flask HTTP node: REST API + gossip to peers
  cli.py           command-line wallet client
demo.py            end-to-end scenario: 3 nodes, 4 users, attacks
tests/             31 unit + integration tests
docs/              sample demo output
```

## Setup

Requires Python 3.10+.

```bash
git clone https://github.com/BiploveDahal2/simplechain.git
cd simplechain
pip install -r requirements.txt
```

## Quick start: run the full demo

```bash
python demo.py
```

The demo starts three nodes on ports 5001-5003 and creates wallets for Alice, Bob, Carol and Dave.
Users mine, send transactions to different nodes and watch them propagate. Then it tries forged, tampered,
overspending, double-spend and replayed transactions plus a tampered block. All are rejected. Finally a node goes
offline, misses blocks and resynchronises. See `docs/demo_output.txt` for a sample run.

## Running nodes manually (multiple terminals or machines)

```bash
# terminal 1
python -m simplechain.node --port 5001
# terminal 2
python -m simplechain.node --port 5002 --peers http://127.0.0.1:5001
# terminal 3
python -m simplechain.node --port 5003 --peers http://127.0.0.1:5001 http://127.0.0.1:5002
```

To run across machines, start the nodes with `--host 0.0.0.0` and use each machine's IP address in `--peers`.

## Using the wallet client

```bash
python -m simplechain.cli create  --name alice --out wallets/alice.json
python -m simplechain.cli create  --name bob   --out wallets/bob.json

# Alice mines a block to earn the 50-coin reward
python -m simplechain.cli mine    --wallet wallets/alice.json --node http://127.0.0.1:5001

# Alice sends Bob 12 coins (+0.5 fee) through a different node
python -m simplechain.cli send    --wallet wallets/alice.json \
       --to $(python -m simplechain.cli address --wallet wallets/bob.json) \
       --amount 12 --fee 0.5 --node http://127.0.0.1:5002

# Any node confirms it in the next block
python -m simplechain.cli mine    --wallet wallets/bob.json --node http://127.0.0.1:5003
python -m simplechain.cli balance --wallet wallets/bob.json --node http://127.0.0.1:5001
python -m simplechain.cli chain   --node http://127.0.0.1:5001
```

Transactions are signed **locally** by the client. The private key never goes to a node.

## REST API

| Method | Endpoint | Purpose |
|---|---|---|
| GET  | `/` | node info (height, tip, peers, pending count) |
| GET  | `/chain` | full chain |
| GET  | `/chain/valid` | re-validate the whole local chain |
| GET  | `/mempool` | pending transactions |
| GET  | `/balance/<address>` | confirmed and pending balance |
| GET  | `/history/<address>` | confirmed transactions for an address |
| POST | `/transactions/new` | submit a signed transaction |
| POST | `/transactions/receive` | transaction gossiped by a peer |
| POST | `/mine` | mine a block, body `{"miner": "<address>"}` |
| POST | `/blocks/receive` | block gossiped by a peer |
| GET  | `/nodes` | list peers |
| POST | `/nodes/register` | `{"nodes": ["http://host:port"]}` (reciprocal) |
| POST | `/nodes/resolve` | run longest-chain consensus |

## Validation rules

**Transaction:** positive amount, non-negative fee, sender ≠ recipient. The public key must hash to the sender address
and the ECDSA signature must cover every field. The transaction must not already be confirmed or pending (replay
protection). The sender's confirmed balance minus pending outgoing coins must cover amount + fee (double-spend
protection).

**Block:** correct index, links to the parent's hash, stored hash equals the recomputed header hash and has the
required leading zeros. Difficulty matches, the timestamp is sane and the Merkle root matches the transactions.
There is exactly one coinbase, first, paying at most reward + fees. Every transaction is valid when applied in order.

**Chain:** same genesis block and every block valid. The longest valid chain wins. Transactions in abandoned blocks
return to the mempool.

## Tests

```bash
python -m unittest discover -s tests -t . -v
```

## Parameters

`simplechain/blockchain.py`: `DIFFICULTY = 4` (leading hex zeros, ~0.3–1 s per block in CPython),
`MINING_REWARD = 50`, `MAX_TXS_PER_BLOCK = 100`.

