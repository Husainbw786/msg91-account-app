"""Giddh through its MCP server (https://mcp.giddh.com/mcp). Nobody handles a key: an administrator signs in on Giddh's own page
(OAuth with PKCE) and the app keeps the sign-in alive. The server's two tools pass a request on to Giddh's API, so giddh.py
stays the same whichever way it goes.

One sign-in normally opens all the companies ("ALL"); a company that needs another Giddh login can have its own. The tokens
work like a password: they are stored encrypted (with SECRET_KEY) and never leave the server."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import secrets
import threading
import time
from typing import Any, Optional
from urllib.parse import urlencode, urlparse

import httpx
from cryptography.fernet import Fernet, InvalidToken

from ..store import data_dir, get_store

COLL, DOC = "billing", "billing-giddh"
API = "https://api.giddh.com"
READ, CHANGE = "call_any_read_api_of_giddh", "call_any_api_of_giddh"
PROTOCOL = "2025-06-18"
UA = {"User-Agent": "accounts-billing/1.0"}
_lock = threading.RLock()
_cache: Optional[dict] = None                       # the stored document: read once, then kept in step (one server process)
_sessions: dict[str, str] = {}                      # connection -> MCP session id


class SignInEnded(RuntimeError):
    """Giddh no longer accepts the sign-in: an administrator connects again. Nothing was sent."""


class NoAnswer(RuntimeError):
    """The request may or may not have reached Giddh."""


class NotReached(RuntimeError):
    """The request did not reach Giddh."""


def url() -> str:
    return os.environ.get("GIDDH_MCP_URL") or "https://mcp.giddh.com/mcp"


# ------------------------------------------------------------------------ what is stored
def _box() -> Fernet:
    secret = os.environ.get("SECRET_KEY")
    if not secret:                                  # local use without SECRET_KEY: a key of its own next to the data
        f = data_dir() / "billing.key"
        if not f.exists():
            f.write_text(secrets.token_hex(32), encoding="ascii")
        secret = f.read_text(encoding="ascii")
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"billing-giddh:" + secret.encode()).digest()))


def _doc() -> dict:
    global _cache
    with _lock:
        if _cache is None:
            _cache = get_store().get(COLL, DOC) or {"kind": "billing_giddh", "clients": {}, "connections": {}}
        return _cache


def _put(doc: dict) -> None:
    global _cache
    with _lock:
        get_store().put(COLL, DOC, doc)
        _cache = doc


def _which(entity: str) -> Optional[str]:
    have = _doc()["connections"]
    return entity if entity in have else "ALL" if "ALL" in have else None


def connected(entity: str) -> bool:
    w = _which(entity)
    return bool(w) and not _doc()["connections"][w].get("ended")


def public() -> dict:
    return {k: {"by": c["by"], "at": c["at"], "ended": bool(c.get("ended"))} for k, c in _doc()["connections"].items()}


def _tokens(which: str) -> dict:
    try:
        return json.loads(_box().decrypt(_doc()["connections"][which]["tokens"].encode()))
    except (InvalidToken, KeyError) as exc:         # SECRET_KEY was changed
        _end(which)
        raise SignInEnded("The Giddh sign-in cannot be read any more. Connect Giddh again in Billing settings.") from exc


def _keep(which: str, tokens: dict, **more) -> None:
    with _lock:
        doc = json.loads(json.dumps(_doc()))
        c = doc["connections"].setdefault(which, {})
        c.update(tokens=_box().encrypt(json.dumps(tokens).encode()).decode(), ended=False, **more)
        _put(doc)


def _end(which: str) -> None:
    with _lock:
        doc = json.loads(json.dumps(_doc()))
        if which in doc["connections"]:
            doc["connections"][which]["ended"] = True
            _put(doc)


def disconnect(which: str) -> None:
    with _lock:
        doc = json.loads(json.dumps(_doc()))
        doc["connections"].pop(which, None)
        _sessions.pop(which, None)
        _put(doc)


# ------------------------------------------------------------------------ signing in
def _http() -> httpx.Client:
    return httpx.Client(timeout=60, headers=UA)


def _json(r: httpx.Response, what: str) -> dict:
    try:
        d = r.json()
    except ValueError:
        d = None
    if r.status_code >= 400 or not isinstance(d, dict):
        said = d.get("error_description") or d.get("error") if isinstance(d, dict) else ""
        raise NotReached(f"Giddh sign-in: {what} failed ({r.status_code}{': ' + str(said)[:200] if said else ''}).")
    return d


def _well_known(name: str, address: str) -> str:
    u = urlparse(address)
    return f"{u.scheme}://{u.netloc}/.well-known/{name}{u.path.rstrip('/')}"


def _server(c: httpx.Client) -> dict:
    """Where to sign in, as the MCP server itself says."""
    about = _json(c.get(_well_known("oauth-protected-resource", url())), "finding the sign-in page")
    issuer = (about.get("authorization_servers") or [""])[0]
    meta = _json(c.get(_well_known("oauth-authorization-server", issuer)), "finding the sign-in page")
    for k in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
        if urlparse(meta.get(k) or "").netloc != urlparse(url()).netloc:
            raise NotReached("Giddh sign-in: the sign-in page is not on Giddh's own address.")
    return meta


def start(return_to: str, which: str) -> tuple[str, dict]:
    """(the address of Giddh's sign-in page, what finish() needs). The second part is kept on the server."""
    with _http() as c:
        meta = _server(c)
        known = _doc()["clients"].get(return_to)
        try:
            known = known and json.loads(_box().decrypt(known.encode()))
        except InvalidToken:                        # SECRET_KEY was changed
            known = None
        if not known:                               # this app introduces itself once for each address it runs at
            made = _json(c.post(meta["registration_endpoint"], json={
                "client_name": "Accounts billing dashboard", "redirect_uris": [return_to], "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"], "token_endpoint_auth_method": "none"}), "registering this app")
            known = {k: made[k] for k in ("client_id", "client_secret") if made.get(k)}
            with _lock:
                doc = json.loads(json.dumps(_doc()))
                doc["clients"][return_to] = _box().encrypt(json.dumps(known).encode()).decode()
                _put(doc)
    verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(24)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    q = {"response_type": "code", "client_id": known["client_id"], "redirect_uri": return_to, "state": state, "code_challenge": challenge, "code_challenge_method": "S256", "resource": url()}
    return meta["authorization_endpoint"] + "?" + urlencode(q), {"state": state, "verifier": verifier, "return_to": return_to, "which": which, "token_endpoint": meta["token_endpoint"], **known}


