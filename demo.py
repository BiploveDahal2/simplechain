"""End-to-end demo: 3 nodes, 4 users, real HTTP gossip on localhost.

    python demo.py

Scenario
  1. Start three nodes and connect them into a network.
  2. Create wallets for Alice, Bob, Carol and Dave.
  3. Alice and Bob mine blocks to earn coins; every node receives the blocks.
  4. Users send signed transactions to different nodes; transactions gossip.
  5. A third node mines them; all nodes agree on balances.
  6. Attacks are rejected: forged signature, overspending, double spend,
     replayed transaction, and a tampered block.
  7. A node that was offline rejoins and catches up through consensus.
"""

from __future__ import annotations

import logging
import threading
import time

import requests
from werkzeug.serving import make_server

from simplechain.block import Block
from simplechain.node import Node
from simplechain.transaction import Transaction
from simplechain.wallet import Wallet

DIFFICULTY = 4
logging.getLogger("werkzeug").setLevel(logging.ERROR)
logging.getLogger("simplechain.node").setLevel(logging.ERROR)


class ServerThread(threading.Thread):
    def __init__(self, node: Node):
        super().__init__(daemon=True)
        self.node = node
        self.server = make_server(node.host, node.port, node.app, threaded=True)

    def run(self):
        self.server.serve_forever()

    def stop(self):
        self.server.shutdown()


def start_node(port: int) -> tuple[Node, ServerThread]:
    node = Node("127.0.0.1", port, difficulty=DIFFICULTY)
    t = ServerThread(node)
    t.start()
    return node, t


def banner(text):
    print("\n" + "=" * 72 + f"\n{text}\n" + "=" * 72)


