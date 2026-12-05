"""Plumbing behind server.py's checks, kept here so server.py holds only the lines worth reading aloud.

  ThunderIDResourceServer       FastMCP's RemoteAuthProvider, publishing ThunderID's issuer exactly in the metadata;
                                its 401 also names the scope to start with (scope="view_account")
  trust_demo_certificate()      httpx client that trusts the demo ThunderID's self-signed certificate
  require_scopes(map)           HTTP layer: a tool call without its scope gets 403 insufficient_scope (step-up)
  approve_in_browser(ctx, d)    MCP URL elicitation (2025-11-25): Maya confirms exactly this transfer on ThunderID's
                                page, signed in with her passkey; RAR over a pushed authorization request with the
                                server's own client
  approval_routes(mcp)          the page ThunderID sends her back to; it wakes the waiting tool call
  tell_claude(result, ...)      say so in the tool result when Maya lowered the amount
"""

import asyncio
import base64
import hashlib
import json
import secrets
import time
import uuid

import httpx
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import RemoteAuthProvider
from fastmcp.server.auth.providers.jwt import JWTVerifier
from starlette.middleware import Middleware
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

import bank

THUNDERID = bank.settings()["THUNDERID_URL"]
MCP_URL = "http://localhost:8000/mcp"
METADATA_URL = "http://localhost:8000/.well-known/oauth-protected-resource/mcp"
CALLBACK_URL = "http://localhost:8000/approval/callback"
HARBOR_CLIENT_ID = bank.settings().get("HARBOR_CLIENT_ID", "")          # the MCP server's own ThunderID client
HARBOR_CLIENT_SECRET = bank.settings().get("HARBOR_CLIENT_SECRET", "")


def trust_demo_certificate() -> httpx.AsyncClient:
    return httpx.AsyncClient(verify=bank.settings()["THUNDERID_CA_CERT"])


class ThunderIDResourceServer(RemoteAuthProvider):
    """RemoteAuthProvider whose protected resource metadata names ThunderID's issuer exactly.

    The SDK's metadata model stores authorization_servers as URLs, which adds a trailing "/" to
    https://localhost:8190. RFC 8414 §3.3 and the MCP spec require the issuer to match exactly.
    """

    def get_routes(self, mcp_path=None):
        routes = super().get_routes(mcp_path)
        prm = [r for r in routes if isinstance(r, Route) and r.path.startswith("/.well-known/oauth-protected-resource")]

        async def metadata(request):
            return JSONResponse({"resource": MCP_URL, "authorization_servers": [THUNDERID],
                                 "scopes_supported": self._scopes_supported or [],
                                 "bearer_methods_supported": ["header"]},
                                headers={"Cache-Control": "public, max-age=3600"})

        return [Route(r.path, metadata, methods=["GET", "OPTIONS"]) if r in prm else r for r in routes]

    def get_middleware(self):
        # MCP 2025-11-25: a 401 SHOULD name the scope to request; FastMCP's names only the metadata
        return super().get_middleware() + [Middleware(_StartScope, scopes=" ".join(self._scopes_supported or []))]


class _StartScope:
    """Adds scope="..." to the 401 challenge, so the agent asks for exactly what reading needs."""

    def __init__(self, app, scopes):
        self.app, self.scopes = app, scopes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not self.scopes:
            return await self.app(scope, receive, send)

        async def send_with_scope(message):
            if message["type"] == "http.response.start" and message["status"] == 401:
                message["headers"] = [(k, v + f', scope="{self.scopes}"'.encode())
                                      if k.lower() == b"www-authenticate" and b"scope=" not in v else (k, v)
                                      for k, v in message["headers"]]
            await send(message)

        return await self.app(scope, receive, send_with_scope)


