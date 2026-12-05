# Building Secure MCP Servers with FastMCP: demo

Maya brings her own personal agent (Claude Code) to Harbor Bank's MCP server, built with FastMCP and
secured with ThunderID. The talk climbs a risk ladder: the higher the risk, the more ThunderID asks.

| Step | Risk | Control | MCP spec | ThunderID |
|---|---|---|---|---|
| 1 · Identity | low | A token issued for this server, through Maya's own agent | 401 + protected resource metadata, OAuth with PKCE, audience | Personal agent registered by Maya (`sub` = Maya, `act` = her agent), MCP resource server, introspection on every call |
| 2 · Permission | medium | Each tool needs its permission and Maya's consent | 403 `insufficient_scope`, step-up | Tool permissions, consent screen |
| 3 · Intent | high | Maya approves exactly this transfer after a fresh passkey sign-in; over $2,000 is refused | URL elicitation (2025-11-25) | Transfer intent (RAR) with limit and decrease-only, pushed request, passkey sign-in (`acr` = `phr`) the server checks, confirmation page |
| Closing · Audit | after | Every access and every decision is on record | | Audit events: who got access, through which agent, beside the server's own decision log |

The server also checks that an account belongs to the caller (`OnlyYourOwnAccounts`): the bank's own data rule.
The bank screen lists every decision, and each allowed call shows the checks it passed
(`✓ token for this server · ✓ scope transfer · ✓ Maya's account`).

```
demo                 backstage helper: setup, prepare, up, passkey, check, step, audit, restore, suspend, down
server/server.py     the MCP server, one section per check (shown on the slides)
server/steps/        step2.py (no confirmation yet) and step3.py (finished): what server.py is reset to
server/security.py   plumbing: the 403 layer, the approval page and its callback
server/bank.py       the bank's accounts and the decision log
maya/                Claude Code's folder: Harbor Bank persona, only the harbor tools
thunderid/harbor-config.yaml   Harbor Bank's ThunderID config (imported by ./demo prepare)
verify/stage_setup.py          prepare / restore / check / passkey / audit / suspend
.vscode/harbor-bank.code-snippets   the `confirm` snippet that adds step 3 live
recording/tools/     renders the backup recordings used on the slides
```

## Prerequisites

- macOS (Apple silicon or Intel). `./demo setup` downloads the matching ThunderID 2.0.0-m2 build.
- Python 3.11 or newer (macOS's built-in `python3` is too old: `brew install python`), `curl`, `jq`, `openssl`.
- A Mac with Touch ID and a browser that supports passkeys (Chrome or Safari). Step 3's approval uses Maya's
  passkey, in the browser Claude Code opens links in (your default browser).
- [Claude Code](https://code.claude.com/docs) (`claude` on your PATH), signed in.
- VS Code with the `code` command (Command Palette › *Shell Command: Install 'code' command in PATH*).
  `./demo up` opens `server/server.py` in it.

```bash
git clone https://github.com/thiva-k/thunderid-mcp-demo.git
cd thunderid-mcp-demo
```

## One-time setup

```bash
./demo setup                 # Python envs, Playwright's Chromium, ThunderID 2.0.0-m2 download
./demo prepare               # creates ThunderID's local TLS certificate (kept across later prepares)
security add-trusted-cert -r trustRoot -k ~/Library/Keychains/login.keychain-db thunderid/thunderid.cert
(cd maya && claude)          # accept the folder trust prompt once, then /exit
```

The `security` command makes this Mac trust ThunderID's self-signed certificate (it asks for your password; restart
the browser afterwards). Browsers refuse passkeys on a page with a certificate warning, so clicking through the
warning is not enough. The certificate stays the same across `./demo prepare` runs (it is kept in `thunderid/tls/`),
so you do this once. To undo it:
`security delete-certificate -Z "$(openssl x509 -in thunderid/thunderid.cert -noout -fingerprint -sha1 | cut -d= -f2 | tr -d :)" ~/Library/Keychains/login.keychain-db`.

## Before the talk (5 minutes)

```bash
./demo prepare    # fresh ThunderID, Harbor Bank config, Maya's personal agent registered, Claude wired, self-check
./demo up         # MCP server (:8000, reloads on save), bank screen (:8001), and VS Code with server/server.py
./demo passkey    # Maya registers her passkey in your browser: sign in as maya / Maya@1234, then Touch ID (rerun: no-op)
./demo check      # every line must be ✅
```

`prepare` puts `server/server.py` on step 2: every check except the step 3 confirmation, with a marker line
`# ⬇ step 3 goes here` where you add it live. It ends with a self-check that signs in through Maya's agent and
approves a transfer headlessly with a virtual passkey; it never signs Claude Code in, so the first sign-in on stage
is fresh.

`prepare` starts ThunderID from scratch, so it also wipes Maya's passkey: run `./demo passkey` after every
`prepare`. `./demo restore` keeps it. The passkey lives in your browser's passkey store (iCloud Keychain or the
browser profile) for `localhost`; old ones from earlier prepares can be deleted there.

