"""A pretend Giddh MCP server: sign-in with PKCE, tokens that end and may be renewed once, sessions, and the two API tools."""
import base64
import hashlib
import json
from urllib.parse import parse_qs, urlparse

import httpx

BASE = "https://mcp.giddh.com"
ISS = BASE + "/oauth/abc"


class FakeMcp:
    def __init__(self, giddh):
        self.giddh, self.codes, self.access, self.refresh, self.sessions, self.n = giddh, {}, set(), set(), set(), 0
        self.asked, self.stream, self.fail, self.registered = [], False, None, []

    def _new(self, kind):
        self.n += 1
        return f"{kind}{self.n}"

    def sign_in(self, address):
        """The person signs in on Giddh's page: the address the browser is sent back to."""
        q = {k: v[0] for k, v in parse_qs(urlparse(address).query).items()}
        assert address.startswith(ISS + "/authorize?") and q["code_challenge_method"] == "S256" and q["resource"] == BASE + "/mcp" and q["redirect_uri"] in self.registered
        code = self._new("code")
        self.codes[code] = q
        return f"{q['redirect_uri']}?code={code}&state={q['state']}"

    def _tokens(self):
        a, r = self._new("access"), self._new("refresh")
        self.access.add(a)
        self.refresh.add(r)
        return httpx.Response(200, json={"access_token": a, "refresh_token": r, "expires_in": 3600, "token_type": "Bearer"})

    def __call__(self, req):
        path = req.url.path
        if path == "/.well-known/oauth-protected-resource/mcp":
            return httpx.Response(200, json={"resource": BASE + "/mcp", "authorization_servers": [ISS]})
        if path == "/.well-known/oauth-authorization-server/oauth/abc":
            return httpx.Response(200, json={"issuer": ISS, "authorization_endpoint": ISS + "/authorize", "token_endpoint": ISS + "/token", "registration_endpoint": ISS + "/register"})
        if path.endswith("/register"):
            self.registered += json.loads(req.content)["redirect_uris"]
            return httpx.Response(201, json={"client_id": "client1", "client_secret": "s3cret-of-the-app"})
        if path.endswith("/token"):
            f = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
            if f["grant_type"] == "refresh_token":
                if f["refresh_token"] not in self.refresh:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                self.refresh.remove(f["refresh_token"])
                return self._tokens()
            q = self.codes.pop(f["code"], None)
            proof = base64.urlsafe_b64encode(hashlib.sha256(f["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            return self._tokens() if q and proof == q["code_challenge"] and f["redirect_uri"] == q["redirect_uri"] else httpx.Response(400, json={"error": "invalid_grant"})
        assert path == "/mcp"
        if req.headers.get("authorization", "")[7:] not in self.access:
            return httpx.Response(401, json={"error": "invalid_token"})
        m = json.loads(req.content)
        if m["method"] == "initialize":
            s = self._new("session")
            self.sessions.add(s)
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": m["id"], "result": {"protocolVersion": "2025-06-18", "capabilities": {}}}, headers={"Mcp-Session-Id": s})
        if req.headers.get("mcp-session-id") not in self.sessions:
            return httpx.Response(404)
        if m["method"].startswith("notifications/"):
            return httpx.Response(202)
        a = m["params"]["arguments"]
        self.asked.append((m["params"]["name"], a.get("method", "GET"), a["url"]))
        assert a["headers"]["Auth-Key"] == "" and a["url"].startswith("https://api.giddh.com/") and (m["params"]["name"] == "call_any_api_of_giddh") == ("method" in a)
        from app.billing import giddh
        if self.fail and "method" in a:
            if isinstance(self.fail, Exception):
                raise self.fail
            return self.fail(m)
        try:
            out = {"status": 200, "ok": True, "headers": {}, "data": {"status": "success", "body": self.giddh.request("", a.get("method", "GET"), a["url"][21:], a.get("query"), a.get("body"))}}
        except giddh.Refused as exc:
            out = {"status": exc.status or 400, "ok": False, "headers": {}, "data": {"status": "error", "message": str(exc), "code": "NO"}}
        r = {"jsonrpc": "2.0", "id": m["id"], "result": {"content": [{"type": "text", "text": json.dumps(out)}]}}
        if self.stream:
            return httpx.Response(200, text=f"event: message\ndata: {json.dumps({'jsonrpc': '2.0', 'method': 'notifications/progress'})}\n\nevent: message\ndata: {json.dumps(r)}\n\n", headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=r)
