import pytest
from fastapi.testclient import TestClient
from test_processor import TX, build

from budget.web import create


@pytest.fixture
def client(tmp_path):
    s = build(tmp_path, False, [dict(TX, requires_review=True)])
    s.api.env = dict(s.api.env, TALLY_PASSWORD="example-only", RECEIPT_MODE="dry-run")
    origin = s.api.env["PUBLIC_URL"]
    with TestClient(
        create(s), base_url=origin, headers={"origin": origin, "x-tally": "1"}
    ) as c:
        yield s, c


def login(c):
    response = c.post("/api/v1/login", json={"password": "example-only"})
    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    assert all(
        x in cookie for x in ("httponly", "secure", "samesite=strict", "__host-tally")
    )
    return c.get("/api/v1/overview").json()


def test_auth(client):
    s, c = client
    assert c.get("/api/v1/activity").status_code == 401
    assert (
        c.post(
            "/api/v1/login",
            json={"password": "example-only"},
            headers={"origin": "https://other.invalid"},
        ).status_code
        == 403
    )
    login(c)
    assert c.get("/api/v1/activity").json()["items"]
    assert c.post("/api/v1/logout").status_code == 200
    assert c.get("/api/v1/session").status_code == 401
    login(c)
    s.store.run("update tally_session set idle=0")
    assert c.get("/api/v1/overview").status_code == 401
    for _ in range(5):
        assert c.post("/api/v1/login", json={"password": "wrong"}).status_code == 401
    assert c.post("/api/v1/login", json={"password": "wrong"}).status_code == 429


def test_workspace(client):
    s, c = client
    login(c)
    sent = len(s.api.sent)
    for purpose, endpoint in [
        ("upload", "/review"),
        ("edit", "/review"),
        ("receipt", "/receipts/open"),
    ]:
        body = {"purpose": purpose}
        if purpose == "edit":
            body["item"] = 1
        token = c.post("/api/v1/workspace", json=body).json()
        kwargs = {"json" if purpose == "receipt" else "data": token}
        assert c.post(endpoint, **kwargs).status_code == 200
        assert c.post(endpoint, **kwargs).status_code == 410
    assert len(s.api.sent) == sent


def test_decisions(client):
    s, c = client
    s.store.run(
        """insert into proposal(id,kind,payload) values ('test','schedule','{"label":"Example"}')"""
    )
    data = login(c)
    first = dict(data["items"][0], action="approved")
    second = dict(data["schedules"][0], action="keep")

    def save(picks):
        return c.post("/api/v1/decisions", json={"picks": picks})

    assert save([first, dict(second, version="old")]).status_code == 409
    assert s.store.pending(1)
    assert save([first, second]).json() == {"saved": 2}
    assert save([first]).status_code == 409
    assert not s.store.pending(1)
    assert c.get("/api/v1/activity/1").json()[-1]["event"] == "approved"


def test_email_first(client):
    from budget.store import sign

    s, c = client
    pick = dict(login(c)["items"][0], action="approved")
    nonce = s.store.run("select nonce from notice")[0]["nonce"]
    assert s.store.decide(s.key, sign(s.key, nonce, "ignored"))
    assert c.post("/api/v1/decisions", json={"picks": [pick]}).status_code == 409


def test_rotation_and_passive_reads(client):
    s, c = client
    login(c)
    s.store.run("update tally_session set idle=unixepoch()+120")
    stamp = s.store.run("select idle from tally_session")[0]["idle"]
    assert (
        c.get("/api/v1/overview", headers={"X-Tally-Passive": "1"}).status_code == 200
    )
    assert s.store.run("select idle from tally_session")[0]["idle"] == stamp
    s.api.env["TALLY_PASSWORD"] = "rotated-for-test"
    with TestClient(
        create(s),
        base_url=s.api.env["PUBLIC_URL"],
        headers={"X-Tally": "1"},
        cookies=c.cookies,
    ) as new:
        assert new.get("/api/v1/session").status_code == 401


def test_legacy_get_and_private_audit(client):
    s, c = client
    s.api.env["LEGACY_REVIEW_URL"] = "https://old.invalid"
    r = c.get("https://old.invalid/review", follow_redirects=False)
    assert r.headers["location"] == s.api.env["PUBLIC_URL"] + "/review"
    login(c)
    s.store.event(1, "edited", "private-original-payload")
    assert "private-original-payload" not in c.get("/api/v1/activity/1").text
    assert (
        c.post(
            "/api/v1/decisions",
            headers={"origin": "https://old.invalid"},
            json={"picks": []},
        ).status_code
        == 403
    )


def test_scoped_access_cannot_open_inbox(client):
    from budget.access import issue

    s, c = client
    token = issue(s.store, "upload")
    assert c.post("/api/v1/review/open", data={"token": token}).status_code == 200
    assert c.get("/api/v1/overview").status_code == 401
    assert c.post("/api/v1/workspace", json={"purpose": "upload"}).status_code == 401
