"""Cryptographic primitives, password hashing, JWT tokens, and login rate limiting."""

from __future__ import annotations

import base64
import os
import secrets
import subprocess
import threading
import time
from collections import OrderedDict, deque
from pathlib import Path
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MIN_PASSWORD_LENGTH = 8
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def restrict_file_permissions(path: Path) -> None:
    """Restrict a sensitive file to owner-only read/write (best-effort on Windows)."""
    if os.name == "nt":
        user = os.environ.get("USERNAME", "").strip()
        if user:
            try:
                subprocess.run(
                    [
                        "icacls",
                        str(path),
                        "/inheritance:r",
                        "/grant:r",
                        f"{user}:(R,W)",
                        "*S-1-5-18:(F)",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                )
            except Exception:
                pass
    else:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def load_or_create_secret(path: Path, nbytes: int = 32) -> bytes:
    """Load a hex-encoded secret key from disk, generating one with restricted permissions if absent."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        raw = path.read_text(encoding="ascii").strip()
        if raw:
            data = bytes.fromhex(raw)
            if len(data) != nbytes:
                raise ValueError(f"Secret file {path} expected {nbytes} bytes, got {len(data)}")
            return data
    data = secrets.token_bytes(nbytes)
    write_restricted_text(path, data.hex() + "\n")
    return data


def write_restricted_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with os.fdopen(os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600),
                   "w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    restrict_file_permissions(tmp)
    os.replace(tmp, path)
    restrict_file_permissions(path)


class KeyCipher:
    """AES-256-GCM envelope for encrypting per-user bound API sub-keys at rest."""

    def __init__(self, master_key: bytes) -> None:
        if len(master_key) != 32:
            raise ValueError("AES-256-GCM master key must be exactly 32 bytes")
        self._aead = AESGCM(master_key)

    @staticmethod
    def _aad(user_id: str) -> bytes:
        return f"qj-ich-hub:bound-key:v1:{user_id}".encode("utf-8")

    def encrypt(self, user_id: str, plaintext: str) -> str:
        nonce = os.urandom(12)
        ct = self._aead.encrypt(nonce, plaintext.encode("utf-8"), self._aad(user_id))
        return base64.urlsafe_b64encode(nonce + ct).decode("ascii")

    def decrypt(self, user_id: str, token: str) -> str:
        blob = base64.urlsafe_b64decode(token.encode("ascii"))
        if len(blob) < 28:
            raise ValueError("Encrypted key payload is truncated")
        nonce, ct = blob[:12], blob[12:]
        return self._aead.decrypt(nonce, ct, self._aad(user_id)).decode("utf-8")


class PasswordManager:
    """Argon2id password hasher & verifier."""

    def __init__(self) -> None:
        self._hasher = PasswordHasher()

    def hash(self, password: str) -> str:
        if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
        return self._hasher.hash(password)

    def verify(self, password_hash: str, password: str) -> bool:
        if not password_hash or not isinstance(password, str):
            return False
        try:
            return bool(self._hasher.verify(password_hash, password))
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, password_hash: str) -> bool:
        try:
            return self._hasher.check_needs_rehash(password_hash)
        except Exception:
            return False


class TokenManager:
    """HS256 JWT issuer and validator for short-lived access and revocable refresh tokens."""

    def __init__(self, secret: bytes, *, access_ttl_s: int, refresh_ttl_s: int) -> None:
        if len(secret) < 32:
            raise ValueError("JWT secret must be at least 32 bytes")
        self._secret = secret
        self.access_ttl_s = access_ttl_s
        self.refresh_ttl_s = refresh_ttl_s

    def issue_access(self, user: dict[str, Any], sid: str) -> tuple[str, int]:
        now = int(time.time())
        exp = now + self.access_ttl_s
        payload = {
            "sub": user["id"],
            "sid": sid,
            "username": user["username"],
            "role": user["role"],
            "tv": int(user["token_version"]),
            "mcp": bool(user["must_change_password"]),
            "typ": "access",
            "jti": secrets.token_urlsafe(12),
            "iat": now,
            "exp": exp,
        }
        return jwt.encode(payload, self._secret, algorithm="HS256"), exp

    def issue_refresh(self, user: dict[str, Any], sid: str) -> tuple[str, str, int]:
        now = int(time.time())
        exp = now + self.refresh_ttl_s
        jti = secrets.token_urlsafe(18)
        payload = {
            "sub": user["id"],
            "sid": sid,
            "tv": int(user["token_version"]),
            "typ": "refresh",
            "jti": jti,
            "iat": now,
            "exp": exp,
        }
        return jwt.encode(payload, self._secret, algorithm="HS256"), jti, exp

    def decode(self, token: str, *, expected_type: str) -> dict[str, Any]:
        payload = jwt.decode(
            token,
            self._secret,
            algorithms=["HS256"],
            options={"require": ["exp", "sub", "typ", "jti", "tv", "sid"]},
        )
        if payload.get("typ") != expected_type:
            raise jwt.InvalidTokenError(f"Expected token type {expected_type!r}")
        return payload


class LoginRateLimiter:
    """Thread-safe sliding-window in-memory rate limiter."""

    def __init__(self, max_attempts: int, window_s: int, max_entries: int = 10000) -> None:
        self.max_attempts = max_attempts
        self.window_s = window_s
        self.max_entries = max_entries
        self._lock = threading.Lock()
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()

    def _expire(self, now: float) -> None:
        # Buckets are ordered by last failure, so one pass clears all expired identities.
        while self._buckets:
            first = next(iter(self._buckets.values()))
            if first[-1] > now - self.window_s:
                break
            self._buckets.popitem(last=False)

    def check(self, key: str) -> bool:
        with self._lock:
            now = time.monotonic()
            self._expire(now)
            dq = self._buckets.get(key)
            if not dq:
                return True
            while dq and dq[0] <= now - self.window_s:
                dq.popleft()
            return len(dq) < self.max_attempts

    def record_failure(self, key: str) -> None:
        with self._lock:
            now = time.monotonic()
            self._expire(now)
            dq = self._buckets.setdefault(key, deque(maxlen=self.max_attempts))
            dq.append(now)
            self._buckets.move_to_end(key)
            if len(self._buckets) > self.max_entries:
                self._buckets.popitem(last=False)

    def reset(self, key: str) -> None:
        with self._lock:
            self._buckets.pop(key, None)


def sanitize_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula injection in exported CSV cells."""
    if value is None:
        return ""
    s = str(value)
    if s and (s[0] in _CSV_FORMULA_PREFIXES or s.lstrip(" ")[0:1] in _CSV_FORMULA_PREFIXES):
        return "'" + s
    return s
