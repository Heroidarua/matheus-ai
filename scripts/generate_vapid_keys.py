#!/usr/bin/env python3
"""Gera um par VAPID P-256 para Web Push. Guarde a chave privada em segredo."""
import base64
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

def b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")

key = ec.generate_private_key(ec.SECP256R1())
private_raw = key.private_numbers().private_value.to_bytes(32, "big")
public_raw = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
print("VAPID_PRIVATE_KEY=" + b64url(private_raw))
print("VAPID_PUBLIC_KEY=" + b64url(public_raw))
print("VAPID_CLAIMS_EMAIL=mailto:admin@o00o.com.br")
