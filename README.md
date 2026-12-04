# Building Secure MCP Servers with FastMCP: demo

Maya brings her own personal agent (Claude Code) to Harbor Bank's MCP server, built with FastMCP and
secured with ThunderID. The talk climbs a risk ladder: the higher the risk, the more ThunderID asks.

| Step | Risk | Control | MCP spec | ThunderID |
|---|---|---|---|---|
| 1 · Connect and read | low | A token issued for this server, through Maya's own agent | 401 + protected resource metadata, OAuth with PKCE, audience | Personal agent registered by Maya (`sub` = Maya, `act` = her agent), MCP resource server, introspection on every call |
| 2 · Ask for more when needed | medium | Each tool needs its permission and Maya's consent | 403 `insufficient_scope`, step-up | Tool permissions, consent screen |
| 3 · Confirm each transfer | high | Maya confirms exactly this transfer; over $2,000 is refused | URL elicitation (2025-11-25) | Transfer intent (RAR) with limit and decrease-only, pushed request, confirmation page |
| 4 · Revoke | any time | Suspend the agent; its tokens stop at once | | Agent suspend, token revocation |

The server also checks that an account belongs to the caller (`OnlyYourOwnAccounts`): the bank's own data rule.

```
demo                 backstage helper: setup, prepare, up, check, restore, step, suspend, down
server/server.py     the MCP server, one section per check (shown on the slides)
server/steps/        step2.py (no confirmation yet) and step3.py (finished): what server.py is reset to
server/security.py   plumbing: the 403 layer, the approval page and its callback
server/bank.py       the bank's accounts and the decision log
maya/                Claude Code's folder: Harbor Bank persona, only the harbor tools
thunderid/harbor-config.yaml   Harbor Bank's ThunderID config (imported by ./demo prepare)
verify/stage_setup.py          prepare / restore / check / suspend
.vscode/harbor-bank.code-snippets   the `confirm` snippet that adds step 3 live
recording/tools/     renders the backup recordings used on the slides
```

## Prerequisites

- macOS (Apple silicon or Intel). `./demo setup` downloads the matching ThunderID 2.0.0-m2 build.
- Python 3.10 or newer, `curl`, `jq`, `openssl`.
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
cd maya && claude            # accept the folder trust prompt once, then /exit
open https://localhost:8190/gate   # trust the self-signed certificate once in your browser
```

## Before the talk (5 minutes)

```bash
./demo prepare    # fresh ThunderID, Harbor Bank config, Maya's personal agent registered, Claude wired, self-check
./demo up         # MCP server (:8000, reloads on save), bank screen (:8001), and VS Code with server/server.py
./demo check      # every line must be ✅
```

`prepare` puts `server/server.py` on step 2: every check except the step 3 confirmation, with a marker line
`# ⬇ step 3 goes here` where you add it live. It ends with a self-check that signs in through Maya's agent and
opens a confirmation page headlessly; it never signs Claude Code in, so the first sign-in on stage is fresh.

Windows: slides on the projector. One alt-tab away: VS Code (`server/server.py`, large font), a terminal in
`maya/` for Claude Code, a terminal for curl, the browser, and the Data Plane console
(`https://localhost:8190/console`, `admin` / `admin`).

## Change the server live

The server runs with `uvicorn --reload`, so every save reloads it in about two seconds.

1. Edit `server/server.py` in VS Code and save. For step 3: on the marker line type `confirm`, press Tab
   (the repo's VS Code snippet inserts the confirmation block), then save.
2. Watch the reload: `tail -f thunderid/server.log` shows "Application startup complete".
3. In Claude Code: `/exit`, then `claude --continue` (the conversation stays on screen). Claude Code reconnects
   to the reloaded server by itself for ordinary calls, but it shows the bank's confirmation prompt only in a
   session that did not just sign in or reconnect, so restart it after step 2's step-up and after this edit.
4. Ask again.

Rescue: `./demo step 3` puts the finished file in place; `./demo step 2` goes back.

## Live beats (paste-ready)

| Step | Do | Expect |
|---|---|---|
| 1 | Terminal: `curl -si localhost:8000/mcp -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'` | `401` and `www-authenticate: Bearer resource_metadata=...` |
| 1 | Terminal: `curl -s localhost:8000/.well-known/oauth-protected-resource/mcp \| jq` | `authorization_servers: ["https://localhost:8190"]`, `scopes_supported: ["view_account"]`: where to sign in, and reading only |
| 1 | Terminal in `maya/`: `claude mcp login harbor`. Browser: `maya` / `Maya@1234`; consent "Maya's Claude wants to access your resources on your behalf" lists only **view_account**: tick it › Allow | login completes |
| 1 | `claude`, then *Show my account 4821.* | balance |
| 1 | Peek: Data Plane console › Agents › **Personal agents** › Maya's Claude | owner Maya, owner only |
| 2 | Claude: *Transfer $60 from my account 4821 to Jake's account 2231.* | 403, "Re-authenticate now?" › **Re-authenticate in browser** › sign in › tick **transfer** › Allow. The $60 goes through |
| 2 | Peek: Control Plane console › Resource servers › Harbor Bank MCP | one permission per tool |
| 2 | Claude: *Transfer $600 from my account 4821 to Jake's account 2231.* (the typo) | it goes through too: a scope says the agent may transfer, not which transfer |
| 3 | VS Code: on `# ⬇ step 3 goes here` type `confirm`, Tab, Cmd+S. In Claude: `/exit`, then `claude --continue` | server reloads; Claude reconnects with the conversation on screen |
| 3 | Claude: *Transfer $60 from my account 4821 to Jake's account 2231.* › **Accept** (within a minute) | ThunderID's page: sign in, "Transfer 60 USD from account 4821 to account 2231" › **Allow** › "Approved. The transfer is going through."; Claude: sent $60 |
| 3 | Claude: *Transfer $600 from my account 4821 to Jake's account 2231.* › **Accept** | approval page › **Deny** › "Not approved. No money was moved." |
| 3 | Peek: Control Plane console › Intents › Transfer | $2,000 limit, Maya can only lower |
| 4 | Data Plane console › Agents › Personal agents › Maya's Claude › Actions › **Suspend**, note "Access revoked at the customer's request" | banner "Suspended" |
| 4 | Claude: *Show my account 4821.* | fails: harbor needs sign-in again |

Why only `view_account` at first: the server advertises only what reading needs (`scopes_supported`), as the MCP
spec's scope-minimization guidance recommends. Maya asked for her balance, so that is all her agent holds; when she
asks it to pay Jake, it asks for `transfer` at that moment (step-up), like an app asking for the camera the first
time you use it.

Optional: lower an amount on the approval page, or ask for $5,000 (ThunderID refuses it).

## Between run-throughs

```bash
./demo restore    # balances back, Maya's agent unsuspended, Claude signs in fresh next time (~10 s)
./demo check
```

`./demo suspend` rehearses the last beat without the console.

## If something fails on stage

Each live beat has its recording on the next slide: click forward and keep talking.

| Symptom | Fix |
|---|---|
| `./demo check` shows ❌ | Follow the fix it prints; when in doubt `./demo prepare && ./demo up` (about a minute) |
| Claude says harbor needs sign-in at the first beat | Expected: that is the first beat. `/mcp` › harbor › Authenticate |
| Consent screen has no ticks | Personal agents start with every tool unticked; tick what the beat says |
| Approval prompt gone from Claude Code | It times out if left; ask the transfer again |
| Escape twice opened "Rewind" | Escape once to leave it |
