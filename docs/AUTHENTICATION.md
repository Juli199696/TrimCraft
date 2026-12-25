# AUTHENTICATION — Microsoft account for Minecraft Java on muOS (TrimCraft)

Date: 2026-12-25. Tags: **[Src]** · **[Local]** · **[Speculation]**.
**Hard rule from brief: never copy another launcher's client-id or tokens.** This doc describes architecture only.

## 1. The blocker: third-party approval (read this first)

- Mojang/Microsoft require **approval for third-party launchers** to call the Minecraft
  Services API: official article “Third-Party Minecraft Launcher Approval”
  [Src: https://help.minecraft.net/hc/en-us/articles/16254801392141] (page body did not
  render in fetch 2026-12-25; corroborated by two independent sources below).
- Mechanics, per minecraft-launcher-lib docs: you register an **Azure AD app** (client-id,
  redirect URI, *no client secret* for public clients), then **apply for permission** via
  Mojang's form; new apps without approval get **403 from `api.minecraftservices.com`**,
  and the library raises `AzureAppNotPermitted` [Src:
  https://minecraft-launcher-lib.readthedocs.io/en/latest/tutorial/microsoft_login.html;
  https://wiki.vg/Microsoft_Authentication_Scheme — “new created Azure Apps must apply…
  using this form… will return a 403”].
- Apps created **before** this change keep working without approval [Src: readthedocs above] —
  which is why old launchers still function; it does **not** transfer to a new client-id.

**Status 2026 [Src: above + Prism issues]:** PrismLauncher uses its own registered
client-id, offers a settings field only so users can supply *their own*
[Src: https://prismlauncher.org/wiki/help-pages/apis/ “Set this if you want to use your
own client ID”]; requests to reuse Prism's id are refused/redirected to own registration
[Src: https://github.com/PrismLauncher/PrismLauncher/issues/6471,
https://github.com/PrismLauncher/PrismLauncher/issues/6267 (third-party hardcoding Prism's
id flagged), discussion https://github.com/orgs/PrismLauncher/discussions/5474].
XMCL likewise registers its own app and drives MSAL itself (§3) — **its id is not ours to use.**

### What the user (device owner) must do — checklist