Windows: slides on the projector. One alt-tab away: VS Code (`server/server.py`, large font), a terminal in
`maya/` for Claude Code, a terminal for curl, the browser, and both ThunderID consoles: the Data Plane console
(`https://localhost:8190/console`, `admin` / `admin`) and the Control Plane console (`https://localhost:8195/console`,
`admin` / `admin`).

## Change the server live

The server runs with `uvicorn --reload`, so every save reloads it in about two seconds.

1. Edit `server/server.py` in VS Code and save. For step 3: select the marker line (Home, then Shift+End), type
   `confirm`, press Tab (the repo's VS Code snippet inserts the confirmation block), then save.
2. Watch the reload: `tail -f thunderid/server.log` shows "Application startup complete".
3. In Claude Code: `/exit`, then `claude --continue` (the conversation stays on screen). Claude Code reconnects
   to the reloaded server by itself for ordinary calls, but it shows the bank's confirmation prompt only in a
   session that did not just sign in or reconnect. This one restart, after the step 3 edit, also covers step 2's
   re-sign-in.
4. Ask again.

Rescue: `./demo step 3` puts the finished file in place; `./demo step 2` goes back.

## Live beats (paste-ready)

| Step | Do | Expect |
|---|---|---|
| 1 | Terminal: `curl -si localhost:8000/mcp -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'` | `401` and `www-authenticate: Bearer resource_metadata=..., scope="view_account"`: where to sign in, and the scope to start with |
| 1 | Terminal: `curl -s localhost:8000/.well-known/oauth-protected-resource/mcp \| jq` | `authorization_servers: ["https://localhost:8190"]`, `scopes_supported: ["view_account"]`: where to sign in, and reading only |
| 1 | Terminal in `maya/`: `claude mcp login harbor`. Browser: `maya` / `Maya@1234`; consent "Maya's Claude wants to act for you at Harbor Bank" lists only **view_account**: tick it › Allow | login completes |
| 1 | `claude`, then *Show my account 4821.* | balance |
| 1 | Peek: Data Plane console › Agents › **Personal agents** › Maya's Claude | owner Maya, owner only |
| 2 | Claude: *Transfer $60 from my account 4821 to Jake's account 2231.* | 403, "Re-authenticate now?" › **Re-authenticate in browser** › sign in › tick **transfer** › Allow. The $60 goes through |
| 2 | Peek: Control Plane console › Resource servers › Harbor Bank MCP | one permission per tool |
| 2 | Claude: *Transfer $600 from my account 4821 to Jake's account 2231.* (the typo) | it goes through too; the bank screen shows every check passed. A scope says the agent may transfer, not which transfer |
| 3 | VS Code: select the `# ⬇ step 3 goes here` line (Home, Shift+End), type `confirm`, Tab, Cmd+S. In Claude: `/exit`, then `claude --continue` | server reloads; Claude reconnects with the conversation on screen |
| 3 | Claude: *Transfer $600 from my account 4821 to Jake's account 2231.* (the same typo) › **Accept** (within a minute) | ThunderID's page "Confirm it's you" › **Use passkey** › Touch ID › "Transfer 600 USD from account 4821 to account 2231" › change the amount to **60** › **Allow** › "Approved. The transfer is going through."; Claude: $60 went through instead of $600. Bank screen: `✓ confirmed with passkey` |
| 3 | Peek: Control Plane console › Intents › Transfer | $2,000 limit, Maya can only lower |
| Close | Terminal: `./demo audit` | one timeline: ThunderID's audit events (consents, tokens issued to Maya's Claude for Maya, the bank's approvals) beside Harbor Bank's ALLOW / DENY / WAIT decisions |

Why only `view_account` at first: the server advertises only what reading needs (`scopes_supported`), as the MCP
spec's scope-minimization guidance recommends. Maya asked for her balance, so that is all her agent holds; when she
asks it to pay Jake, it asks for `transfer` at that moment (step-up), like an app asking for the camera the first
time you use it.

Optional: **Deny** on the approval page ("Not approved. No money was moved."), or ask for $5,000: ThunderID refuses it before Maya is asked, and
Claude says so ("ThunderID refused this transfer before asking Maya (invalid_authorization_details)").

Why a passkey for approvals only: signing the agent in (steps 1 and 2) uses Maya's password; moving money needs a
phishing-resistant sign-in on her own device, which her agent cannot use. Harbor's server asks for it in the
approval request (`acr_values=phr`, `max_age=0`) and checks the approval's ID token itself (`acr` = `phr`,
`auth_time` after the request): if none of the requested `acr_values` is configured for the app, ThunderID uses
the app's own list instead of refusing, so the server does not rely on it.