def finish(code: str, pending: dict, by: str) -> None:
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": pending["return_to"], "client_id": pending["client_id"], "code_verifier": pending["verifier"], "resource": url()}
    if pending.get("client_secret"):
        form["client_secret"] = pending["client_secret"]
    with _http() as c:
        got = _json(c.post(pending["token_endpoint"], data=form), "getting access")
    if not got.get("access_token"):
        raise NotReached("Giddh sign-in: no access was given.")
    _sessions.pop(pending["which"], None)
    _keep(pending["which"], {**_fresh(got, {}), **{k: pending.get(k) for k in ("client_id", "client_secret", "token_endpoint")}}, by=by, at=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat())


def _fresh(got: dict, old: dict) -> dict:
    return {**old, "access": got["access_token"], "refresh": got.get("refresh_token") or old.get("refresh") or "", "until": time.time() + float(got.get("expires_in") or 3600)}


def _access(which: str, stale: str = "") -> str:
    """A token that still works. stale: the one the server just refused."""
    with _lock:                                     # one renewal at a time: a refresh token may work only once
        t = _tokens(which)
        if t["until"] - 60 > time.time() and t["access"] != stale:
            return t["access"]
        if not t.get("refresh"):
            _end(which)
            raise SignInEnded("The Giddh sign-in has ended. Connect Giddh again in Billing settings.")
        form = {"grant_type": "refresh_token", "refresh_token": t["refresh"], "client_id": t["client_id"], "resource": url(), **({"client_secret": t["client_secret"]} if t.get("client_secret") else {})}
        try:
            with _http() as c:
                r = c.post(t["token_endpoint"], data=form)
        except httpx.HTTPError as exc:
            raise NotReached("Giddh's sign-in service did not answer.") from exc
        if r.status_code in (400, 401, 403):
            _end(which)
            raise SignInEnded("The Giddh sign-in has ended. Connect Giddh again in Billing settings.")
        t = _fresh(_json(r, "renewing access"), t)
        _keep(which, t)
        return t["access"]