1. Create a Microsoft Azure AD application (tenant **consumers**), platform: *Mobile and
   desktop applications* (needed for device-code/loopback), scopes `XboxLive.signin`,
   `XboxLive.offline_access` [Src: wiki.vg; Prism MSADeviceCodeStep.cpp scope string
   https://raw.githubusercontent.com/PrismLauncher/PrismLauncher/develop/launcher/minecraft/auth/steps/MSADeviceCodeStep.cpp].
2. Submit Mojang's third-party-launcher permission form with that client-id
   [Src: help article 16254801392141 (URL above)].
3. Wait for approval; until then, online login will fail with 403 while offline mode (§5)
   remains usable. **This is an external, human-gated blocker — code cannot bypass it.**
4. Hand TrimCraft *only* the client-id + redirect URI (public values, no secret exists
   for this flow). Never share refresh/access tokens with us/developers.

## 2. Device-code flow (the right flow for a handheld with no browser)

Selected because TrimUI has no browser and typing a long redirect URL is hostile.
Prism implements exactly this; steps [Src: MSADeviceCodeStep.cpp above;
https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-device-code]:

1. `POST https://login.microsoftonline.com/consumers/oauth2/v2.0/devicecode`
   with `client_id`, `scope=XboxLive.SignIn XboxLive.offline_access`
   → returns `device_code`, `user_code`, `verification_uri`, `expires_in`, `interval`.
2. **User** opens `verification_uri` (microsoft.com/link) on phone/PC, enters `user_code`,
   signs in and consents. (XMCL UX: “visit microsoft.com/link, enter the 8-digit code”
   [Src: https://xmcl.app/en/guide/microsoft-login-issues].)
3. Poll `POST …/oauth2/v2.0/token` with `grant_type=urn:ietf:params:oauth:grant-type:device_code`,
   `client_id`, `device_code` at `interval` until success / expiry timer
   [Src: MSADeviceCodeStep.cpp `authenticateUser()`]. Handle `authorization_pending` /
   `slow_down` by continuing to poll; abort on `expires_in`.
4. Microsoft access token → **Xbox Live**: `POST https://user.auth.xboxlive.com/user/authenticate`
   (`AuthMethod=RPS`, `RpsTicket=d=<token>`, RelyingParty `auth.xboxlive.com`) → XBL token + `uhs`.
5. **XSTS for Minecraft**: `POST https://xsts.auth.xboxlive.com/xsts/authorize`
   (SandboxId `RETAIL`, RelyingParty `rp://api.minecraftservices.com/`) → XSTS token.
   Error mapping: XErr 2148916233 no Xbox account; …238 child-account/family;
   …235/236/237 region/adult-verification [Src: https://wiki.vg/Microsoft_Authentication_Scheme].
6. **Minecraft**: `POST https://api.minecraftservices.com/authentication/login_with_xbox`
   `{"identityToken":"XBL3.0 x=<uhs>;<xsts>"}` → MC access token (~24 h) [Src: wiki.vg].
7. Verify ownership: `GET /entitlements/mcstore` (Bearer) — empty `items` = no Java license
   (Bedrock-only purchases and Game Pass edge cases behave differently) [Src: wiki.vg;
   XMCL guide Bedrock-vs-Java table]. Then `GET /minecraft/profile` → uuid + username [Src: wiki.vg].
8. Refresh later: `POST …/token` with `grant_type=refresh_token` (+ offline_access scope)
   [Src: minecraft-launcher-lib `complete_refresh` docs]. On `invalid_grant`, force re-login.

Alternative (desktop launchers): auth-code + PKCE with loopback/`xmcl://` redirect
[Src: XMCL DeepWiki/devdocs below] — unnecessary complexity on device; keep code path
only if we later add a desktop companion for token minting (then transfer by file, user-mediated).

## 3. How XMCL / Prism actually do it (architecture, not values)

- **XMCL**: `MicrosoftAccountSystem` + `MicrosoftOAuthClient` (MSAL, token caching,
  Windows WAM broker), protocol handler `xmcl://launcher/auth` *or* device-code option,
  tokens encrypted at rest via `UserTokenStorage` (Electron `safeStorage`), refresh
  before JVM launch [Src: https://deepwiki.com/Voxelum/x-minecraft-launcher/5-user-authentication;
  commit history https://github.com/Voxelum/x-minecraft-launcher]. Its core lib
  deliberately does **not** implement step 1 (MS token acquisition) — “you need msal-node/
  msal-browser yourself” [Src: https://xmcl.app/en/core/user]. Electron stack ⇒ not portable to muOS.
- **Prism**: own Azure client-id (`Application::getMSAClientID()`), device-code +
  auth-code steps in C++/Qt, GPL-3.0 [Src: MSADeviceCodeStep.cpp; Application.h
  https://raw.githubusercontent.com/PrismLauncher/PrismLauncher/develop/launcher/Application.h].
  Reference implementation for the *polling/state machine*, not code to vendor (GPL).

## 4. Secure storage design for muOS filesystem

Threat model (honest): single-user handheld, removable SD card, no keychain/TPM documented.
Any on-device key is extractable by whoever holds the card ⇒ encryption-at-rest here is
**theft-of-casual-files protection, not a vault**. Design accordingly:

- Store only: `client_id` (public), `refresh_token`, profile `{name, uuid}` under
  `TrimCraft/conf/auth.json`, file mode **0600**, directory **0700**, created with
  `O_CREAT|O_EXCL` semantics; never log tokens (redact in logs/app.log).
- Encrypt `refresh_token` with a device-local 256-bit key in `conf/.key` (0600) using
  AES-GCM/ChaCha20-Poly1305 from Python stdlib-available libs — **flag:** stdlib has no
  AEAD; use `cryptography` if present on muOS Python else store plaintext-0600 and
  document weaker guarantee [Speculation: check on-device Python packages first].
- Access token: memory-only, refreshed via refresh_token at launch; never persisted.
- UI: “Sign in” shows user_code + verification URI + countdown; “Sign out” wipes
  `conf/auth.json` + `.key`. Setting screen shows account name only.
- If SD2 holds app data, same file; exports/backups of TrimCraft folder must warn that
  `conf/` contains a credential equivalent to the user's Minecraft session.

## 5. Offline mode (ships regardless of approval)

- Legacy PortMaster scripts launch with `--username PM --accessToken 0 --userType msa`
  **[Local/Src: Dia2809 .start files]**. minecraft-launcher-lib has the equivalent
  `generate_test_options()` with explicit warning: test-only, publishing a buy-bypass is illegal
  [Src: https://minecraft-launcher-lib.readthedocs.io/en/stable/ (docs home)].
- TrimCraft offline mode: username = configurable “Player”, token `0`, uuid derived
  offline-style. Works: single-player, LAN *only if server offline-mode=true*. Fails:
  premium servers, realms, skin servers. Label the UI “Offline (not signed in)” unambiguously.
- Signed-in mode must engage the moment a valid token exists; never silently fall back
  to offline username on a premium server (confusing demo-mode bugs, cf. XMCL guide).

## 6. Current status (2026-12-25)

- **Unsigned/offline:** works today for legacy versions **[Local]**.
- **Device-code code path:** spec-complete above; implementation gated on (1) user
  registering Azure app, (2) Mojang approval. Until both, expect step-6 403 and surface
  that exact error in UI (“app not approved — see AUTHENTICATION.md”) rather than a generic failure.
- Child/region XSTS errors (step 5) are account-side; show XErr text, don't retry-loop.