def wait_for_height(urls, height, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        if all(requests.get(u).json()["height"] >= height for u in urls):
            return True
        time.sleep(0.1)
    return False


def wait_for_mempool(urls, count, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if all(len(requests.get(u + "/mempool").json()) >= count for u in urls):
            return True
        time.sleep(0.1)
    return False


def balances(url, users):
    return {u.name: requests.get(f"{url}/balance/{u.address}").json()["confirmed"] for u in users}


def send(node_url, wallet, to, amount, fee=0.0, tx=None):
    tx = tx or Transaction(wallet.address, to.address, amount, fee).sign(wallet)
    r = requests.post(node_url + "/transactions/new", json=tx.to_dict())
    status = "ACCEPTED" if r.ok else "REJECTED"
    detail = r.json().get("txid", "")[:12] if r.ok else r.json()["error"]
    print(f"  {wallet.name:>5} -> {to.name:<5} {amount:>6} (fee {fee}) via {node_url[-4:]}: {status} {detail}")
    return r, tx


def main():
    banner("1. Start a network of three nodes")
    nodes = [start_node(p) for p in (5001, 5002, 5003)]
    urls = [n.url for n, _ in nodes]
    time.sleep(0.5)
    requests.post(urls[0] + "/nodes/register", json={"nodes": urls[1:]})
    requests.post(urls[1] + "/nodes/register", json={"nodes": [urls[2]]})
    for u in urls:
        print(f"  {u} peers -> {requests.get(u + '/nodes').json()}")

    banner("2. Create user wallets (ECDSA secp256k1 key pairs)")
    alice, bob, carol, dave = (Wallet(n) for n in ("Alice", "Bob", "Carol", "Dave"))
    users = [alice, bob, carol, dave]
    for w in users:
        print(f"  {w.name:<6} address {w.address}")

    banner("3. Alice mines on node 5001, Bob mines on node 5002 (block reward 50)")
    for url, who in ((urls[0], alice), (urls[1], bob), (urls[0], alice)):
        r = requests.post(url + "/mine", json={"miner": who.address}).json()["block"]
        print(f"  {who.name} mined block #{r['index']} on {url[-4:]}  nonce={r['nonce']:<6} hash={r['hash'][:24]}...")
        wait_for_height(urls, r["index"])
    for u in urls:
        print(f"  {u[-4:]} height={requests.get(u).json()['height']} balances={balances(u, users)}")

    banner("4. Users send signed transactions to different nodes (gossiped to all)")
    send(urls[0], alice, carol, 30, 0.5)
    send(urls[1], bob, dave, 20, 0.25)
    send(urls[2], alice, bob, 15, 0.0)
    wait_for_mempool(urls, 3)
    for u in urls:
        print(f"  {u[-4:]} mempool size = {len(requests.get(u + '/mempool').json())}")

    banner("5. Carol mines the pending transactions on node 5003")
    r = requests.post(urls[2] + "/mine", json={"miner": carol.address}).json()["block"]
    print(f"  Block #{r['index']} with {len(r['transactions'])} txs (1 coinbase = 50 + 0.75 fees)")
    wait_for_height(urls, r["index"])
    for u in urls:
        print(f"  {u[-4:]} balances={balances(u, users)}")

    banner("6. Transaction validation: attacks are rejected")
    print(" a) Forged signature: Dave tries to spend Alice's coins with his own key")
    forged = Transaction(alice.address, dave.address, 5)
    forged.public_key = dave.public_key_hex
    forged.signature = dave.sign(forged.payload_bytes())
    send(urls[0], alice, dave, 5, tx=forged)

    print(" b) Tampered amount: valid signature, amount changed after signing")
    tampered = Transaction(alice.address, carol.address, 1).sign(alice)
    tampered.amount = 40
    send(urls[0], alice, carol, 40, tx=tampered)

    print(" c) Overspending: Dave (balance 20) sends 100")
    send(urls[1], dave, carol, 100)

    print(" d) Double spend: Dave sends his 20 twice to two different nodes")
    send(urls[0], dave, alice, 18, 1)
    time.sleep(0.5)
    send(urls[2], dave, bob, 18, 1)

    print(" e) Replay: re-submitting a transaction that is already confirmed")
    confirmed = requests.get(f"{urls[0]}/history/{carol.address}").json()
    replay = Transaction.from_dict(next(t for t in confirmed if t["sender"] == alice.address))
    send(urls[1], alice, carol, replay.amount, replay.fee, tx=replay)

    print(" f) Tampered block: a peer pushes a block whose transactions were altered")
    good = Node("127.0.0.1", 0, difficulty=DIFFICULTY)
    good.blockchain.replace_chain([Block.from_dict(b) for b in requests.get(urls[0] + "/chain").json()["chain"]])
    blk = good.blockchain.build_candidate_block(dave.address)
    blk.mine()
    bad = blk.to_dict()
    bad["transactions"][0]["amount"] = 5000  # inflate the coinbase reward
    resp = requests.post(urls[0] + "/blocks/receive", json=bad)
    print(f"  node 5001 response: {resp.status_code} {resp.json().get('error')}")

    banner("7. Mine Dave's pending tx, then a node goes offline and rejoins")
    r = requests.post(urls[1] + "/mine", json={"miner": bob.address}).json()["block"]
    wait_for_height(urls, r["index"])
    print(f"  Block #{r['index']} confirmed on all nodes")

    nodes[2][1].stop()
    print("  node 5003 stopped; 5001 mines two more blocks while it is offline")
    for _ in range(2):
        requests.post(urls[0] + "/mine", json={"miner": alice.address})
    wait_for_height(urls[:2], r["index"] + 2)
    revived = ServerThread(nodes[2][0]); revived.start(); time.sleep(0.3)
    print(f"  node 5003 restarted at height {requests.get(urls[2]).json()['height']}; running consensus...")
    print("  ", requests.post(urls[2] + "/nodes/resolve").json())

    banner("Final state")
    for u in urls:
        info = requests.get(u).json()
        valid = requests.get(u + "/chain/valid").json()["valid"]
        print(f"  {u[-4:]} height={info['height']} tip={info['tip'][:16]}... valid={valid}")
    print("  balances:", balances(urls[0], users))
    tips = {requests.get(u).json()["tip"] for u in urls}
    print("  All nodes agree on the same chain:", len(tips) == 1)

    for _, t in nodes:
        try:
            t.stop()
        except Exception:
            pass
    revived.stop()


if __name__ == "__main__":
    main()
