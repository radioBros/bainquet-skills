#!/usr/bin/env python3
"""bAInquet connector request signer — stdlib-only reference implementation.

Implements the `bq.connector.hmac.v1` signing scheme EXACTLY as the bAInquet
server verifies it (and byte-for-byte identical to the official
`@bainquet/connector-sdk`). Any agent in any language can port this; this file is
the portable reference + a self-test so you can confirm correctness OFFLINE
before sending a single request.

Run with no arguments to verify against the built-in known-answer test vector:

    python3 bainquet-sign.py --selftest

If it prints "SELF-TEST PASSED", your environment computes the same signature the
server expects. If it fails, do not call the API — fix the implementation first.

SECURITY: the secret is read ONLY from the BAINQUET_CONNECTOR_TOKEN environment
variable. It is never printed, logged, or passed on the command line. Never echo
the signed headers (they contain the bearer token).
"""

import hashlib
import hmac
import json
import os
import sys
import uuid
from time import time

HKDF_INFO = b"bq.connector.hmac.v1"
HKDF_KEY_LEN = 32  # 256-bit HMAC key


def hkdf_sha256(ikm: bytes, salt: bytes, info: bytes, length: int) -> bytes:
    """HKDF-SHA256 (RFC 5869) extract-then-expand. length <= 32 needs one block."""
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()  # extract
    okm = b""
    t = b""
    counter = 1
    while len(okm) < length:
        t = hmac.new(prk, t + info + bytes([counter]), hashlib.sha256).digest()
        okm += t
        counter += 1
    return okm[:length]


def parse_token(raw: str):
    """Split the wire token `connectorId.secret` on the FIRST dot."""
    dot = raw.find(".")
    if dot <= 0 or dot >= len(raw) - 1:
        raise ValueError("malformed connector token (expected 'connectorId.secret')")
    return raw[:dot], raw[dot + 1:]


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def derive_signing_key(secret: str, website_id: str) -> bytes:
    """Per-request signing key: salt = websiteId, info = scheme label, 32 bytes."""
    return hkdf_sha256(
        secret.encode("utf-8"), website_id.encode("utf-8"), HKDF_INFO, HKDF_KEY_LEN
    )


def canonical_string(method, path, body_sha256, issued_at, nonce, website_id) -> str:
    """Six newline-joined fields, in the exact server order."""
    return "\n".join(
        [method.upper(), path, body_sha256, str(issued_at), nonce, website_id]
    )


def sign_request(token, website_id, path, body,
                 method="POST", now=None, nonce=None):
    """Return the full header set for one signed `/v1/ingest/*` POST.

    `body` is signed AS GIVEN — pass the exact bytes you will send.
    `path` is the pathname only, INCLUDING `/v1`, no host, no query.
    """
    _, secret = parse_token(token)
    issued_at = int(time()) if now is None else now
    nonce = str(uuid.uuid4()) if nonce is None else nonce
    body_sha256 = sha256_hex(body)
    signing_key = derive_signing_key(secret, website_id)
    canonical = canonical_string(method, path, body_sha256, issued_at, nonce, website_id)
    signature = hmac.new(signing_key, canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "X-Signature": signature,
        "X-Timestamp": str(issued_at),
        "X-Nonce": nonce,
        "X-Body-Sha256": body_sha256,
        # X-Site-Domain / X-Connector-Type / X-Connector-Version / Idempotency-Key
        # are added by the caller (see the scaffold §4.6); they are NOT signed.
    }


def make_checksum(type_: str, url: str, html=None, text=None, json_=None) -> str:
    """Content checksum `sha256:<hex>` — identical content yields identical hash.

    Canonicalize over {type, url, html, text, json} with absent -> null and
    deeply sorted object keys, then sha256. Mirrors the SDK's makeChecksum.
    """
    def canon(v):
        if isinstance(v, list):
            return [canon(x) for x in v]
        if isinstance(v, dict):
            return {k: canon(v[k]) for k in sorted(v)}
        return v

    basis = canon({"type": type_, "url": url, "html": html, "text": text, "json": json_})
    serialized = json.dumps(basis, separators=(",", ":"), ensure_ascii=False, sort_keys=True)
    return "sha256:" + hashlib.sha256(serialized.encode("utf-8")).hexdigest()


