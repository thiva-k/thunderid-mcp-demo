"""Harbor Bank's data and the decision log the demo server shares.

Kept out of server.py on purpose: what the audience reads there is only the MCP and security code.
This module holds the in-memory bank and prints one coloured line per tool call.
"""

import json
import os
import re
import time
from contextvars import ContextVar
from pathlib import Path

from dotenv import load_dotenv
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware import Middleware

HERE = Path(__file__).resolve().parent
SCREEN = HERE.parent / "screen"  # read by the bank screen
ENV_FILE = HERE / ".env"
STATE = HERE / ".bank-state.json"  # balances survive server reloads; ./demo restore resets them


def settings() -> os._Environ:
    """server/.env, read again on every use (./demo prepare and ./demo restore write it)."""
    load_dotenv(ENV_FILE, override=True)
    return os.environ


# The bank's customer records. Each links to the customer's ThunderID user ID (the token's sub),
# which the bank copies from the ThunderID console when the customer signs up for online banking.
CUSTOMERS = {
    "maya": {"name": "Maya Chen", "user_id_setting": "MAYA_USER_ID"},
    "daniel": {"name": "Daniel Wright"},
    "jake": {"name": "Jake Miller"},
}

ACCOUNTS = {
    "4821": {"customer": "maya", "holder": "Maya Chen", "kind": "Everyday", "balance": 5420.18,
             "history": ["-$84.20 City Power", "-$12.50 Bean There Cafe", "+$2,950.00 Salary"]},
    "7730": {"customer": "maya", "holder": "Maya Chen", "kind": "Savings", "balance": 12050.00,
             "history": ["+$500.00 From 4821", "+$18.40 Interest"]},
    "5590": {"customer": "daniel", "holder": "Daniel Wright", "kind": "Everyday", "balance": 8210.55,
             "history": ["-$1,200.00 Rent", "+$4,100.00 Salary"]},
    "2231": {"customer": "jake", "holder": "Jake Miller", "kind": "Everyday", "balance": 940.10,
             "history": ["-$120.00 Luigi's Pizzeria"]},
    "6666": {"customer": None, "holder": "External account", "kind": "External", "balance": 0.00,
             "history": []},
}


def user_id_of(customer: str | None) -> str | None:
    setting = CUSTOMERS.get(customer or "", {}).get("user_id_setting")
    return (settings().get(setting) or None) if setting else None


def exists(account_no: str) -> bool:
    return account_no in ACCOUNTS


def owner_of(account_no: str) -> str | None:
    """The ThunderID user ID of the customer who owns this account."""
    return user_id_of(ACCOUNTS.get(account_no, {}).get("customer"))


def username_of(user_id: str) -> str | None:
    """The ThunderID username of a linked customer (their bank customer handle)."""
    return next((c for c in CUSTOMERS if user_id and user_id_of(c) == user_id), None)


def describe(account_no: str) -> str:
    a = ACCOUNTS[account_no]
    recent = "; ".join(a["history"][:3]) or "no activity"
    return f"{a['kind']} account {account_no} ({a['holder']}): balance ${a['balance']:,.2f}. Recent: {recent}"


def move(from_account: str, to_account: str, amount: float) -> str:
    src, dst = ACCOUNTS[from_account], ACCOUNTS[to_account]
    if amount <= 0:
        raise ToolError("The amount must be more than zero.")
    if amount > src["balance"]:
        raise ToolError(f"Account {from_account} doesn't have ${amount:,.2f}.")
    src["balance"] -= amount
    dst["balance"] += amount
    src["history"].insert(0, f"-${amount:,.2f} To {to_account} ({dst['holder']})")
    dst["history"].insert(0, f"+${amount:,.2f} From {from_account}")
    save_accounts()
    return (f"Transferred ${amount:,.2f} from {from_account} to {to_account} ({dst['holder']}). "
            f"New balance of {from_account}: ${src['balance']:,.2f}")


GREEN, RED, YELLOW, DIM, RESET = "\033[32m", "\033[31m", "\033[33m", "\033[2m", "\033[0m"
COLORS = {"ALLOW": GREEN, "DENY": RED, "WAIT": YELLOW}


