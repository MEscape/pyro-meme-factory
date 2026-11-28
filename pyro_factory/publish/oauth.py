"""Official Google OAuth 2.0 Desktop App authentication and OS-protected secret storage for YouTube Data API v3.

Security properties:
- No API keys or OAuth client secrets are ever hardcoded or committed to source control.
- Credentials and OAuth tokens are stored under `runtime/` (gitignored) and encrypted with Windows DPAPI
  (`CryptProtectData`) on Windows so only the current Windows user account can decrypt them; on non-Windows
  platforms files are restricted to mode 0600.
- Uses RFC 8252 loopback OAuth 2.0 flow (`http://127.0.0.1:<ephemeral_port>/callback`) with PKCE S256.
"""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import hashlib
import html
import http.server
import json
import logging
import os
import secrets
import sys
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from pyro_factory.config import resolve

log = logging.getLogger("pyro_factory")

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
REVOKE_ENDPOINT = "https://oauth2.googleapis.com/revoke"

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]

SETUP_GUIDE_STEPS = [
    "1. Open Google Cloud Console (https://console.cloud.google.com/) and create or select a project (e.g. 'Pyro Meme Factory').",
    "2. Go to APIs & Services → Library, search for 'YouTube Data API v3', and click Enable.",
    "3. Go to Google Auth Platform / OAuth consent screen → Audience: choose External, fill App Name & your email, and add your Google account under Test Users.",
    "4. Go to APIs & Services → Credentials → + Create Credentials → OAuth client ID → Application type: Desktop app.",
    "5. Download the JSON file (client_secret_....json) and import it below — or paste your Client ID and Client Secret directly.",
    "6. Click 'Connect YouTube Channel' to authorize your channel in Chrome. Tokens are encrypted with Windows DPAPI in runtime/.",
]


class OAuthError(Exception):
    """Raised when Google OAuth configuration, authorization, or token refresh fails."""


@dataclass
class OAuthClientConfig:
    client_id: str
    client_secret: str
    project_id: str = ""
    auth_uri: str = AUTH_ENDPOINT
    token_uri: str = TOKEN_ENDPOINT


@dataclass
class OAuthToken:
    access_token: str
    refresh_token: str = ""
    expires_at: float = 0.0
    scope: str = ""
    token_type: str = "Bearer"

    @property
    def expired(self) -> bool:
        return not self.access_token or time.time() >= (self.expires_at - 90)


# ------------------------------------------------------------------ DPAPI / OS-protected secret storage
class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_protect(raw: bytes) -> bytes:
    if sys.platform != "win32":
        return b"PLAIN:" + raw
    buf = ctypes.create_string_buffer(raw, len(raw))
    blob_in = _DATA_BLOB(len(raw), buf)
    blob_out = _DATA_BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(blob_in), "PyroMemeFactory", None, None, None, 0x01, ctypes.byref(blob_out)
    ):
        raise OAuthError("Windows DPAPI encryption failed.")
    try:
        return b"DPAPI:" + ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def _dpapi_unprotect(blob: bytes) -> bytes:
    if blob.startswith(b"PLAIN:"):
        return blob[6:]
    if not blob.startswith(b"DPAPI:"):
        return blob
    if sys.platform != "win32":
        raise OAuthError("Encrypted Windows DPAPI secret cannot be decrypted on this OS.")
    data = blob[6:]
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = _DATA_BLOB(len(data), buf)
    blob_out = _DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, None, None, None, 0x01, ctypes.byref(blob_out)
    ):
        raise OAuthError("Could not decrypt stored OAuth secret (re-import credentials or reconnect YouTube).")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def _secret_dir(cfg: dict) -> Path:
    p = resolve(cfg, "database").parent / "secrets"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _write_secret(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload).encode("utf-8")
    enc = _dpapi_protect(raw)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(enc)
    if sys.platform != "win32":
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _read_secret(path: Path) -> dict | None:
    if not path.is_file():
        return None
    raw = _dpapi_unprotect(path.read_bytes())
    return json.loads(raw.decode("utf-8"))


# ------------------------------------------------------------------ Client Credentials & Token Persistence
def client_config_path(cfg: dict) -> Path:
    return _secret_dir(cfg) / "youtube_oauth_client.bin"


def tokens_store_path(cfg: dict) -> Path:
    return _secret_dir(cfg) / "youtube_oauth_tokens.bin"