# ── Known-answer test vector (generated from @bainquet/connector-sdk) ──────────
# If your port reproduces these EXACT outputs, it is server-compatible.
KAT = {
    "token": "conn_kat123.s3cr3t_known_answer_test_vector_0123456789abcdef",
    "websiteId": "site_kat",
    "path": "/v1/ingest/batch",
    "method": "POST",
    "issuedAt": 1700000000,
    "nonce": "00000000-0000-4000-8000-000000000000",
    "body": '{"website_id":"site_kat","partial":true,"items":[]}',
    "expect_bodySha256": "d457a2e0341130b1428bd8cc2e56726e3094d7955c2aef10141e639b2dec1af4",
    "expect_signingKeyHex": "cc265466fd98500784753c28e80a2d206a0b25f2e8844e135114b425fb321ed5",
    "expect_signature": "46fa0e0420b7f44858f69ffcd5cb30cafa2758faf9585004115babe917759328",
    # checksum(type=page, url=https://example.com/p, text="Hello, world.")
    "expect_checksum": "sha256:4c5aea55bfab69db8ae06d9ab3fb5b15aa6ca759bf61c6923917e857127cde51",
    # checksum over a numeric/boolean json payload (cross-impl float/int/bool agreement)
    "expect_checksum_json": "sha256:eb4f33feafe363d8d6fe3b4a4b00725bb15440a0716b4172525c799f1cc7e004",
}


def selftest() -> int:
    body = KAT["body"].encode("utf-8")
    _, secret = parse_token(KAT["token"])
    key_hex = derive_signing_key(secret, KAT["websiteId"]).hex()
    headers = sign_request(
        KAT["token"], KAT["websiteId"], KAT["path"], body,
        method=KAT["method"], now=KAT["issuedAt"], nonce=KAT["nonce"],
    )
    checksum = make_checksum("page", "https://example.com/p", text="Hello, world.")
    checksum_json = make_checksum(
        "product", "https://example.com/p",
        json_={"price": 16.99, "currency": "EUR", "qty": 3, "inStock": True},
    )
    checks = [
        ("bodySha256", headers["X-Body-Sha256"], KAT["expect_bodySha256"]),
        ("signingKey", key_hex, KAT["expect_signingKeyHex"]),
        ("signature", headers["X-Signature"], KAT["expect_signature"]),
        ("checksum", checksum, KAT["expect_checksum"]),
        ("checksum_json", checksum_json, KAT["expect_checksum_json"]),
    ]
    ok = True
    for name, got, want in checks:
        status = "ok" if got == want else "FAIL"
        if got != want:
            ok = False
        print(f"  [{status}] {name}: {got}")
    print("SELF-TEST PASSED" if ok else "SELF-TEST FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv or len(sys.argv) == 1:
        sys.exit(selftest())
    # Otherwise: sign a body read from stdin against env-provided token/site.
    token = os.environ.get("BAINQUET_CONNECTOR_TOKEN")
    website_id = os.environ.get("BAINQUET_WEBSITE_ID")
    if not token or not website_id:
        print("Set BAINQUET_CONNECTOR_TOKEN and BAINQUET_WEBSITE_ID.", file=sys.stderr)
        sys.exit(2)
    path = sys.argv[1] if len(sys.argv) > 1 else "/v1/ingest/batch"
    body = sys.stdin.buffer.read()
    headers = sign_request(token, website_id, path, body)
    # Print only the NON-secret signing headers (never the Authorization bearer).
    safe = {k: v for k, v in headers.items() if k != "Authorization"}
    print(json.dumps(safe, indent=2))
