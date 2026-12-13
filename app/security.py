"""Security helpers: Fernet encryption, path traversal guard, Bearer token, and optional PIN auth."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Cookie, HTTPException, Request, status

from app import config

_FERNET_PREFIX = "fernet:"
_SESSION_COOKIE = "nas_hub_session"
_SESSION_TTL_SECONDS = 7 * 24 * 3600


def _ensure_fernet() -> Fernet:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    key_path = config.KEY_PATH
    if key_path.exists():
        key_bytes = key_path.read_bytes().strip()
    else:
        key_bytes = Fernet.generate_key()
        key_path.write_bytes(key_bytes)
        if os.name == "posix":
            try:
                os.chmod(key_path, 0o600)
            except OSError:
                pass
    return Fernet(key_bytes)


def encrypt_secret(plaintext: Optional[str]) -> str:
    """Encrypt a secret string with Fernet, returning empty string for empty input."""
    if not plaintext:
        return ""
    f = _ensure_fernet()
    token = f.encrypt(plaintext.encode("utf-8")).decode("ascii")
    return f"{_FERNET_PREFIX}{token}"


def decrypt_secret(ciphertext: Optional[str]) -> str:
    """Decrypt a Fernet-encrypted secret string."""
    if not ciphertext:
        return ""
    if not ciphertext.startswith(_FERNET_PREFIX):
        return ciphertext
    raw = ciphertext[len(_FERNET_PREFIX) :]
    f = _ensure_fernet()
    try:
        return f.decrypt(raw.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Unable to decrypt stored credential") from exc


def normalize_rel_path(rel_path: Optional[str]) -> str:
    """Normalize a relative POSIX/SMB/WebDAV path and reject traversal attempts."""
    if not rel_path:
        return ""
    if "\x00" in rel_path:
        raise ValueError("Invalid path: null byte")
    cleaned = rel_path.replace("\\", "/").strip()
    if cleaned.startswith("/") or (len(cleaned) >= 2 and cleaned[1] == ":"):
        cleaned_stripped = cleaned.lstrip("/")
        if len(cleaned_stripped) >= 2 and cleaned_stripped[1] == ":":
            raise ValueError("Invalid path: drive letter not allowed")
        cleaned = cleaned_stripped
    parts = [p for p in cleaned.split("/") if p not in ("", ".")]
    for part in parts:
        if part == ".." or "\x00" in part:
            raise ValueError("Invalid path: traversal not allowed")
    return "/".join(parts)


def safe_join_root(root_path: str | Path, rel_path: Optional[str]) -> Path:
    """Safely join rel_path under root_path, preventing directory traversal."""
    if rel_path is None:
        rel_path = ""
    if "\x00" in rel_path:
        raise ValueError("Invalid path")
    norm_input = rel_path.replace("\\", "/").strip()
    if len(norm_input) >= 2 and norm_input[1] == ":":
        raise ValueError("Invalid path")
    # Reject explicit leading slash if it looks like an absolute path escape when joined
    parts = [p for p in norm_input.lstrip("/").split("/") if p not in ("", ".")]
    for part in parts:
        if part == "..":
            raise ValueError("Invalid path")

    root_real = os.path.realpath(str(root_path))
    candidate = os.path.join(root_real, *parts) if parts else root_real
    target_real = os.path.realpath(candidate)

    cmp_root = os.path.normcase(root_real)
    cmp_target = os.path.normcase(target_real)
    try:
        common = os.path.commonpath([cmp_root, cmp_target])
    except ValueError as exc:
        raise ValueError("Invalid path") from exc
    if common != cmp_root:
        raise ValueError("Invalid path")
    return Path(target_real)


def hash_pin(pin: str, salt_hex: Optional[str] = None) -> str:
    """Hash a PIN with PBKDF2-SHA256 and random salt."""
    if not pin or len(pin) < 4:
        raise ValueError("PIN must be at least 4 characters")
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, 120_000)
    return f"pbkdf2_sha256${salt.hex()}${digest.hex()}"


def verify_pin(pin: str, stored_hash: str) -> bool:
    """Verify a PIN against a stored PBKDF2-SHA256 hash."""
    if not pin or not stored_hash or "$" not in stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    expected = hash_pin(pin, salt_hex=parts[1])
    return hmac.compare_digest(expected, stored_hash)


def sign_session_token(signing_key: str, ttl_seconds: int = _SESSION_TTL_SECONDS) -> str:
    """Create an HMAC-signed session token."""
    exp = int(time.time()) + ttl_seconds
    nonce = secrets.token_urlsafe(12)
    payload = f"{exp}.{nonce}".encode("ascii")
    sig = hmac.new(signing_key.encode("utf-8"), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload + b"." + sig).decode("ascii")


def verify_session_token(token: Optional[str], signing_key: str) -> bool:
    """Verify an HMAC-signed session token and check expiry."""
    if not token or not signing_key:
        return False
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii"))
        parts = raw.split(b".", 2)
        if len(parts) != 3:
            return False
        exp_bytes, nonce_bytes, sig = parts
        exp = int(exp_bytes.decode("ascii"))
        if exp < int(time.time()):
            return False
        payload = exp_bytes + b"." + nonce_bytes
        expected_sig = hmac.new(signing_key.encode("utf-8"), payload, hashlib.sha256).digest()
        return hmac.compare_digest(sig, expected_sig)
    except Exception:
        return False


def verify_bearer_token(provided: Optional[str], expected: str) -> bool:
    """Constant-time Bearer token comparison."""
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.strip(), expected.strip())


def extract_token_from_request(request: Request) -> Optional[str]:
    """Extract Bearer token from Authorization header or ?token= query parameter."""
    auth_header = request.headers.get("authorization") or ""
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    q_token = request.query_params.get("token")
    if q_token:
        return q_token.strip()
    return None


def require_web_auth(
    request: Request,
    nas_hub_session: Optional[str] = Cookie(default=None, alias=_SESSION_COOKIE),
) -> None:
    """FastAPI dependency enforcing Web PIN session or valid Bearer API token when PIN is enabled."""
    from app import db

    pin_hash = db.get_setting("pin_hash")
    if not pin_hash:
        return

    # Also allow API callers presenting valid Bearer token
    api_token = db.get_setting("mcp_api_token") or ""
    provided_token = extract_token_from_request(request)
    if provided_token and verify_bearer_token(provided_token, api_token):
        return

    signing_key = db.get_setting("session_signing_key") or ""
    if verify_session_token(nas_hub_session, signing_key):
        return

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="需要 PIN 验证",
    )