# ── Check 2: the MCP scope challenge ────────────────────────────────────────────────────────────────
class _ScopeGate:
    """ASGI layer for the MCP scope challenge: a tool call without the tool's scope gets HTTP 403
    insufficient_scope naming the scope, so the client can step up. FastMCP's per-tool auth hides the tool
    instead, and its required_scopes apply to every request, so this small layer does the per-tool 403."""

    def __init__(self, app, tool_scopes):
        self.app, self.tool_scopes = app, tool_scopes

    async def __call__(self, scope, receive, send):
        signed_in = getattr(scope.get("user"), "is_authenticated", False)
        if scope["type"] != "http" or scope["method"] != "POST" or not signed_in:
            return await self.app(scope, receive, send)  # no token: FastMCP answers 401
        body, more = b"", True
        while more:
            message = await receive()
            body, more = body + message.get("body", b""), message.get("more_body", False)
        try:
            call = json.loads(body or b"{}")
        except ValueError:
            call = None
        if isinstance(call, dict) and call.get("method") == "tools/call":
            needed = self.tool_scopes.get((call.get("params") or {}).get("name"))
            if needed and needed not in scope["auth"].scopes:
                bank.record("DENY", call["params"]["name"], why=f"missing scope '{needed}' → 403 insufficient_scope")
                return await JSONResponse(
                    {"error": "insufficient_scope", "error_description": f"Requires the '{needed}' scope"},
                    status_code=403,
                    # the scopes this call needs plus those already held, so the agent keeps them on step-up
                    headers={"WWW-Authenticate": f'Bearer error="insufficient_scope", '
                                                 f'scope="{" ".join(sorted(set(scope["auth"].scopes) | {needed}))}", '
                                                 f'resource_metadata="{METADATA_URL}"'},
                )(scope, receive, send)
        replayed = False

        async def replay():  # hand the body we read to FastMCP unchanged, then the real stream
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": body, "more_body": False}

        return await self.app(scope, replay, send)


def require_scopes(tool_scopes: dict) -> Middleware:
    return Middleware(_ScopeGate, tool_scopes=tool_scopes)


# ── Check 4: Maya confirms each transfer (MCP URL elicitation + RAR) ─────────────────────────────────
_approval_verifier = JWTVerifier(jwks_uri=f"{THUNDERID}/oauth2/jwks", issuer=THUNDERID, audience=MCP_URL,
                                 http_client=trust_demo_certificate())
_pending: dict[str, dict] = {}  # OAuth state -> the transfer being confirmed and its progress


def approval_routes(mcp) -> None:
    """The page ThunderID sends Maya back to after she approves or denies; it wakes the waiting tool call."""

    @mcp.custom_route("/approval/callback", methods=["GET"])
    async def callback(request):
        params = dict(request.query_params)
        pending = _pending.get(params.get("state", ""))
        if pending is None or params.get("iss") != THUNDERID:  # RFC 9207: ThunderID always sends iss
            return HTMLResponse("This approval has expired.", status_code=400)
        if not pending["returned"].done():
            pending["returned"].set_result(params)
        try:  # show what the server decided, after it checked the approval
            approved = await asyncio.wait_for(asyncio.shield(pending["decided"]), 15)
        except TimeoutError:
            text = "Still checking. See your agent for the result."
        else:
            text = "Approved. The transfer is going through." if approved else "Not approved. No money was moved."
        return HTMLResponse(f"<body style='font-family:system-ui;padding:48px'><h2>{text}</h2>"
                            "<p>You can close this tab and go back to your agent.</p></body>")


SIGN_IN_NAMES = {"phr": "a passkey"}   # ACR values (OpenID EAP): "phr" = phishing-resistant sign-in


async def approve_in_browser(ctx, detail: dict, sign_in: str = "phr") -> dict | None:
    """Ask Maya to confirm exactly this detail on ThunderID's page, signed in with `sign_in` (an ACR value) right
    now; return what she approved, or None."""
    sub = _caller_sub()
    session = ctx.session
    caps = session.client_params.capabilities if session.client_params else None
    if not (caps and caps.elicitation and caps.elicitation.url):  # never send a mode the client did not declare
        raise ToolError("This agent cannot open Harbor Bank's confirmation page, so no money was moved.")

    state, verifier, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(48), secrets.token_urlsafe(16)
    asked_at = int(time.time())
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    async with httpx.AsyncClient(verify=bank.settings()["THUNDERID_CA_CERT"], auth=(HARBOR_CLIENT_ID, HARBOR_CLIENT_SECRET)) as tid:
        par = (await tid.post(f"{THUNDERID}/oauth2/par", data={  # the transfer travels back-channel (RFC 9126)
            "response_type": "code", "redirect_uri": CALLBACK_URL, "scope": "openid", "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256", "resource": MCP_URL,
            "login_hint": bank.username_of(sub) or "", "authorization_details": json.dumps([detail]),
            "acr_values": sign_in, "max_age": "0", "nonce": nonce})).json()   # signed in this way, just now
    if "request_uri" not in par:   # e.g. over the intent's $2,000 limit: Maya is never asked
        raise ToolError(f"ThunderID refused this transfer before asking Maya ({par.get('error')}), "
                        "so no money was moved.")
    loop = asyncio.get_running_loop()
    pending = _pending[state] = {"returned": loop.create_future(), "decided": loop.create_future()}
    url = f"{THUNDERID}/oauth2/authorize?client_id={HARBOR_CLIENT_ID}&request_uri={par['request_uri']}"
    bank.record("WAIT", bank.call_text("transfer", detail), why="asked Maya to confirm it in her browser")
    approved = None
    try:
        elicitation_id = str(uuid.uuid4())
        answer = await session.elicit_url(
            message=f"Harbor Bank needs your approval: transfer ${detail['amount']:,.2f} to account {detail['to_account']}.",
            url=url, elicitation_id=elicitation_id, related_request_id=ctx.request_id)
        if answer.action != "accept":
            return None
        params = await asyncio.wait_for(pending["returned"], 300)
        await session.send_elicit_complete(elicitation_id, related_request_id=ctx.request_id)
        approved = await _redeem(params, verifier, detail, sub, sign_in, nonce, asked_at)
        if approved:
            bank.passed(f"confirmed with {SIGN_IN_NAMES.get(sign_in, sign_in).removeprefix('a ')}")
        return approved
    except TimeoutError:
        return None
    finally:
        if not pending["decided"].done():
            pending["decided"].set_result(approved)
        loop.call_later(30, _pending.pop, state, None)


