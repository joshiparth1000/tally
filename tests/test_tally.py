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


def test_insights(client):
    s, c = client
    for path in ["health", "merchants", "investigate/1", "refunds"]:
        assert c.get("/api/v1/" + path).status_code == 401
    login(c)
    s.api.existing = [
        dict(
            account="a",
            id="tx",
            amount=-2599,
            date=TX["date"],
            imported_id=TX["imported_id"],
        )
    ]
    info = c.get("/api/v1/investigate/1").json()
    assert info["email"] == "abc" and "$-25.99" in info["facts"]["Actual transaction"]
    assert "payload" not in info
    s.store.run("update item set state='completed'")
    s.store.run("insert into statement_alias values('key','p')")
    s.store.run("insert into statement_alias_label values('key','a','shop')")
    merchants = c.get("/api/v1/merchants").json()
    assert merchants["groups"][0]["count"] == 1
    assert (
        len(
            c.get(
                "/api/v1/activity?merchant=" + merchants["groups"][0]["sample"]
            ).json()["items"]
        )
        == 1
    )
    assert not c.get("/api/v1/activity?merchant=999").json()["items"]
    path = "/api/v1/merchants/forget"
    assert c.post(path, json=dict(source="key", payee="wrong")).status_code == 409
    assert c.post(path, json=merchants["mappings"][0]).is_success
    assert not s.store.run("select * from statement_alias_label")


def test_recovery(client):
    s, c = client
    login(c)
    path = "/api/v1/health"
    assert c.get(path).json()["dry"]
    s.api.gmail = lambda op: {}
    assert "successfully" in c.post(path + "/test").json()["message"]
    s.api.search = lambda q, include_trash: ["abc", "def"] if include_trash else []
    s.api.read = lambda mid: dict(
        date="2026-12-01",
        sender="alerts@notify.wellsfargo.com",
        subject="purchase",
        text="test",
    )
    [mail] = c.post(path + "/scan").json()
    assert mail["mid"] == "def"
    for bad in [dict(mail, mid="fff"), dict(mail, expires=0)]:
        assert c.post(path + "/replay", json=bad).status_code == 409
    assert c.post(path + "/replay", json=mail).is_success
    assert c.post(path + "/replay", json=mail).status_code == 409
    s.store.run("insert into mail(mid) values('aaa')")
    s.store.run(
        "insert into failed_job(id,kind,target,lane) values(9,'extract','aaa','extract')"
    )
    assert c.post(path + "/retry/9", json={"mid": "fff"}).status_code == 409
    assert c.post(path + "/retry/9", json={"mid": "aaa"}).is_success
    assert c.post(path + "/retry/9", json={"mid": "aaa"}).status_code == 409
    assert len(s.store.run("select * from work where kind='extract'")) == 2
    s.store.mode = "live"
    assert c.post(path + "/scan").status_code == 403
    assert c.post(path + "/replay", json=mail).status_code == 403


def test_refunds(client):
    from budget.receipt import today

    s, c = client
    login(c)
    path = "/api/v1/refunds"

    def tx(key, amount, **extra):
        return dict(
            dict(
                id=key,
                account="a",
                date=str(today()),
                amount=amount,
                imported_payee="Store",
                cleared=True,
            ),
            **extra,
        )

    s.api.existing = [
        tx("p", -500),
        tx("q", -900),
        tx("a", 200),
        tx("b", 300),
        tx("c", 400),
        tx("d", 100, transfer_id="x"),
        tx("e", 100, account="other"),
        tx("f", 100, cleared=False),
        tx("g", 100, is_child=True),
    ]

    def read():
        return c.get(path + "?account=a").json()

    def save(action, purchase="p", **kw):
        return c.post(
            path,
            json=dict(
                account="a",
                purchase=purchase,
                action=action,
                version=read()["version"],
                **kw,
            ),
        )

    assert len(read()["purchases"][0]["options"]) == 3
    assert save("expect", amount=501).status_code == 400
    assert save("expect", amount=500).is_success
    v = read()["version"]
    s.api.existing.reverse()
    assert v == read()["version"]
    assert save("link", credit="a").is_success
    assert save("link", purchase="q", credit="a").status_code == 400
    assert save("link", credit="c").status_code == 400
    assert save("link", credit="b").is_success
    assert read()["purchases"][-1]["received"] == 500
    v = read()["version"]
    s.api.existing[-1]["amount"] = -400
    assert (
        c.post(
            path, json=dict(account="a", action="cancel", version=v, purchase="p")
        ).status_code
        == 409
    )
    assert read()["stale"]
    assert save("unlink", credit="b").is_success
    assert save("cancel").is_success
    assert not s.api.writes
