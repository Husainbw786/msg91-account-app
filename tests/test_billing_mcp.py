"""Giddh through its MCP server: signing in, staying signed in, and what an unclear answer means. The server is pretend."""
import json
import sys

import httpx
import pytest

from tests.test_billing import D, do, first, fresh, gmail, paid  # noqa: F401


@pytest.fixture()
def client(tmp_path, monkeypatch, gmail):  # noqa: F811
    monkeypatch.delenv("GIDDH_AUTH_KEY", raising=False)
    monkeypatch.setenv("APP_URL", "http://localhost:8765")
    c = fresh(tmp_path, monkeypatch)
    for m in ("tests.fake_giddh", "tests.fake_giddh_mcp"):
        monkeypatch.delitem(sys.modules, m, raising=False)
    from tests.fake_giddh import LINKS, FakeGiddh
    from tests.fake_giddh_mcp import FakeMcp
    c.fake, c.mcp, c.links = FakeGiddh(), sys.modules["app.billing.giddh_mcp"], LINKS
    c.server, real = FakeMcp(c.fake), httpx.Client
    monkeypatch.setattr(c.mcp, "_http", lambda: real(transport=httpx.MockTransport(c.server)))
    c.tickets.save_settings({"start_from": D("2026-12-01")[:10]})
    c.tickets.change_state(lambda s: s["mailboxes"].append({"email": "accounts@co.example", "script_id": "accounts", "auth_id": "x"}))
    return c


def connect(c, which="ALL"):
    r = c.post("/api/billing/giddh-login", json={"which": which})
    assert r.status_code == 200, r.text
    back = c.server.sign_in(r.json()["url"])
    return c.get(back.replace("http://localhost:8765", ""), follow_redirects=False).headers["location"]


def link(c):
    ents = c.tickets.settings()["entities"]
    c.tickets.save_settings({"entities": {k: {**v, "giddh": c.links[k]} for k, v in ents.items()}})


def stored(c):
    return json.dumps(c.tickets.get_store().get("billing", "billing-giddh"))


def test_sign_in_then_link_a_company_then_bill(client, gmail):  # noqa: F811
    assert client.get("/api/billing/companies").json()["IN"]["connected"] is False
    assert client.get("/api/billing/giddh/IN", params={"company": "demo-in"}).status_code == 409
    assert connect(client).endswith("/settings/giddh")
    s = client.get("/api/billing/companies").json()
    assert all(s[k]["connected"] for k in ("IN", "UK", "UAE", "INTL")) and s["shared"]["by"] == "dev"
    assert client.get("/api/billing/giddh/IN", params={"company": "demo-in"}).json()["name"] == "Demo India"
    link(client)
    t = paid(client, first(client, gmail), giddh=True)
    assert t["status"] == "recorded" and list(client.fake.vouchers) == [("demo-usd", "v1")]
    assert {(n, m) for n, m, _ in client.server.asked} == {("call_any_read_api_of_giddh", "GET"), ("call_any_api_of_giddh", "POST")}


def test_no_token_is_stored_readable_or_shown(client):
    connect(client)
    assert not any(x in stored(client) for x in client.server.access | client.server.refresh | {"s3cret-of-the-app"})
    assert "access" not in client.get("/api/billing/settings").text and "client1" not in client.get("/api/billing").text


def test_only_the_browser_that_started_can_finish(client):
    back = client.server.sign_in(client.post("/api/billing/giddh-login", json={}).json()["url"]).replace("http://localhost:8765", "")
    assert client.get(back.split("&state=")[0] + "&state=guess", follow_redirects=False).headers["location"].endswith("/giddh-failed")
    assert client.get(back, follow_redirects=False).headers["location"].endswith("/giddh-failed")          # used up
    assert client.get("/billing/giddh-connected?error=access_denied", follow_redirects=False).headers["location"].endswith("/cancelled")
    assert client.get("/api/billing/companies").json()["shared"] is None


def ask(c, method="GET"):
    g = sys.modules["app.billing.giddh"]
    return g.company("IN", "demo-in")["name"] if method == "GET" else g.request("IN", "POST", "/v2/company/demo-in/groups/sundrydebtors/accounts", None, {"uniqueName": "x", "currency": "INR"})