def _caller_sub() -> str:
    from fastmcp.server.dependencies import get_access_token
    return get_access_token().claims["sub"]


_id_token_verifier = JWTVerifier(jwks_uri=f"{THUNDERID}/oauth2/jwks", issuer=THUNDERID, audience=HARBOR_CLIENT_ID,
                                 http_client=trust_demo_certificate())


async def _redeem(params: dict, verifier: str, detail: dict, sub: str, sign_in: str, nonce: str,
                  asked_at: int) -> dict | None:
    """Exchange the code (server's own client, PKCE), check the approval is Maya's, signed in the way the bank
    asked for just now, and covers the request."""
    if "code" not in params:
        return None
    async with httpx.AsyncClient(verify=bank.settings()["THUNDERID_CA_CERT"], auth=(HARBOR_CLIENT_ID, HARBOR_CLIENT_SECRET)) as tid:
        token = (await tid.post(f"{THUNDERID}/oauth2/token", data={
            "grant_type": "authorization_code", "code": params["code"], "redirect_uri": CALLBACK_URL,
            "code_verifier": verifier, "resource": MCP_URL})).json()
    approval = await _approval_verifier.verify_token(token.get("access_token", ""))
    if approval is None or approval.claims.get("sub") != sub:   # the person who confirmed is the caller
        return None
    # If none of the requested acr_values is configured for the app, ThunderID uses the app's own list instead of
    # refusing, so the server checks how Maya signed in itself: the ID token's acr, and auth_time after this request.
    signed_in = await _id_token_verifier.verify_token(token.get("id_token", ""))
    claims = signed_in.claims if signed_in else {}
    if signed_in is None:
        refused = "The bank couldn't verify Maya's sign-in"
    elif claims.get("nonce") != nonce or claims.get("sub") != sub:
        refused = "The approval didn't match this request"
    elif claims.get("acr") != sign_in:
        refused = f"The approval was not confirmed with {SIGN_IN_NAMES.get(sign_in, sign_in)}"
    elif int(claims.get("auth_time") or 0) < asked_at - 5:
        refused = "The approval was not confirmed just now"
    else:
        refused = None
    if refused:
        print(f"approval refused: {refused} (acr={claims.get('acr')!r}, auth_time={claims.get('auth_time')}, "
              f"asked_at={asked_at})", flush=True)
        raise ToolError(f"{refused}, so no money was moved.")
    return next((d for d in approval.claims.get("authorization_details") or []
                 if d.get("type") == detail["type"] and d.get("from_account") == detail["from_account"]
                 and d.get("to_account") == detail["to_account"] and 0 < d.get("amount", 0) <= detail["amount"]), None)


def tell_claude(result, asked: dict, approved: dict):
    if approved["amount"] < asked["amount"]:
        note = f"Maya approved ${approved['amount']:,.2f}, lowered from ${asked['amount']:,.2f}. "
        result.content[0].text = note + result.content[0].text
        if result.structured_content:
            result.structured_content["result"] = result.content[0].text
    return result
