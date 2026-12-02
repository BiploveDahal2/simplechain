"""A peer-to-peer blockchain node exposed over HTTP (Flask).

Each node keeps its own copy of the chain and mempool. Nodes gossip:
  * new transactions  -> POST /transactions/receive on every peer
  * newly mined blocks -> POST /blocks/receive on every peer
A node that receives a block it cannot attach (it is behind, or on a fork)
runs consensus: it downloads peers' chains and adopts the longest valid one.

REST API
--------
GET  /                         node info
GET  /chain                    full chain
GET  /chain/valid              re-validate the whole local chain
GET  /mempool                  pending transactions
GET  /balance/<address>        confirmed and pending balance
GET  /history/<address>        confirmed transactions involving address
POST /transactions/new         submit a signed transaction (from a wallet client)
POST /transactions/receive     transaction gossiped by a peer
POST /mine                     mine a block; body {"miner": address} (optional)
POST /blocks/receive           block gossiped by a peer
GET  /nodes                    list peers
POST /nodes/register           body {"nodes": ["http://host:port", ...]}
POST /nodes/resolve            run longest-chain consensus now

Run:  python -m simplechain.node --port 5001 --peers http://127.0.0.1:5002
"""

from __future__ import annotations

import argparse
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests
from flask import Flask, jsonify, request

from .block import Block
from .blockchain import DIFFICULTY, Blockchain, ValidationError
from .transaction import Transaction
from .wallet import Wallet

log = logging.getLogger("simplechain.node")
TIMEOUT = 5


def normalize_peer(url: str) -> str:
    if "://" not in url:
        url = "http://" + url
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}"


