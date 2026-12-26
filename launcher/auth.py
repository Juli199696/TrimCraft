"""Legitimate Microsoft device-code auth for TrimCraft (structure/impl).

AUTHENTICATION INPUT NOTES (read before enabling on device)
-----------------------------------------------------------
* Client ID: this module contains NO client ID and must never gain a
  hard-coded one (least of all a third party's). The Azure app registration
  for TrimCraft must be created/approved by the project owner with the
  "consumers" account type and the XboxLive.signin + offline_access scopes.
  Until that approval exists, set env ``TRIMCRAFT_MS_CLIENT_ID`` (or pass
  ``client_id=``); if unset, :class:`AuthClient` raises
  :class:`ClientIdMissingError` saying the application approval is pending.
  That error is the intended, honest failure mode -- not a bug.
* Flow (all first-party Microsoft / Minecraft Services endpoints, the same
  chain every legitimate third-party launcher uses):
    1. POST login.microsoftonline.com/consumers/oauth2/v2.0/devicecode
       (scope: XboxLive.signin offline_access) -> user_code + device_code
    2. User approves at microsoft.com/devicelogin on phone/PC (UI screen).
    3. Poll .../oauth2/v2.0/token (device_code grant) -> MS access+refresh
    4. POST user.auth.xboxlive.com/user/authenticate (RpsTicket = MS token)
    5. POST xsts.auth.xboxlive.com/xsts/authorize (XBL token -> XSTS token)
    6. POST api.minecraftservices.com/authentication/login_with_xbox
    7. GET  api.minecraftservices.com/minecraft/profile  (+ entitlements)
  Refresh repeats 4-7 using the stored MS refresh token (step 3' grant).
* Never copy tokens from an official launcher, a browser, or another user.
  Tokens here come only from the user's own sign-in above.
* Storage: ``AccountStore`` writes one JSON file per account, mode 0600,
  directory 0700, written atomically (temp file + os.replace). WARNING:
  if the store path lives on FAT/exFAT (SD card shared with muOS), POSIX
  permissions are NOT enforced there and 0600 is best-effort only -- the
  store logs a warning when the resulting mode is group/other-readable.
  Prefer a store path on internal storage / under the game dir on-device.
  No encryption is attempted (stdlib-only constraint); 0600 + path choice
  is the protection, same as most launchers.
* Logging: REDACTED by design. This module logs steps and HTTP statuses
  only -- never tokens, device codes, user codes, or Authorization values.
  Error bodies from Microsoft are reduced to their OAuth ``error`` code.

Unit-testable by design: every HTTP call goes through an injectable
``transport`` callable; tests inject a fake and run the full chain offline.
"""
from __future__ import annotations

import json
import logging
import os
import re
import stat
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

log = logging.getLogger("trimcraft.auth")

DEVICECODE_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/devicecode"
TOKEN_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/token"
XBL_AUTH_URL = "https://user.auth.xboxlive.com/user/authenticate"
XSTS_AUTH_URL = "https://xsts.auth.xboxlive.com/xsts/authorize"
MC_LOGIN_URL = "https://api.minecraftservices.com/authentication/login_with_xbox"
MC_PROFILE_URL = "https://api.minecraftservices.com/minecraft/profile"
MC_ENTITLEMENTS_URL = "https://api.minecraftservices.com/entitlements/minecraft"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
SCOPE = "XboxLive.signin offline_access"
ENV_CLIENT_ID = "TRIMCRAFT_MS_CLIENT_ID"

_SECRET_KEY_RE = re.compile(
    r"(access_token|refresh_token|id_token|device_code|authorization|"
    r"rps ?ticket|identity ?token|xbl3\.0)", re.IGNORECASE)


def redact(text: str) -> str:
    """Strip anything token-shaped from a string before logging/display."""
    text = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+", r"\1<redacted>", text)
    text = re.sub(r"(?i)(access_?token|refresh_?token|device_code|id_token)"
                  r"(\s*[=:]\s*)[^\s\"',}]+", r"\1\2<redacted>", text)
    text = re.sub(r"XBL3\.0 x=[^;\s\"']+;[^\"'\s]+", "XBL3.0 x=<redacted>;<redacted>", text)
    return text


