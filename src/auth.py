"""
Pure Standard-Library Authentication & Signed Session Token Module.

Uses:
  - PBKDF2-HMAC-SHA256 with per-user 16-byte random salt (200,000 iterations)
  - Constant-time verification via hmac.compare_digest
  - Signed expiring HMAC-SHA256 bearer tokens (JWT-style compact format)

Zero external dependencies. Never logs secrets or raw passwords.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any, Dict, Optional

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TOKEN_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days
PBKDF2_ITERATIONS = 200_000
_DEFAULT_SECRET_FILE = Path("outputs/.secret_key")


def load_secret_key(secret_file: Optional[Path] = None) -> bytes:
    """Loads FINMATCH_SECRET_KEY from env or generates/persists a CSPRNG secret."""
    env_key = os.getenv("FINMATCH_SECRET_KEY", "").strip()
    if env_key:
        return env_key.encode("utf-8")
    path = secret_file or _DEFAULT_SECRET_FILE
    try:
        if path.exists():
            raw = path.read_text(encoding="utf-8").strip()
            if len(raw) >= 32:
                return raw.encode("utf-8")
        path.parent.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_hex(32)
        path.write_text(generated, encoding="utf-8")
        return generated.encode("utf-8")
    except Exception:
        return secrets.token_bytes(32)


def validate_registration(name: str, email: str, password: str) -> Optional[str]:
    clean_name = (name or "").strip()
    clean_email = (email or "").strip().lower()
    if len(clean_name) < 2:
        return "Name must be at least 2 characters."
    if not EMAIL_RE.match(clean_email):
        return "Please enter a valid email address."
    if len(password or "") < 8:
        return "Password must be at least 8 characters."
    return None


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${base64.urlsafe_b64encode(salt).decode()}${base64.urlsafe_b64encode(digest).decode()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, iters_s, salt_b64, hash_b64 = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iters = int(iters_s)
        salt = base64.urlsafe_b64decode(salt_b64.encode())
        expected = base64.urlsafe_b64decode(hash_b64.encode())
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64d(s: str) -> bytes:
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode((s + pad).encode("ascii"))


def create_access_token(
    user: Dict[str, Any],
    secret_key: bytes,
    ttl_seconds: int = TOKEN_TTL_SECONDS,
) -> str:
    header = _b64e(json.dumps({"alg": "HS256", "typ": "FMT"}, separators=(",", ":")).encode())
    payload_dict = {
        "sub": str(user["id"]),
        "email": user["email"],
        "name": user["name"],
        "iat": int(time.time()),
        "exp": int(time.time()) + int(ttl_seconds),
    }
    payload = _b64e(json.dumps(payload_dict, separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = _b64e(hmac.new(secret_key, signing_input, hashlib.sha256).digest())
    return f"{header}.{payload}.{sig}"


def verify_access_token(token: str, secret_key: bytes) -> Optional[Dict[str, Any]]:
    try:
        parts = token.strip().split(".")
        if len(parts) != 3:
            return None
        header, payload, sig = parts
        signing_input = f"{header}.{payload}".encode("ascii")
        expected_sig = _b64e(hmac.new(secret_key, signing_input, hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected_sig):
            return None
        claims = json.loads(_b64d(payload).decode("utf-8"))
        if int(claims.get("exp", 0)) < int(time.time()):
            return None
        return claims
    except Exception:
        return None