## Between run-throughs

```bash
./demo restore    # balances back, Maya's agent active, consent cleared, Claude signs in fresh next time, passkey kept
./demo check
```

`./demo audit` starts its timeline after the last `prepare`, `restore` or `check`, so their own sign-ins stay out.

Try suspension yourself (not part of the talk): `./demo suspend` suspends Maya's agent (or Data Plane console ›
Agents › Personal agents › Maya's Claude › Actions › Suspend); her agent's next call fails because every token is
checked with ThunderID on each call. `./demo restore` brings the agent back.

## If something fails on stage

Each live demo has a recording slide right after it: if a live beat fails, play that recording and keep talking (press → to skip it when the live beat worked).

| Symptom | Fix |
|---|---|
| `./demo check` shows ❌ | Follow the fix it prints; when in doubt `./demo prepare && ./demo up && ./demo passkey` (about two minutes) |
| Claude says harbor needs sign-in at the first beat | Expected: that is the first beat. `/mcp` › harbor › Authenticate |
| Consent screen has no ticks | Personal agents start with every tool unticked; tick what the beat says |
| Approval prompt gone from Claude Code | It times out if left; ask the transfer again |
| Approval page says passkeys aren't supported, or shows a certificate warning | This Mac doesn't trust ThunderID's certificate: run the `security add-trusted-cert` command from One-time setup, restart the browser |
| Touch ID finds no passkey for `localhost` | Run `./demo passkey` (needed after every `prepare`). If it says Maya already has one (ThunderID still lists an old one), run `./demo passkey again` |
| Approval refused with "not confirmed with a passkey", "not confirmed just now", "didn't match this request" or "couldn't verify Maya's sign-in" | The server's own checks on the approval's ID token; `thunderid/server.log` has an `approval refused:` line with the `acr` and `auth_time` it saw. For the passkey one, check the harbor-bank app still has `acrValues: [phr]` |
| Escape twice opened "Rewind" | Escape once to leave it |
