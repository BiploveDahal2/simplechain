"""Command-line wallet client for SimpleChain users.

Examples
--------
python -m simplechain.cli create  --name alice --out wallets/alice.json
python -m simplechain.cli address --wallet wallets/alice.json
python -m simplechain.cli send    --wallet wallets/alice.json --to <address> --amount 5 --fee 0.1 \
                                  --node http://127.0.0.1:5001
python -m simplechain.cli balance --address <address> --node http://127.0.0.1:5001
python -m simplechain.cli mine    --address <address> --node http://127.0.0.1:5001
python -m simplechain.cli chain   --node http://127.0.0.1:5001
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import requests

from .transaction import Transaction
from .wallet import Wallet


def _print(obj) -> None:
    print(json.dumps(obj, indent=2))


def cmd_create(a):
    w = Wallet(a.name)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    w.save(a.out)
    print(f"Created wallet '{a.name}' -> {a.out}\nAddress: {w.address}")


def cmd_address(a):
    print(Wallet.load(a.wallet).address)


def cmd_send(a):
    w = Wallet.load(a.wallet)
    tx = Transaction(sender=w.address, recipient=a.to, amount=a.amount, fee=a.fee).sign(w)
    r = requests.post(a.node + "/transactions/new", json=tx.to_dict(), timeout=10)
    _print(r.json())
    if not r.ok:
        sys.exit(1)


def cmd_balance(a):
    address = a.address or Wallet.load(a.wallet).address
    _print(requests.get(f"{a.node}/balance/{address}", timeout=10).json())


def cmd_mine(a):
    address = a.address or (Wallet.load(a.wallet).address if a.wallet else None)
    body = {"miner": address} if address else {}
    r = requests.post(a.node + "/mine", json=body, timeout=600)
    data = r.json()
    if r.ok:
        b = data["block"]
        print(f"Mined block #{b['index']} hash={b['hash'][:20]}... nonce={b['nonce']} txs={len(b['transactions'])}")
    else:
        _print(data)


def cmd_chain(a):
    data = requests.get(a.node + "/chain", timeout=10).json()
    for b in data["chain"]:
        print(f"#{b['index']:<3} {b['hash'][:16]}...  prev {b['previous_hash'][:16]}...  "
              f"txs {len(b['transactions'])}  nonce {b['nonce']}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="simplechain", description="SimpleChain wallet client")
    sub = p.add_subparsers(dest="cmd", required=True)
    node_arg = dict(default="http://127.0.0.1:5000", help="node URL")

    s = sub.add_parser("create"); s.add_argument("--name", required=True); s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_create)
    s = sub.add_parser("address"); s.add_argument("--wallet", required=True); s.set_defaults(fn=cmd_address)
    s = sub.add_parser("send"); s.add_argument("--wallet", required=True); s.add_argument("--to", required=True)
    s.add_argument("--amount", type=float, required=True); s.add_argument("--fee", type=float, default=0.0)
    s.add_argument("--node", **node_arg); s.set_defaults(fn=cmd_send)
    s = sub.add_parser("balance"); s.add_argument("--address"); s.add_argument("--wallet")
    s.add_argument("--node", **node_arg); s.set_defaults(fn=cmd_balance)
    s = sub.add_parser("mine"); s.add_argument("--address"); s.add_argument("--wallet")
    s.add_argument("--node", **node_arg); s.set_defaults(fn=cmd_mine)
    s = sub.add_parser("chain"); s.add_argument("--node", **node_arg); s.set_defaults(fn=cmd_chain)

    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