def parse_client_secret_json(path_or_text: Path | str) -> OAuthClientConfig:
    """Parse an official Google Cloud Console downloaded client_secret_*.json file."""
    p = Path(path_or_text)
    raw = p.read_text(encoding="utf-8") if p.exists() and p.is_file() else str(path_or_text)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise OAuthError(f"Invalid JSON file: {e}") from e
    body = data.get("installed") or data.get("web") or data
    cid = str(body.get("client_id") or "").strip()
    csec = str(body.get("client_secret") or "").strip()
    if not cid:
        raise OAuthError("JSON does not contain a valid 'client_id' (download a Desktop app OAuth client from Google Cloud Console).")
    return OAuthClientConfig(
        client_id=cid,
        client_secret=csec,
        project_id=str(body.get("project_id") or ""),
        auth_uri=str(body.get("auth_uri") or AUTH_ENDPOINT),
        token_uri=str(body.get("token_uri") or TOKEN_ENDPOINT),
    )


def save_client_config(cfg: dict, client: OAuthClientConfig) -> None:
    if not client.client_id.strip():
        raise OAuthError("OAuth Client ID cannot be empty.")
    _write_secret(
        client_config_path(cfg),
        {
            "client_id": client.client_id.strip(),
            "client_secret": client.client_secret.strip(),
            "project_id": client.project_id.strip(),
            "auth_uri": client.auth_uri or AUTH_ENDPOINT,
            "token_uri": client.token_uri or TOKEN_ENDPOINT,
        },
    )


def load_client_config(cfg: dict) -> OAuthClientConfig | None:
    """Load saved encrypted OAuth client credentials (or fallback to env vars YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET)."""
    data = _read_secret(client_config_path(cfg))
    if data and data.get("client_id"):
        return OAuthClientConfig(
            client_id=data["client_id"],
            client_secret=data.get("client_secret", ""),
            project_id=data.get("project_id", ""),
            auth_uri=data.get("auth_uri", AUTH_ENDPOINT),
            token_uri=data.get("token_uri", TOKEN_ENDPOINT),
        )
    env_id = os.environ.get("YOUTUBE_CLIENT_ID", "").strip()
    env_sec = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
    if env_id:
        return OAuthClientConfig(client_id=env_id, client_secret=env_sec)
    return None


def clear_client_config(cfg: dict) -> None:
    client_config_path(cfg).unlink(missing_ok=True)


def _load_all_tokens(cfg: dict) -> dict[str, dict]:
    return _read_secret(tokens_store_path(cfg)) or {}


def save_channel_token(cfg: dict, channel_id: str, token: OAuthToken) -> None:
    store = _load_all_tokens(cfg)
    store[channel_id] = {
        "access_token": token.access_token,
        "refresh_token": token.refresh_token,
        "expires_at": token.expires_at,
        "scope": token.scope,
        "token_type": token.token_type,
    }
    _write_secret(tokens_store_path(cfg), store)


def load_channel_token(cfg: dict, channel_id: str) -> OAuthToken | None:
    d = _load_all_tokens(cfg).get(channel_id)
    if not d:
        return None
    return OAuthToken(
        access_token=d.get("access_token", ""),
        refresh_token=d.get("refresh_token", ""),
        expires_at=float(d.get("expires_at") or 0.0),
        scope=d.get("scope", ""),
        token_type=d.get("token_type", "Bearer"),
    )


def delete_channel_token(cfg: dict, channel_id: str) -> None:
    store = _load_all_tokens(cfg)
    if channel_id in store:
        del store[channel_id]
        _write_secret(tokens_store_path(cfg), store)


# ------------------------------------------------------------------ PKCE + Loopback Authorization Flow
def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_authorization_url(client: OAuthClientConfig, redirect_uri: str, state: str, code_challenge: str, scopes: list[str] | None = None) -> str:
    params = {
        "client_id": client.client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes or SCOPES),
        "access_type": "offline",
        "prompt": "consent select_account",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return f"{client.auth_uri}?{urllib.parse.urlencode(params)}"


def exchange_code_for_token(
    client: OAuthClientConfig,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    post_fn=None,
) -> OAuthToken:
    poster = post_fn or requests.post
    payload = {
        "client_id": client.client_id,
        "code": code,
        "code_verifier": code_verifier,
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri,
    }
    if client.client_secret:
        payload["client_secret"] = client.client_secret
    resp = poster(client.token_uri, data=payload, timeout=30)
    if not resp.ok:
        detail = _extract_oauth_error(resp)
        raise OAuthError(f"Token exchange failed ({resp.status_code}): {detail}")
    d = resp.json()
    return OAuthToken(
        access_token=d["access_token"],
        refresh_token=d.get("refresh_token", ""),
        expires_at=time.time() + int(d.get("expires_in", 3600)),
        scope=d.get("scope", ""),
        token_type=d.get("token_type", "Bearer"),
    )


