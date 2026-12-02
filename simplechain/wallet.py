"""Wallets: ECDSA key pairs on the secp256k1 curve (the same curve Bitcoin uses).

An address is the first 40 hex characters of SHA-256(public key in DER form).
Signatures are DER-encoded ECDSA/SHA-256 signatures, transported as hex strings.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


def public_key_to_hex(public_key: ec.EllipticCurvePublicKey) -> str:
    der = public_key.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return der.hex()


def public_key_from_hex(hex_key: str) -> ec.EllipticCurvePublicKey:
    return serialization.load_der_public_key(bytes.fromhex(hex_key))


def address_from_public_key_hex(hex_key: str) -> str:
    """Derive a short, human-shareable address from a public key."""
    return hashlib.sha256(bytes.fromhex(hex_key)).hexdigest()[:40]


def verify_signature(public_key_hex: str, message: bytes, signature_hex: str) -> bool:
    """Return True if `signature_hex` is a valid signature of `message`."""
    try:
        public_key = public_key_from_hex(public_key_hex)
        public_key.verify(bytes.fromhex(signature_hex), message, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


class Wallet:
    """A user's key pair. The private key never leaves the wallet."""

    def __init__(self, name: str = "", private_key: ec.EllipticCurvePrivateKey | None = None):
        self._private_key = private_key or ec.generate_private_key(ec.SECP256K1())
        self.name = name

    # ------------------------------------------------------------------ keys
    @property
    def public_key_hex(self) -> str:
        return public_key_to_hex(self._private_key.public_key())

    @property
    def address(self) -> str:
        return address_from_public_key_hex(self.public_key_hex)

    def sign(self, message: bytes) -> str:
        return self._private_key.sign(message, ec.ECDSA(hashes.SHA256())).hex()

    # ----------------------------------------------------------- persistence
    def to_dict(self) -> dict:
        pem = self._private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode()
        return {"name": self.name, "address": self.address, "private_key_pem": pem}

    @classmethod
    def from_dict(cls, data: dict) -> "Wallet":
        key = serialization.load_pem_private_key(data["private_key_pem"].encode(), password=None)
        return cls(data.get("name", ""), key)

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2))

    @classmethod
    def load(cls, path: str | Path) -> "Wallet":
        return cls.from_dict(json.loads(Path(path).read_text()))

    def __repr__(self) -> str:
        return f"Wallet(name={self.name!r}, address={self.address})"