# ------------------------------------------------------------------------ asking
def _post(c: httpx.Client, token: str, session: str, body: dict) -> httpx.Response:
    return c.post(url(), json=body, headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOL,
                                             **({"Mcp-Session-Id": session} if session else {})})


def _message(r: httpx.Response, want: int) -> dict:
    """The answer to message number want: plain JSON, or one event of a stream."""
    if "text/event-stream" in r.headers.get("content-type", ""):
        for block in r.text.replace("\r\n", "\n").split("\n\n"):
            data = "\n".join(x[5:].lstrip() for x in block.split("\n") if x.startswith("data:"))
            try:
                m = json.loads(data) if data else None
            except ValueError:
                continue
            if isinstance(m, dict) and m.get("id") == want:
                return m
        raise NoAnswer("Giddh's MCP server ended without an answer.")
    try:
        m = r.json()
    except ValueError:
        m = None
    if not isinstance(m, dict):
        raise NoAnswer("Giddh's MCP server gave an answer this app does not understand.")
    return m


def _open(c: httpx.Client, which: str, token: str) -> httpx.Response:
    r = _post(c, token, "", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "accounts-billing", "version": "1.0"}}})
    if r.status_code < 400:
        _sessions[which] = r.headers.get("mcp-session-id", "")
        _post(c, token, _sessions[which], {"jsonrpc": "2.0", "method": "notifications/initialized"})
    return r


def request(entity: str, method: str, path: str, params: Optional[dict], body: Any) -> tuple[int, dict]:
    """(status, body) of Giddh's API for this request. Only a refusal at the door (401, unknown session) is tried again: the
    request had not been passed on. Anything unclear after that raises NoAnswer."""
    which = _which(entity)
    if not which:
        raise SignInEnded("Giddh is not connected. An administrator does this in Billing settings.")
    args = {"url": API + path, "headers": {"Auth-Key": "", "Accept": "application/json"}, "query": {k: str(v) if isinstance(v, bool) else v for k, v in (params or {}).items()}}
    if method != "GET":
        args |= {"method": method, "headers": {**args["headers"], "Content-Type": "application/json"}, "body": body or {}}
    call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": READ if method == "GET" else CHANGE, "arguments": args}}
    token = _access(which)
    try:
        with _http() as c:
            for attempt in range(3):
                if which not in _sessions:
                    r = _open(c, which, token)
                    if r.status_code == 401 and attempt < 2:
                        token = _access(which, stale=token)
                        continue
                    if r.status_code >= 400:
                        raise NotReached(f"Giddh's MCP server did not open ({r.status_code}).")
                r = _post(c, token, _sessions[which], call)
                if r.status_code == 401 and attempt < 2:
                    token = _access(which, stale=token)
                    continue
                if r.status_code == 404 and attempt < 2:        # the server forgot the session, as after its restart
                    _sessions.pop(which, None)
                    continue
                break
    except httpx.ConnectError as exc:
        raise NotReached("Could not reach Giddh's MCP server.") from exc
    except httpx.HTTPError as exc:
        raise NoAnswer("Giddh's MCP server did not answer in time.") from exc
    if r.status_code in (401, 403, 404, 429):
        raise NotReached(f"Giddh's MCP server refused the request ({r.status_code}).")
    if r.status_code >= 400:
        raise NoAnswer(f"Giddh's MCP server had a problem ({r.status_code}).")
    return _result(_message(r, 2))


def _result(m: dict) -> tuple[int, dict]:
    if m.get("error"):
        text, code = str(m["error"].get("message") or "")[:200], m["error"].get("code")
        raise (NotReached if code in (-32601, -32602) else NoAnswer)(f"Giddh's MCP server: {text}")
    res = m.get("result") or {}
    got = res.get("structuredContent")
    if not isinstance(got, dict) or "status" not in got:
        text = next((x.get("text") for x in res.get("content") or [] if x.get("type") == "text"), "")
        try:
            got = json.loads(text)
        except (ValueError, TypeError):
            raise NoAnswer("Giddh's MCP server: " + (text or "no answer")[:200])
    if not isinstance(got, dict) or not isinstance(got.get("status"), int):
        raise NoAnswer("Giddh's MCP server gave an answer this app does not understand.")
    return got["status"], got.get("data") if isinstance(got.get("data"), dict) else {}