def refresh_access_token(client: OAuthClientConfig, token: OAuthToken, post_fn=None) -> OAuthToken:
    if not token.refresh_token:
        raise OAuthError("No refresh token stored — please reconnect your YouTube channel.")
    poster = post_fn or requests.post
    payload = {
        "client_id": client.client_id,
        "refresh_token": token.refresh_token,
        "grant_type": "refresh_token",
    }
    if client.client_secret:
        payload["client_secret"] = client.client_secret
    resp = poster(client.token_uri, data=payload, timeout=30)
    if not resp.ok:
        detail = _extract_oauth_error(resp)
        raise OAuthError(f"Token refresh failed ({resp.status_code}): {detail}")
    d = resp.json()
    return OAuthToken(
        access_token=d["access_token"],
        refresh_token=d.get("refresh_token") or token.refresh_token,
        expires_at=time.time() + int(d.get("expires_in", 3600)),
        scope=d.get("scope") or token.scope,
        token_type=d.get("token_type", "Bearer"),
    )


def get_valid_access_token(cfg: dict, channel_id: str, post_fn=None) -> str:
    """Return a valid Bearer access token for `channel_id`, refreshing automatically if expired."""
    client = load_client_config(cfg)
    if client is None:
        raise OAuthError("Google OAuth client credentials are not configured. Import client_secret.json in Settings.")
    tok = load_channel_token(cfg, channel_id)
    if tok is None:
        raise OAuthError("Selected YouTube channel is not connected. Authorize it in Settings → YouTube Integration.")
    if not tok.expired:
        return tok.access_token
    refreshed = refresh_access_token(client, tok, post_fn=post_fn)
    save_channel_token(cfg, channel_id, refreshed)
    return refreshed.access_token


def revoke_token(token_str: str, post_fn=None) -> bool:
    if not token_str:
        return False
    poster = post_fn or requests.post
    try:
        r = poster(REVOKE_ENDPOINT, params={"token": token_str}, timeout=15)
        return r.ok
    except Exception:
        return False


def authorize_interactive(
    client: OAuthClientConfig,
    *,
    timeout_sec: int = 180,
    cancel: threading.Event | None = None,
    open_browser: Callable[[str], object] = webbrowser.open,
    on_url: Callable[[str], None] | None = None,
    post_fn=None,
) -> OAuthToken:
    """Run the official RFC 8252 loopback OAuth 2.0 flow in a local HTTP callback server and return tokens."""
    state = secrets.token_urlsafe(24)
    verifier, challenge = _pkce_pair()
    result: dict[str, str] = {}
    done = threading.Event()

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = urllib.parse.parse_qs(parsed.query)
            if qs.get("state", [""])[0] != state:
                result["error"] = "OAuth state mismatch (CSRF protection triggered)."
            elif "error" in qs:
                result["error"] = qs["error"][0]
            elif "code" in qs:
                result["code"] = qs["code"][0]
            else:
                result["error"] = "Missing authorization code."
            ok = "code" in result
            msg = (
                "Pyro Meme Factory connected to YouTube! You can close this browser tab."
                if ok
                else f"Authorization failed: {html.escape(result.get('error', 'unknown'))}"
            )
            body = (
                f"<!doctype html><html><body style='font-family:Segoe UI,sans-serif;background:#0e1014;color:#e8eaf0;"
                f"display:flex;align-items:center;justify-content:center;height:100vh;margin:0'>"
                f"<div style='background:#14171c;padding:28px 36px;border-radius:12px;border:1px solid #262b34;max-width:460px;text-align:center'>"
                f"<h2 style='margin-top:0;color:{'#3ec56f' if ok else '#e5484d'}'>{'Connected!' if ok else 'Authorization Error'}</h2>"
                f"<p>{msg}</p></div></body></html>"
            ).encode("utf-8")
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            done.set()

        def log_message(self, format, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/callback"
    auth_url = build_authorization_url(client, redirect_uri, state, challenge)

    server.timeout = 0.5
    if on_url:
        on_url(auth_url)
    open_browser(auth_url)

    deadline = time.time() + timeout_sec
    try:
        while not done.is_set():
            if cancel and cancel.is_set():
                raise OAuthError("YouTube authorization cancelled.")
            if time.time() >= deadline:
                raise OAuthError("Timed out waiting for Google OAuth sign-in in browser.")
            server.handle_request()
    finally:
        server.server_close()

    if "error" in result:
        raise OAuthError(f"Google OAuth returned error: {result['error']}")
    return exchange_code_for_token(client, result["code"], redirect_uri, verifier, post_fn=post_fn)


def _extract_oauth_error(resp) -> str:
    try:
        j = resp.json()
        err = j.get("error_description") or j.get("error") or str(j)
        return str(err)[:240]
    except Exception:
        return (resp.text or "")[:240]
