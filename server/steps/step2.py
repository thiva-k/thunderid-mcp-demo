"""Harbor Bank's MCP server: customers bring their own personal agents; ThunderID secures every call."""

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth.providers.introspection import IntrospectionTokenVerifier
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware import Middleware

import bank
import security

MCP_URL = "http://localhost:8000/mcp"

mcp = FastMCP("Harbor Bank")
mcp.add_middleware(bank.DecisionLog())  # prints every decision on the bank screen


# Each tool and the scope it needs (check 2).
TOOL_SCOPES = {"view_account": "view_account", "transfer": "transfer"}


@mcp.tool
def view_account(account_no: str) -> str:
    """Show the balance and recent transactions of a Harbor Bank account."""
    return bank.describe(account_no)


@mcp.tool
def transfer(from_account: str, to_account: str, amount: float) -> str:
    """Transfer money from one Harbor Bank account to another."""
    return bank.move(from_account, to_account, amount)


# ── Check 1 · Who is calling, and is the token for me? ─────────────────────────
# No token: 401, and the metadata tells the agent to sign in at ThunderID.
# Every token is checked with ThunderID on each call, so a suspended agent stops at once.
class TokensForThisServer(IntrospectionTokenVerifier):
    async def verify_token(self, token):
        access = await super().verify_token(token)               # active, not revoked?
        if access is None or access.client_id == security.HARBOR_CLIENT_ID:   # the bank's own approvals don't count
            return None
        audience = access.claims.get("aud")
        if MCP_URL not in (audience if isinstance(audience, list) else [audience]):   # issued for this server?
            return None
        access.subject, access.resource = access.claims.get("sub"), MCP_URL
        return access


mcp.auth = security.ThunderIDResourceServer(                     # FastMCP RemoteAuthProvider
    token_verifier=TokensForThisServer(
        introspection_url=f"{security.THUNDERID}/oauth2/introspect",
        client_id=security.HARBOR_CLIENT_ID,
        client_secret=security.HARBOR_CLIENT_SECRET,
        http_client=security.trust_demo_certificate(),
    ),
    authorization_servers=[security.THUNDERID],
    scopes_supported=["view_account"],                            # ask for the least up front; more by step-up
    base_url="http://localhost:8000",
)


# ── Check 2 · What may the agent do? ───────────────────────────────────────────
# Each tool needs the scope Maya consented to. Missing: 403 insufficient_scope, and the agent steps up.
http_middleware = [security.require_scopes(TOOL_SCOPES)]


# ── Check 3 · On whose data? ───────────────────────────────────────────────────
# The token doesn't say who owns account 4821; the bank's records do.
class OnlyYourOwnAccounts(Middleware):
    async def on_call_tool(self, context, call_next):
        args = context.message.arguments
        account = args.get("from_account") if context.message.name == "transfer" else args.get("account_no")
        if bank.owner_of(account) != get_access_token().claims["sub"]:
            raise ToolError(f"Account {account} is not yours.")
        return await call_next(context)


mcp.add_middleware(OnlyYourOwnAccounts())


# ⬇ step 3 goes here

app = mcp.http_app(middleware=http_middleware)