class AuthError(RuntimeError):
    """Any auth-chain failure; message is safe to show/log (no secrets)."""


def _xsts_error(code) -> AuthError:
    hints = {2148916233: "Create an Xbox profile for this Microsoft account.",
             2148916235: "Xbox Live is unavailable in this account region.",
             2148916236: "The Xbox account requires age verification.",
             2148916237: "The Xbox account requires age verification.",
             2148916238: "Check Xbox family settings for this child account."}
    return AuthError(f"Xbox sign-in failed ({code}). {hints.get(code, '')}".strip())


class ClientIdMissingError(AuthError):
    def __init__(self):
        super().__init__(
            "Microsoft application approval pending: no client ID configured. "
            f"Set env {ENV_CLIENT_ID} (or pass client_id=) to the TrimCraft "
            "Azure app registration client ID before sign-in can work.")


@dataclass
class TransportResponse:
    status: int
    body: dict = field(default_factory=dict)
    text: str = ""


def urllib_transport(method, url, headers=None, data=None, json_body=None,
                     timeout=20) -> TransportResponse:
    """Default real transport (stdlib urllib). Tests inject a fake instead."""
    headers = dict(headers or {})
    payload = None
    if json_body is not None:
        payload = json.dumps(json_body).encode()
        headers.setdefault("Content-Type", "application/json")
    elif data is not None:
        payload = urllib.parse.urlencode(data).encode()
        headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=payload, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return TransportResponse(resp.status, _json_or(raw), raw)
    except urllib.error.HTTPError as exc:  # non-2xx still carries a JSON body
        raw = exc.read().decode("utf-8", "replace")
        return TransportResponse(exc.code, _json_or(raw), raw)


def _json_or(raw: str) -> dict:
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except (ValueError, TypeError):
        return {}


@dataclass
class DeviceCode:
    device_code: str          # secret-ish: never logged
    user_code: str            # shown on the handheld screen only
    verification_url: str
    expires_in: int
    interval: int


@dataclass
class Account:
    profile_id: str = ""
    profile_name: str = ""
    ms_refresh_token: str = ""     # long-lived; the only durable secret
    mc_access_token: str = ""      # short-lived (~hours-days)
    mc_expires_at: float = 0.0     # epoch seconds
    entitlements: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"profile_id": self.profile_id, "profile_name": self.profile_name,
                "ms_refresh_token": self.ms_refresh_token,
                "mc_access_token": self.mc_access_token,
                "mc_expires_at": self.mc_expires_at,
                "entitlements": self.entitlements}

    @classmethod
    def from_dict(cls, d: dict) -> "Account":
        return cls(profile_id=d.get("profile_id", ""),
                   profile_name=d.get("profile_name", ""),
                   ms_refresh_token=d.get("ms_refresh_token", ""),
                   mc_access_token=d.get("mc_access_token", ""),
                   mc_expires_at=float(d.get("mc_expires_at", 0.0)),
                   entitlements=list(d.get("entitlements", [])))