class Node:
    def __init__(self, host: str = "127.0.0.1", port: int = 5000,
                 difficulty: int = DIFFICULTY, miner_wallet: Wallet | None = None):
        self.host, self.port = host, port
        self.url = f"http://{host}:{port}"
        self.blockchain = Blockchain(difficulty=difficulty)
        self.peers: set[str] = set()
        self.miner_wallet = miner_wallet or Wallet(f"node-{port}")
        self._pool = ThreadPoolExecutor(max_workers=8)
        self._mining_lock = threading.Lock()
        self._new_block_event = threading.Event()  # tells our miner a peer won the race
        self.app = self._create_app()

    # ============================================================ gossip
    def _post_all(self, path: str, payload: dict, exclude: str | None = None) -> None:
        def send(peer):
            try:
                requests.post(peer + path, json=payload, timeout=TIMEOUT,
                              headers={"X-Origin": self.url})
            except requests.RequestException as e:
                log.warning("%s: could not reach %s (%s)", self.url, peer, e)
        for peer in list(self.peers):
            if peer != exclude:
                self._pool.submit(send, peer)

    def broadcast_transaction(self, tx: Transaction, exclude: str | None = None) -> None:
        self._post_all("/transactions/receive", tx.to_dict(), exclude)

    def broadcast_block(self, block: Block, exclude: str | None = None) -> None:
        self._post_all("/blocks/receive", block.to_dict(), exclude)

    # ========================================================= consensus
    def resolve_conflicts(self) -> bool:
        """Adopt the longest valid chain among our peers."""
        replaced = False
        for peer in list(self.peers):
            try:
                r = requests.get(peer + "/chain", timeout=TIMEOUT)
                data = r.json()
            except (requests.RequestException, ValueError):
                continue
            if data.get("length", 0) <= len(self.blockchain.chain):
                continue
            try:
                candidate = [Block.from_dict(b) for b in data["chain"]]
                if self.blockchain.replace_chain(candidate):
                    log.info("%s: adopted chain of length %d from %s", self.url, len(candidate), peer)
                    replaced = True
            except (ValidationError, KeyError, TypeError, ValueError) as e:
                log.warning("%s: rejected chain from %s: %s", self.url, peer, e)
        return replaced

    def register_peer(self, url: str) -> bool:
        url = normalize_peer(url)
        if url == self.url or url in self.peers:
            return False
        self.peers.add(url)
        return True

    # ============================================================ mining
    def mine(self, miner_address: str | None = None) -> Block | None:
        with self._mining_lock:
            self._new_block_event.clear()
            block = self.blockchain.mine_block(miner_address or self.miner_wallet.address,
                                               stop_flag=self._new_block_event)
        if block:
            self.broadcast_block(block)
        return block

    # =============================================================== API
    def _create_app(self) -> Flask:
        app = Flask(f"simplechain-{self.port}")
        node = self

        def err(msg, code=400):
            return jsonify({"ok": False, "error": msg}), code

        @app.get("/")
        def info():
            bc = node.blockchain
            return jsonify({"node": node.url, "height": bc.height, "tip": bc.tip.hash,
                            "difficulty": bc.difficulty, "peers": sorted(node.peers),
                            "pending": len(bc.mempool), "miner_address": node.miner_wallet.address})

        @app.get("/chain")
        def chain():
            return jsonify(node.blockchain.to_dict())

        @app.get("/chain/valid")
        def chain_valid():
            try:
                node.blockchain.validate_chain(node.blockchain.chain)
                return jsonify({"valid": True})
            except ValidationError as e:
                return jsonify({"valid": False, "error": str(e)})

        @app.get("/mempool")
        def mempool():
            return jsonify([tx.to_dict() for tx in node.blockchain.mempool.values()])

        @app.get("/balance/<address>")
        def balance(address):
            bc = node.blockchain
            return jsonify({"address": address, "confirmed": bc.get_balance(address),
                            "pending": bc.get_balance(address, include_pending=True)})

        @app.get("/history/<address>")
        def history(address):
            return jsonify(node.blockchain.history(address))

        def _accept_tx(gossip: bool):
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                return err("JSON body required")
            try:
                tx = Transaction.from_dict(data)
            except TypeError as e:
                return err(f"malformed transaction: {e}")
            if tx.txid in node.blockchain.mempool:
                return jsonify({"ok": True, "txid": tx.txid, "note": "already pending"})
            try:
                txid = node.blockchain.add_transaction(tx)
            except ValidationError as e:
                return err(f"transaction rejected: {e}")
            node.broadcast_transaction(tx, exclude=request.headers.get("X-Origin") if gossip else None)
            return jsonify({"ok": True, "txid": txid}), 201

        @app.post("/transactions/new")
        def new_tx():
            return _accept_tx(gossip=False)

        @app.post("/transactions/receive")
        def receive_tx():
            return _accept_tx(gossip=True)

        @app.post("/mine")
        def mine():
            data = request.get_json(silent=True) or {}
            block = node.mine(data.get("miner"))
            if block is None:
                return err("mining interrupted: a peer found the block first", 409)
            return jsonify({"ok": True, "block": block.to_dict()}), 201

        @app.post("/blocks/receive")
        def receive_block():
            data = request.get_json(silent=True)
            try:
                block = Block.from_dict(data)
            except (KeyError, TypeError, ValueError) as e:
                return err(f"malformed block: {e}")
            bc = node.blockchain
            if any(b.hash == block.hash for b in bc.chain[-10:]):
                return jsonify({"ok": True, "note": "already have block"})
            origin = request.headers.get("X-Origin")
            try:
                bc.add_block(block)
            except ValidationError as e:
                if block.index > bc.height:      # we are behind or on a fork: sync
                    if origin:
                        node.register_peer(origin)
                    if node.resolve_conflicts():
                        node._new_block_event.set()
                        return jsonify({"ok": True, "note": "synchronised via consensus"})
                return err(f"block rejected: {e}")
            node._new_block_event.set()
            node.broadcast_block(block, exclude=origin)
            return jsonify({"ok": True, "height": bc.height}), 201

        @app.get("/nodes")
        def nodes():
            return jsonify(sorted(node.peers))

        @app.post("/nodes/register")
        def register():
            data = request.get_json(silent=True) or {}
            added = [p for p in data.get("nodes", []) if node.register_peer(p)]
            if data.get("reciprocal", True):
                for p in added:
                    try:
                        requests.post(normalize_peer(p) + "/nodes/register",
                                      json={"nodes": [node.url], "reciprocal": False}, timeout=TIMEOUT)
                    except requests.RequestException:
                        pass
            return jsonify({"ok": True, "peers": sorted(node.peers)}), 201

        @app.post("/nodes/resolve")
        def resolve():
            replaced = node.resolve_conflicts()
            return jsonify({"replaced": replaced, "length": len(node.blockchain.chain)})

        return app

    def run(self) -> None:
        self.app.run(host=self.host, port=self.port, threaded=True, use_reloader=False)


def main() -> None:
    p = argparse.ArgumentParser(description="Run a SimpleChain node")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=5000)
    p.add_argument("--peers", nargs="*", default=[], help="peer URLs, e.g. http://127.0.0.1:5001")
    p.add_argument("--difficulty", type=int, default=DIFFICULTY)
    p.add_argument("--wallet", help="miner wallet file (created if missing)")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    wallet = None
    if args.wallet:
        try:
            wallet = Wallet.load(args.wallet)
        except FileNotFoundError:
            wallet = Wallet(f"node-{args.port}")
            wallet.save(args.wallet)
    node = Node(args.host, args.port, args.difficulty, wallet)
    for peer in args.peers:
        node.register_peer(peer)
        try:  # ask the peer to add us back
            requests.post(normalize_peer(peer) + "/nodes/register",
                          json={"nodes": [node.url], "reciprocal": False}, timeout=TIMEOUT)
        except requests.RequestException:
            pass
    if node.peers:
        node.resolve_conflicts()
    print(f"SimpleChain node on {node.url}  miner address {node.miner_wallet.address}")
    node.run()


if __name__ == "__main__":
    main()