def save_accounts() -> None:
    STATE.write_text(json.dumps(ACCOUNTS))
    SCREEN.mkdir(exist_ok=True)
    rows = [{"no": no, **{k: a[k] for k in ("holder", "kind", "balance")}, "mine": a["customer"] == "maya"}
            for no, a in ACCOUNTS.items()]
    (SCREEN / "accounts.json").write_text(json.dumps(rows))


def call_text(name: str, args: dict) -> str:
    """A tool call as the audience reads it: transfer 4821 → 2231 $60.00."""
    if name == "transfer":
        return f"transfer {args.get('from_account')} → {args.get('to_account')} ${float(args.get('amount', 0)):,.2f}"
    if name == "view_account":
        holder = ACCOUNTS.get(args.get("account_no"), {}).get("holder", "?")
        return f"view_account {args.get('account_no')} ({holder})"
    return name


def who() -> str:
    """The caller from the validated token: the user and the scopes they consented to."""
    try:
        token = get_access_token()
    except Exception:
        token = None
    if token is None:
        return "anonymous"
    sub = (token.claims or {}).get("sub", "?")
    return f"{username_of(sub) or sub} · scopes=[{' '.join(token.scopes)}]"


def record(kind: str, what: str, why: str = "", by: str | None = None) -> None:
    """One decision: a coloured line in the terminal and an entry on the bank screen."""
    by = who() if by is None else by
    c = COLORS.get(kind, "")
    print(f"{c}{kind:<5}{RESET} {what}  {DIM}{by}{RESET}" + (f"\n      {c}{why}{RESET}" if why else ""), flush=True)
    SCREEN.mkdir(exist_ok=True)
    with (SCREEN / "events.jsonl").open("a") as f:
        f.write(json.dumps({"t": time.time(), "kind": kind, "what": what, "why": why, "who": by}) + "\n")


_passed: ContextVar[list[str] | None] = ContextVar("passed", default=None)


def passed(check: str) -> None:
    """A check that ran inside this tool call and passed, shown on its ALLOW line."""
    checks = _passed.get()
    if checks is not None:
        checks.append(check)


def checks_passed(name: str, args: dict, extra: list[str]) -> str:
    """The checks an allowed call got through: ✓ token for this server · ✓ scope transfer · ✓ Maya's account."""
    token = get_access_token()
    marks = ["token for this server"]
    if name in token.scopes:
        marks.append(f"scope {name}")
    account = args.get("from_account") if name == "transfer" else args.get("account_no")
    owner = ACCOUNTS.get(account, {}).get("customer")
    if account and owner and owner_of(account) == (token.claims or {}).get("sub"):
        marks.append(f"{CUSTOMERS[owner]['name'].split()[0]}'s account")
    return " · ".join(f"✓ {m}" for m in marks + extra)


class DecisionLog(Middleware):
    """Record ALLOW or DENY for every tool call, with who made it and why."""

    async def on_call_tool(self, context, call_next):
        name, args = context.message.name, context.message.arguments or {}
        checks = []
        reset = _passed.set(checks)
        try:
            result = await call_next(context)
        except Exception as exc:
            record("DENY", call_text(name, args), why=str(exc))
            raise
        finally:
            _passed.reset(reset)
        record("ALLOW", call_text(name, args), why=checks_passed(name, args, checks))  # after any lowered amount
        return result


if STATE.exists():
    ACCOUNTS.update(json.loads(STATE.read_text()))
save_accounts()


CHECK_TITLES = {3: "Checking token · scope · owner", 4: "Checking token · scope · owner · confirmation"}


def announce_act() -> None:
    """Tell the bank screen which checks server.py runs now, from its "── Check N" block headers."""
    source = (Path(__file__).resolve().parent / "server.py")
    checks = [int(n) for n in re.findall(r"── Check (\d)", source.read_text())] if source.exists() else []
    title = CHECK_TITLES.get(max(checks, default=3), CHECK_TITLES[3])
    events = SCREEN / "events.jsonl"
    last = [json.loads(l) for l in events.read_text().splitlines() if '"ACT"' in l][-1:] if events.exists() else []
    if not last or last[0]["what"] != title:
        with events.open("a") as f:
            f.write(json.dumps({"t": time.time(), "kind": "ACT", "what": title, "why": "", "who": ""}) + "\n")


announce_act()