class AccountStore:
    """One 0600 JSON file per account under ``directory`` (param, not baked in).

    FAT/exFAT note: chmod is attempted but the filesystem may ignore it; if
    the file ends up group/other-readable we log a clear warning (and expose
    ``warnings``) rather than pretending it is private.
    """

    def __init__(self, directory: str):
        self.directory = directory
        self.warnings: list[str] = []

    def _path_for(self, key: str) -> str:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", key) or "account"
        return os.path.join(self.directory, safe + ".json")

    def _ensure_dir(self) -> None:
        os.makedirs(self.directory, exist_ok=True)
        try:
            os.chmod(self.directory, 0o700)
        except OSError:
            pass

    def save(self, account: Account) -> str:
        key = account.profile_id or account.profile_name
        if not key:
            raise AuthError("cannot store account: no profile id or name")
        self._ensure_dir()
        path = self._path_for(key)
        fd, tmp = tempfile.mkstemp(dir=self.directory, prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                try:
                    os.fchmod(fh.fileno(), 0o600)
                except OSError:
                    pass
                json.dump(account.to_dict(), fh, indent=1)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        try:
            mode = stat.S_IMODE(os.stat(path).st_mode)
            if mode & 0o077:
                msg = (f"WARNING: token file {os.path.basename(path)} is mode "
                       f"{oct(mode)} (group/other-readable). This filesystem "
                       "(FAT/exFAT?) does not enforce 0600 -- store accounts "
                       "on internal storage if available.")
                self.warnings.append(msg)
                log.warning("%s", msg)
        except OSError:
            pass
        return path

    def load(self, key: str) -> Account | None:
        path = self._path_for(key)
        if not os.path.isfile(path):
            return None
        with open(path, "r", encoding="utf-8") as fh:
            return Account.from_dict(json.load(fh))

    def list_accounts(self) -> list[Account]:
        if not os.path.isdir(self.directory):
            return []
        out = []
        for name in sorted(os.listdir(self.directory)):
            if name.endswith(".json") and not name.startswith("."):
                try:
                    with open(os.path.join(self.directory, name),
                              "r", encoding="utf-8") as fh:
                        out.append(Account.from_dict(json.load(fh)))
                except (OSError, ValueError, TypeError, AttributeError):
                    continue
        return out

    def active_key(self) -> str | None:
        try:
            with open(os.path.join(self.directory, ".active"), encoding="utf-8") as handle:
                return handle.read().strip()
        except FileNotFoundError:
            return None

    def select(self, key: str) -> None:
        self._ensure_dir()
        fd, temp = tempfile.mkstemp(dir=self.directory, prefix=".active-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(key + "\n")
            os.replace(temp, os.path.join(self.directory, ".active"))
        finally:
            if os.path.exists(temp):
                os.unlink(temp)

    def remove(self, key: str) -> bool:
        path = self._path_for(key)
        if os.path.isfile(path):
            os.unlink(path)
            if self.active_key() == key:
                self.select("offline")
            log.info("auth: removed saved account")
            return True
        return False


class AuthClient:
    """Device-code chain. ``transport``/``sleep``/``now`` are injectable."""

    def __init__(self, client_id: str | None = None, transport=None,
                 sleep=time.sleep, now=time.time, timeout=20):
        self.client_id = client_id or os.environ.get(ENV_CLIENT_ID, "") or None
        if not self.client_id:
            raise ClientIdMissingError()
        self.transport = transport or urllib_transport
        self.sleep = sleep
        self.now = now
        self.timeout = timeout

    # -- low-level helpers (status/error-code logging only) ----------------
    def _post(self, url, step, data=None, json_body=None, headers=None):
        log.info("auth: %s -> POST %s", step, urllib.parse.urlsplit(url).netloc)
        resp = self.transport("POST", url, headers=headers or {},
                              data=data, json_body=json_body, timeout=self.timeout)
        log.info("auth: %s <- HTTP %d", step, resp.status)
        if resp.status >= 400:
            if url == MC_LOGIN_URL and resp.status == 403:
                raise AuthError("Minecraft Services rejected this app (403). Verify Minecraft launcher approval.")
            xerr = (resp.body or {}).get("XErr")
            if url == XSTS_AUTH_URL and isinstance(xerr, int):
                raise _xsts_error(xerr)
            err = (resp.body or {}).get("error", "") or "http_error"
            # OAuth error codes are safe; full bodies are not logged.
            code = err if isinstance(err, str) and re.fullmatch(r"[a-zA-Z0-9_]+", err) else "http_error"
            raise AuthError(f"{step} failed: HTTP {resp.status} ({code})")
        return resp.body or {}

    def _get(self, url, step, token):
        log.info("auth: %s -> GET %s", step, urllib.parse.urlsplit(url).netloc)
        resp = self.transport("GET", url,
                              headers={"Authorization": f"Bearer {token}"},
                              timeout=self.timeout)
        log.info("auth: %s <- HTTP %d", step, resp.status)
        if resp.status >= 400:
            if url == MC_PROFILE_URL and resp.status == 404:
                raise AuthError("No Minecraft Java profile found. Check the account and create a Java profile.")
            raise AuthError(f"{step} failed: HTTP {resp.status}")
        return resp.body or {}

    # -- step 1: device code ------------------------------------------------
    def request_device_code(self) -> DeviceCode:
        body = self._post(DEVICECODE_URL, "devicecode request",
                          data={"client_id": self.client_id, "scope": SCOPE})
        try:
            return DeviceCode(
                device_code=body["device_code"], user_code=body["user_code"],
                verification_url=(body.get("verification_uri") or body.get("verification_url")
                                  or "https://www.microsoft.com/link"),
                expires_in=int(body.get("expires_in", 900)),
                interval=int(body.get("interval", 5)))
        except KeyError as exc:
            raise AuthError(f"devicecode response missing field {exc}") from exc

    # -- step 3: poll for tokens --------------------------------------------
    def poll_for_tokens(self, device: DeviceCode, on_poll=None) -> dict:
        """Poll until approved. ``on_poll(attempt)`` hook for UI status text."""
        interval = max(1, device.interval)
        deadline = self.now() + device.expires_in
        attempt = 0
        while True:
            if self.now() > deadline:
                raise AuthError("device code expired before approval "
                                "(HTTP timeout waiting for user sign-in)")
            attempt += 1
            if on_poll:
                on_poll(attempt)
            log.info("auth: token poll attempt %d", attempt)
            resp = self.transport(
                "POST", TOKEN_URL, headers={},
                data={"grant_type": DEVICE_GRANT, "client_id": self.client_id,
                      "device_code": device.device_code},
                timeout=self.timeout)
            body = resp.body or {}
            if resp.status == 200 and body.get("access_token"):
                log.info("auth: token poll succeeded (HTTP 200)")
                return body
            err = body.get("error", "")
            if err == "authorization_pending":
                self.sleep(interval)
                continue
            if err == "slow_down":
                interval += 5
                self.sleep(interval)
                continue
            if err == "expired_token":
                raise AuthError("device code expired (expired_token)")
            if err == "access_denied":
                raise AuthError("user declined sign-in (access_denied)")
            raise AuthError(f"token poll failed: HTTP {resp.status} ({err or 'unknown'})")

    def refresh_ms_token(self, refresh_token: str) -> dict:
        body = self._post(TOKEN_URL, "token refresh",
                          data={"grant_type": "refresh_token",
                                "client_id": self.client_id,
                                "refresh_token": refresh_token, "scope": SCOPE})
        if not body.get("access_token"):
            raise AuthError("token refresh failed: no access_token in response")
        return body

    # -- steps 4-6: XBL -> XSTS -> Minecraft ---------------------------------
    def _xbl_token(self, ms_access_token: str) -> tuple[str, str]:
        body = self._post(XBL_AUTH_URL, "xbox live authenticate", json_body={
            "Properties": {"AuthMethod": "RPS",
                           "SiteName": "user.auth.xboxlive.com",
                           "RpsTicket": f"d={ms_access_token}"},
            "RelyingParty": "http://auth.xboxlive.com",
            "TokenType": "JWT"})
        try:
            token = body["Token"]
            uhs = body["DisplayClaims"]["xui"][0]["uhs"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AuthError("xbox live authenticate: malformed response") from exc
        return token, uhs

    def _xsts_token(self, xbl_token: str) -> str:
        body = self._post(XSTS_AUTH_URL, "xsts authorize", json_body={
            "Properties": {"SandboxId": "RETAIL", "UserTokens": [xbl_token],
                           "TokenType": "JWT"},
            "RelyingParty": "rp://api.minecraftservices.com/",
            "TokenType": "JWT"})
        xerr = body.get("XErr")
        if xerr is not None:
            raise _xsts_error(xerr)
        token = body.get("Token")
        if not token:
            raise AuthError("xsts authorize: no Token in response")
        return token

    def _minecraft_token(self, user_hash: str, xsts_token: str) -> dict:
        body = self._post(MC_LOGIN_URL, "minecraft login_with_xbox", json_body={
            "identityToken": f"XBL3.0 x={user_hash};{xsts_token}"})
        if not body.get("access_token"):
            raise AuthError("minecraft login: no access_token in response")
        return body

    # -- step 7: profile / entitlements ---------------------------------------
    def fetch_profile(self, mc_token: str) -> dict:
        return self._get(MC_PROFILE_URL, "minecraft profile", mc_token)

    def fetch_entitlements(self, mc_token: str) -> list:
        try:
            body = self._get(MC_ENTITLEMENTS_URL, "minecraft entitlements", mc_token)
        except AuthError:
            log.info("auth: entitlements fetch failed; continuing with profile only")
            return []
        items = body.get("items")
        return items if isinstance(items, list) else []

    # -- whole chains ----------------------------------------------------------
    def _finish(self, ms_tokens: dict, prior: Account | None) -> Account:
        ms_access = ms_tokens["access_token"]
        user_hash, xsts_token = self._xbl_and_xsts(ms_access)
        mc = self._minecraft_token(user_hash, xsts_token)
        account = Account(
            profile_id="", profile_name="",
            ms_refresh_token=ms_tokens.get("refresh_token") or
                             (prior.ms_refresh_token if prior else ""),
            mc_access_token=mc["access_token"],
            mc_expires_at=self.now() + int(mc.get("expires_in", 0)))
        profile = self.fetch_profile(account.mc_access_token)
        account.profile_id = str(profile.get("id", ""))
        account.profile_name = str(profile.get("name", ""))
        if not re.fullmatch(r"[a-fA-F0-9]{32}", account.profile_id) or not account.profile_name:
            raise AuthError("Minecraft Services returned an invalid Java profile.")
        account.entitlements = self.fetch_entitlements(account.mc_access_token)
        log.info("auth: sign-in chain complete (profile fetched: %s)",
                 bool(account.profile_id))
        return account

    def _xbl_and_xsts(self, ms_access_token: str) -> tuple[str, str]:
        xbl_token, uhs = self._xbl_token(ms_access_token)
        return uhs, self._xsts_token(xbl_token)

    def login_with_device_code(self, device: DeviceCode, on_poll=None) -> Account:
        """Full first sign-in: poll -> XBL -> XSTS -> MC -> profile."""
        tokens = self.poll_for_tokens(device, on_poll=on_poll)
        return self._finish(tokens, prior=None)

    def refresh_account(self, account: Account) -> Account:
        """Rotate MS refresh token, then re-run XBL/XSTS/MC chain."""
        if not account.ms_refresh_token:
            raise AuthError("cannot refresh: no stored refresh token "
                            "(account must sign in again with device code)")
        tokens = self.refresh_ms_token(account.ms_refresh_token)
        fresh = self._finish(tokens, prior=account)
        # Preserve identity if profile endpoint hiccuped mid-refresh.
        fresh.profile_id = fresh.profile_id or account.profile_id
        fresh.profile_name = fresh.profile_name or account.profile_name
        return fresh

    def ensure_valid(self, account: Account, store: AccountStore | None = None,
                     skew_s: float = 60.0) -> Account:
        """Refresh only if the MC token is expired/expiring; else return as-is."""
        if account.mc_access_token and account.mc_expires_at - self.now() > skew_s:
            return account
        log.info("auth: minecraft token expired/expiring; refreshing")
        fresh = self.refresh_account(account)
        if store is not None:
            store.save(fresh)
        return fresh