def test_the_sign_in_is_kept_alive(client):
    connect(client)
    assert ask(client) == "Demo India"
    client.server.access.clear()                                                        # ended early: the server says 401
    assert ask(client) == "Demo India"
    client.server.sessions.clear()                                                      # the server was restarted
    assert ask(client, "POST") and len(client.fake.made("customer")) == 1
    client.mcp._cache = None                                                            # our server was restarted
    client.mcp._sessions.clear()
    assert ask(client) == "Demo India"


def test_when_the_sign_in_has_ended_it_says_so_and_nothing_is_lost(client, gmail):  # noqa: F811
    connect(client)
    link(client)
    t = first(client, gmail)
    client.server.access.clear()
    client.server.refresh.clear()
    t = paid(client, t, giddh=True)
    assert t["status"] == "paid" and "Connect Giddh again" in t["giddh"]["error"] and client.fake.calls == []
    assert client.get("/api/billing/companies").json()["shared"]["ended"] is True
    connect(client)
    assert do(client, t, "/giddh/record")["status"] == "recorded"


def test_answers_may_come_as_a_stream(client):
    connect(client)
    client.server.stream = True
    assert ask(client) == "Demo India"


BAD = {"timeout": httpx.ReadTimeout("slow"), "500": lambda m: httpx.Response(502), "no answer": lambda m: httpx.Response(200, text="", headers={"content-type": "text/event-stream"}),
       "tool error": lambda m: httpx.Response(200, json={"jsonrpc": "2.0", "id": m["id"], "result": {"isError": True, "content": [{"type": "text", "text": "fetch failed"}]}}),
       "server error": lambda m: httpx.Response(200, json={"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32603, "message": "x"}})}


@pytest.mark.parametrize("how", BAD)
def test_an_unclear_change_is_unclear_and_not_repeated(client, gmail, how):  # noqa: F811
    connect(client)
    link(client)
    t = first(client, gmail)
    client.server.fail = BAD[how]
    n = len(client.server.asked)
    t = paid(client, t, giddh=True)
    changes = [a for a in client.server.asked[n:] if a[1] == "POST"]
    assert t["giddh"]["state"] == "unclear" and len(changes) == 1
    client.server.fail = None
    do(client, t, "/giddh/recheck")
    assert do(client, t, "/giddh/record")["status"] == "recorded" and len(client.fake.vouchers) == 1


def test_a_refusal_by_the_server_is_clear(client, gmail):  # noqa: F811
    connect(client)
    link(client)
    t = first(client, gmail)
    client.server.fail = lambda m: httpx.Response(200, json={"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32602, "message": "bad arguments"}})
    assert paid(client, t, giddh=True)["giddh"]["state"] == "failed"


def test_a_company_can_have_its_own_login(client):
    connect(client, "IN")
    s = client.get("/api/billing/companies").json()
    assert s["IN"]["connected"] and s["IN"]["own_login"]["by"] == "dev" and not s["UK"]["connected"]
    connect(client)
    assert client.mcp._which("IN") == "IN" and client.mcp._which("UK") == "ALL" and client.server.registered == ["http://localhost:8765/billing/giddh-connected"]
    assert client.delete("/api/billing/giddh-login/IN").status_code == 200 and client.mcp._which("IN") == "ALL"


def test_another_secret_key_means_connecting_again(client, monkeypatch):
    connect(client)
    monkeypatch.setenv("SECRET_KEY", "changed")
    with pytest.raises(sys.modules["app.billing.giddh"].Refused, match="Connect Giddh again"):
        ask(client)
    connect(client)
    assert ask(client) == "Demo India"


def test_a_sign_in_page_on_another_address_is_refused(client, monkeypatch):
    real = client.mcp._server
    monkeypatch.setattr(client.mcp, "_json", lambda r, w, f=client.mcp._json: {**f(r, w), **({"token_endpoint": "https://evil.example/token"} if "token_endpoint" in r.text else {})})
    assert real and client.post("/api/billing/giddh-login", json={}).status_code == 502


# ------------------------------------------------------------------------ connecting from another window, or by somebody else
def by_link(c, which):
    url = c.post("/api/billing/giddh-login", json={"which": which, "link": True}).json()["url"]
    return c.server.sign_in(url).replace("http://localhost:8765", "")


@pytest.fixture()
def stranger(client, monkeypatch):
    """A browser without a sign-in to this app."""
    auth = sys.modules["app.auth"]
    other = type(client)(client.app)

    def get(path):
        monkeypatch.setattr(auth, "AUTH_DISABLED", False)
        try:
            return other.get(path, follow_redirects=False)
        finally:
            monkeypatch.setattr(auth, "AUTH_DISABLED", True)
    return get


def test_a_link_connects_one_company_from_a_browser_without_access(client, stranger):
    r = stranger(by_link(client, "UK"))
    assert r.status_code == 200 and "UK company is connected" in r.text and "set-cookie" not in r.headers
    s = client.get("/api/billing/companies").json()
    assert s["UK"]["own_login"]["by"] == "dev" and s["UK"]["connected"] and not s["IN"]["connected"] and s["shared"] is None
    assert stranger("/api/billing").status_code == 401


def test_a_link_works_once_and_not_for_ever(client, stranger):
    import datetime as dt
    back = by_link(client, "UK")
    assert stranger(back).status_code == 200 and stranger(back).status_code == 400
    back, routes = by_link(client, "UAE"), sys.modules["app.billing.routes"]
    for v in routes._signing.values():
        v["began"] -= dt.timedelta(minutes=31)
    assert stranger(back).status_code == 400 and not client.get("/api/billing/companies").json()["UAE"]["connected"]


def test_a_sign_in_started_here_cannot_be_finished_elsewhere(client, stranger):
    back = client.server.sign_in(client.post("/api/billing/giddh-login", json={"which": "UK"}).json()["url"]).replace("http://localhost:8765", "")
    assert stranger(back).status_code == 400 and not client.get("/api/billing/companies").json()["UK"]["connected"]


def test_four_accounts_for_four_companies(client, stranger, gmail):  # noqa: F811
    for k in ("IN", "UK", "UAE", "INTL"):
        assert stranger(by_link(client, k)).status_code == 200
        g = {x: client.links[k][x] for x in ("company", "income", "income_name", "tax", "tax_rate", "accounts")}
        r = client.put(f"/api/billing/companies/{k}", json={"name": k, "giddh": g})
        assert r.status_code == 200 and r.json()[k]["missing"] == [], r.text
    assert paid(client, first(client, gmail), giddh=True)["status"] == "recorded" and list(client.fake.vouchers) == [("demo-usd", "v1")]


def test_setting_up_a_company_step_by_step(client):
    get = lambda: client.get("/api/billing/companies").json()["IN"]
    assert get()["missing"] == ["Connect its Giddh account", "Choose the Giddh company"]
    connect(client)
    assert [c["name"] for c in client.get("/api/billing/giddh/IN/companies", params={"login": "Owner@demo.example"}).json()] == ["Demo India", "Demo UK", "Demo Dubai", "Demo Superhero"]
    assert client.get("/api/billing/giddh/IN/companies", params={"login": "nobody"}).status_code == 400
    c = client.get("/api/billing/giddh/IN", params={"company": "demo-in"}).json()
    assert "Tax On Export" not in [m["name"] for m in c["money"]]
    c = client.post("/api/billing/giddh/IN/account", json={"company": "demo-in", "gateway": "Other"}).json()
    assert {"unique": "other", "name": "Other"} in c["money"]
    r = client.put("/api/billing/companies/IN", json={"name": "Tech", "giddh": {"company": "demo-in", "income": "blog-inclusion"}}).json()["IN"]
    assert r["missing"] == ["Choose the GST", "Choose where the money arrives"] and r["giddh"]["currency"] == "INR"
    assert client.put("/api/billing/companies/UK", json={"name": "UK", "giddh": {"company": "demo-in"}}).status_code == 400
    assert get()["name"] == "Tech"
