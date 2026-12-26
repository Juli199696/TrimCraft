"""Offline unit tests for launcher.auth -- fake transport, no network.

Run:  python3 -m unittest discover -s tests -v    (from trimcraft/)
  or: python3 tests/auth_test.py
"""
import logging
import os
import stat
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from launcher.auth import (  # noqa: E402
    Account,
    AccountStore,
    AuthClient,
    AuthError,
    ClientIdMissingError,
    DeviceCode,
    TransportResponse,
    redact,
)

SECRETS = ["MS_ACCESS_SECRET", "MS_REFRESH_SECRET", "XBL_SECRET",
           "XSTS_SECRET", "MC_SECRET", "DEVICE_CODE_SECRET"]


class FakeTransport:
    """Routes by URL; counts calls per chain step. Returns fake JSON."""

    def __init__(self, pending_first=True):
        self.calls = []
        self.pending_first = pending_first
        self._polled = False

    def __call__(self, method, url, headers=None, data=None, json_body=None,
                 timeout=20):
        self.calls.append((method, url))
        if "devicecode" in url:
            assert data["scope"] == "XboxLive.signin offline_access"
            return TransportResponse(200, {
                "device_code": "DEVICE_CODE_SECRET", "user_code": "ABCD-EFGH",
                "verification_url": "https://www.microsoft.com/link",
                "expires_in": 900, "interval": 1})
        if "oauth2/v2.0/token" in url:
            if data.get("grant_type") == "refresh_token":
                assert data["refresh_token"] == "MS_REFRESH_SECRET"
                return TransportResponse(200, {
                    "access_token": "MS_ACCESS_SECRET",
                    "refresh_token": "MS_REFRESH_SECRET", "expires_in": 3600})
            if self.pending_first and not self._polled:
                self._polled = True
                return TransportResponse(400, {"error": "authorization_pending"})
            return TransportResponse(200, {
                "access_token": "MS_ACCESS_SECRET",
                "refresh_token": "MS_REFRESH_SECRET", "expires_in": 3600})
        if "user.auth.xboxlive.com" in url:
            assert json_body["Properties"]["RpsTicket"] == "d=MS_ACCESS_SECRET"
            return TransportResponse(200, {
                "Token": "XBL_SECRET",
                "DisplayClaims": {"xui": [{"uhs": "USER_HASH"}]}})
        if "xsts.auth.xboxlive.com" in url:
            assert json_body["Properties"]["UserTokens"] == ["XBL_SECRET"]
            return TransportResponse(200, {"Token": "XSTS_SECRET"})
        if "login_with_xbox" in url:
            assert json_body["identityToken"] == "XBL3.0 x=USER_HASH;XSTS_SECRET"
            return TransportResponse(200, {"access_token": "MC_SECRET",
                                           "expires_in": 86400})
        if url.endswith("/minecraft/profile"):
            assert headers["Authorization"] == "Bearer MC_SECRET"
            return TransportResponse(200, {"id": "aabbccddeeff00112233445566778899", "name": "Steve"})
        if "entitlements" in url:
            return TransportResponse(200, {"items": [{"name": "product_minecraft"}]})
        raise AssertionError(f"unexpected URL {url}")


class LogCapture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


class AuthChainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="trimcraft-auth-")
        self.log = LogCapture()
        logger = logging.getLogger("trimcraft.auth")
        logger.addHandler(self.log)
        logger.setLevel(logging.DEBUG)
        self.addCleanup(logger.removeHandler, self.log)
        self.client = AuthClient(client_id="fake-client-id",
                                 transport=FakeTransport(),
                                 sleep=lambda _s: None, now=lambda: 1000.0,
                                 timeout=5)
        self.store = AccountStore(os.path.join(self.tmp, "accounts"))

    def _login(self):
        device = self.client.request_device_code()
        return self.client.login_with_device_code(device)

    def test_full_chain_profile_and_entitlements(self):
        acct = self._login()
        self.assertEqual(acct.profile_id, "aabbccddeeff00112233445566778899")
        self.assertEqual(acct.profile_name, "Steve")
        self.assertEqual(acct.ms_refresh_token, "MS_REFRESH_SECRET")
        self.assertEqual(acct.mc_access_token, "MC_SECRET")
        self.assertEqual(acct.entitlements, [{"name": "product_minecraft"}])
        self.assertGreater(acct.mc_expires_at, 1000.0)

    def test_token_file_is_0600_and_roundtrips(self):
        acct = self._login()
        path = self.store.save(acct)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        loaded = self.store.load("aabbccddeeff00112233445566778899")
        self.assertEqual(loaded.profile_name, "Steve")
        self.assertEqual([a.profile_id for a in self.store.list_accounts()],
                         ["aabbccddeeff00112233445566778899"])

    def test_logs_contain_no_secrets(self):
        self.store.save(self._login())
        joined = "\n".join(self.log.messages)
        for secret in SECRETS:
            self.assertNotIn(secret, joined)

    def test_redact_helper(self):
        text = redact("AccessToken=MC_SECRET Bearer abc.def "
                      "refresh_token: MS_REFRESH_SECRET XBL3.0 x=U;T")
        for secret in ["MC_SECRET", "MS_REFRESH_SECRET", "abc.def"]:
            self.assertNotIn(secret, text)

    def test_refresh_path_and_ensure_valid(self):
        acct = self._login()
        self.store.save(acct)
        # Not expired (expires far future vs fake clock) -> no refresh calls.
        before = len(self.client.transport.calls)
        same = self.client.ensure_valid(acct)
        self.assertIs(same, acct)
        self.assertEqual(len(self.client.transport.calls), before)
        # Expired -> refresh grant used, new account saved.
        acct.mc_expires_at = 0.0
        fresh = self.client.ensure_valid(acct, store=self.store)
        self.assertEqual(fresh.mc_access_token, "MC_SECRET")
        self.assertEqual(fresh.profile_name, "Steve")
        self.assertEqual(self.store.load("aabbccddeeff00112233445566778899").mc_access_token, "MC_SECRET")

    def test_remove_account(self):
        self.store.save(self._login())
        self.assertTrue(self.store.remove("aabbccddeeff00112233445566778899"))
        self.assertFalse(self.store.remove("aabbccddeeff00112233445566778899"))
        self.assertEqual(self.store.list_accounts(), [])

    def test_device_code_uses_verification_uri_from_microsoft(self):
        client = AuthClient("test", transport=lambda *args, **kwargs: TransportResponse(
            200, {"device_code": "code", "user_code": "test-code",
                  "verification_uri": "https://microsoft.com/devicelogin"}))
        self.assertEqual(client.request_device_code().verification_url,
                         "https://microsoft.com/devicelogin")

    def test_xbox_and_minecraft_service_errors_are_actionable(self):
        client = AuthClient("test", transport=lambda *args, **kwargs:
                            TransportResponse(401, {"XErr": 2148916238}))
        with self.assertRaisesRegex(AuthError, "Xbox family settings"):
            client._xsts_token("token")
        client.transport = lambda *args, **kwargs: TransportResponse(403)
        with self.assertRaisesRegex(AuthError, "launcher approval"):
            client._minecraft_token("user", "token")
        client.transport = lambda *args, **kwargs: TransportResponse(404)
        with self.assertRaisesRegex(AuthError, "No Minecraft Java profile"):
            client.fetch_profile("token")

    def test_remove_selected_account_selects_offline(self):
        account = self._login()
        self.store.save(account)
        self.store.select(account.profile_id)
        self.assertEqual(self.store.active_key(), account.profile_id)
        self.assertTrue(self.store.remove(account.profile_id))
        self.assertEqual(self.store.active_key(), "offline")

    def test_missing_client_id_clear_error(self):
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ClientIdMissingError) as ctx:
                AuthClient()
        self.assertIn("approval pending", str(ctx.exception))
        self.assertIn("TRIMCRAFT_MS_CLIENT_ID", str(ctx.exception))

    def test_expired_device_code(self):
        ticks = iter(range(10_000, 20_000))  # clock advances every now() call
        client = AuthClient(client_id="x", transport=FakeTransport(),
                            sleep=lambda _s: None, now=lambda: next(ticks))
        device = DeviceCode("DC", "UC", "https://www.microsoft.com/link", 0, 1)
        with self.assertRaises(AuthError):
            client.poll_for_tokens(device)


if __name__ == "__main__":
    unittest.main(verbosity=2)
