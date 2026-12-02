"""Integration tests: several HTTP nodes on localhost gossiping blocks and transactions."""

import threading
import time
import unittest

import requests
from werkzeug.serving import make_server

import logging

from simplechain.node import Node

logging.getLogger("werkzeug").setLevel(logging.ERROR)
from simplechain.transaction import Transaction
from simplechain.wallet import Wallet


def start(port):
    node = Node("127.0.0.1", port, difficulty=2)
    server = make_server("127.0.0.1", port, node.app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return node, server


def wait(cond, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


class NetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.started = [start(p) for p in (5201, 5202, 5203)]
        cls.urls = [n.url for n, _ in cls.started]
        requests.post(cls.urls[0] + "/nodes/register", json={"nodes": cls.urls[1:]})
        requests.post(cls.urls[1] + "/nodes/register", json={"nodes": [cls.urls[2]]})

    @classmethod
    def tearDownClass(cls):
        for _, s in cls.started:
            s.shutdown()

    def heights(self):
        return [requests.get(u).json()["height"] for u in self.urls]

    def test_multi_user_flow(self):
        alice, bob = Wallet("alice"), Wallet("bob")
        start_h = max(self.heights())
        requests.post(self.urls[0] + "/mine", json={"miner": alice.address})
        self.assertTrue(wait(lambda: self.heights() == [start_h + 1] * 3))

        tx = Transaction(alice.address, bob.address, 20, 1).sign(alice)
        r = requests.post(self.urls[1] + "/transactions/new", json=tx.to_dict())
        self.assertEqual(r.status_code, 201)
        self.assertTrue(wait(lambda: all(
            len(requests.get(u + "/mempool").json()) == 1 for u in self.urls)))

        r = requests.post(self.urls[2] + "/transactions/new",
                          json=Transaction(alice.address, bob.address, 40).sign(alice).to_dict())
        self.assertEqual(r.status_code, 400)  # double spend

        requests.post(self.urls[2] + "/mine", json={"miner": bob.address})
        self.assertTrue(wait(lambda: self.heights() == [start_h + 2] * 3))
        for u in self.urls:
            self.assertEqual(requests.get(f"{u}/balance/{bob.address}").json()["confirmed"], 71)
            self.assertTrue(requests.get(u + "/chain/valid").json()["valid"])

    def test_registration_is_reciprocal(self):
        for u in self.urls:
            self.assertEqual(len(requests.get(u + "/nodes").json()), 2)


if __name__ == "__main__":
    unittest.main()
