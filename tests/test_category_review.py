import json
from datetime import timedelta
from unittest.mock import Mock

from test_processor import TX
from test_tally import client, login  # noqa: F401

from budget import category_review as cr
from budget import category_rules as rules
from budget import policy
from budget.receipt import today
from budget.validation import ledger_snapshot

PATH = "/api/v1/automation/categories"


def sample():
    refs = dict(
        accounts=[dict(id="a", name="Card")],
        categories=[dict(id="c", name="Food"), dict(id="d", name="Bills")],
        payees=[dict(id="p", name="Some Shop")],
        rules=[],
    )
    ledger = [
        dict(
            id=str(i),
            amount=-500,
            account="a",
            date=str(today() - timedelta(days=i + 1)),
            category="c",
            payee="p",
            imported_payee="SHOP",
        )
        for i in range(5)
    ]
    return refs, ledger


def test_native_preview():
    refs, _ = sample()
    rule = cr.shape("p", "a", False, "c")
    rename = dict(
        stage="pre",
        conditions=[dict(field="imported_payee", op="oneOf", value=["SHOP"])],
        actions=[dict(field="payee", op="set", value="p")],
    )
    unrelated = dict(
        conditions=[
            dict(field="account", op="is", value="b"),
            dict(field="notes", op="matches", value="x"),
        ]
    )
    refs["rules"] = [rule, rename, unrelated]
    p = rules.preview(refs, "Shop", "a", -1, None)
    assert p.category == "c" and not p.uncertain
    assert not rules.preview(refs, "Shop", "a", 100, None).category
    assert not rules.preview(refs, "Shop", "other", -1, None).category
    post = dict(rule, stage="post", actions=[dict(field="category", value="d")])
    refs["rules"].append(post)
    assert rules.preview(refs, "Shop", "a", -100, None).category == "d"
    refs["rules"].append(cr.shape("p", "a", False, "d"))
    assert rules.preview(refs, "Shop", "a", -100, None).uncertain
    assert rules.condition(
        dict(field="amount", op="gt", options={"outflow": True}, value=50),
        dict(amount=-51),
    )
    assert not rules.condition(
        dict(field="imported_payee", op="contains", value="Shop "),
        dict(imported_payee="Shop"),
    )


def test_mixed_history_and_preferences():
    refs, rows = sample()
    api = Mock()
    api.category_preferences.return_value = True, {"p"}
    api.lookup.return_value = rows + [
        dict(rows[0], amount=500, category="d"),
        dict(rows[0], account="b", category="d"),
    ]
    api.suggest.return_value = dict(category="c", confidence=1)
    t = dict(TX, date=str(today()))
    policy.category(t, refs, api)
    assert t["category_source"] == "Consistent history" and t["category"] == "c"
    api.suggest.assert_not_called()
    api.lookup.return_value.append(dict(rows[0], is_parent=True, category=None))
    policy.category(t, refs, api)
    assert t["category"] is None
    api.suggest.assert_called_once_with(
        "Some Shop", {"c": "Food", "d": "Bills"}, ["c"] * 5, direction="outflow"
    )
    api.lookup.return_value = rows * 5 + [dict(rows[-1], category="d")]
    policy.category(t, refs, api)
    assert t["category"] is None and t["category_source"] == "AI suggestion"
    refs["category_preferences"] = True, set()
    policy.category(t, refs, api)
    assert api.suggest.call_count == 2 and "category_source" not in t


def configure(pair):
    s, c = pair
    assert c.get(PATH).status_code == 401
    login(c)
    refs, rows = sample()
    s.api.references = lambda: refs
    s.api.category_preferences = lambda: (True, {"p"})
    s.api.existing = rows
    s.api.save_category_rule = Mock()
    return refs, rows


def confirmation(c):
    result = c.get(PATH).json()
    [item] = [i for i in result["items"] if i.get("token")]
    return dict(
        token=item["token"],
        expires=result["expires"],
        confirm="update-in-actual" if item["previous"] else "create-in-actual",
    )


def test_guarded_creation(client):  # noqa: F811
    s, c = client
    refs, rows = configure(client)
    body = confirmation(c)
    assert c.post(PATH, json=dict(body, category="other")).status_code == 422
    assert c.post(PATH, json=dict(body, expires=0)).status_code == 409
    assert c.post(PATH, json=dict(body, confirm="update-in-actual")).status_code == 409
    assert (
        c.post(PATH, json=body, headers={"Origin": "https://bad.invalid"}).status_code
        == 403
    )
    rows[0]["category"] = "d"
    assert c.post(PATH, json=body).status_code == 409
    rows[0]["category"] = "c"
    refs["rules"].append(cr.shape("p", "a", False, "d"))
    assert c.post(PATH, json=body).status_code == 409
    refs["rules"].clear()
    s.api.save_category_rule.assert_not_called()
    assert c.post(PATH, json=body).is_success
    assert c.post(PATH, json=body).status_code == 409
    s.api.save_category_rule.assert_called_once_with(cr.shape("p", "a", False, "c"))


def test_splits_and_daily(client):  # noqa: F811
    s, c = client
    _, rows = configure(client)
    rows.append(dict(rows[0], id="split", is_parent=True, category=None))
    cr.daily(s)
    r = c.get(PATH).json()
    assert (
        r["last"]["updates"] == 0 and r["total"] == 5 and "token" not in r["items"][0]
    )
    assert r["items"][0]["reason"] == "Split purchase on file"
    s.api.save_category_rule.assert_not_called()


def test_repeated_changes(client):  # noqa: F811
    s, c = client
    refs, rows = configure(client)
    refs["rules"] = [dict(cr.shape("p", "a", False, "d"), id="existing")]

    refs["rules"][0]["actions"][0]["options"] = {"splitIndex": 0}
    for condition in refs["rules"][0]["conditions"]:
        condition["type"] = "number" if condition["field"] == "amount" else "id"
    for i in range(3):
        mid = "correction" + str(i)
        s.store.enqueue(mid)
        s.store.run(
            "insert into item(mid,idx,merchant,state,payload,mode) values(?,1,'Some Shop','completed','{}','dry-run')",
            (mid,),
        )
        baseline = ledger_snapshot([(1, dict(rows[i], category="d"))])
        s.store.run(
            "insert into observation(mid,ledger_baseline) values(?,?)",
            (mid, json.dumps(baseline)),
        )
        if i < 2:
            assert not any(x.get("token") for x in c.get(PATH).json()["items"])
    body = confirmation(c)
    assert body["confirm"] == "update-in-actual"
    assert c.post(PATH, json=body).is_success
    s.api.save_category_rule.assert_called_once_with(
        dict(cr.shape("p", "a", False, "c"), id="existing")
    )
    refs["rules"][0]["conditions"].pop()
    assert not any(x.get("token") for x in c.get(PATH).json()["items"])


def test_bridge_settings_and_write_boundary():
    import httpx
    import pytest

    from budget.clients import Clients

    calls = []

    def respond(request):
        data = json.loads(request.content)
        calls.append((request.method, request.url.path, data))
        if "ActualQLquery" in data:
            table = data["ActualQLquery"]["table"]
            return httpx.Response(
                200,
                json={
                    "data": []
                    if table == "preferences"
                    else [
                        {"id": "p", "learn_categories": True},
                        {"id": "q", "learn_categories": False},
                    ]
                },
            )
        return httpx.Response(200, json={"data": {"id": "saved"}})

    with httpx.Client(transport=httpx.MockTransport(respond)) as h:
        a = Clients(dict(BUDGET_ID="x", ACTUAL_KEY="test", MODE="dry-run"), h)
        assert a.category_preferences() == (True, {"p"})
        for path in ("/rules", "/run-query", "/transactions"):
            with pytest.raises(PermissionError):
                a.actual(path, "POST")
        rule = cr.shape("p", "a", True, "c")
        a.save_category_rule(rule)
        a.save_category_rule(dict(rule, id="one"))
        assert calls[-2] == ("POST", "/v1/budgets/x/rules", {"rule": rule})
        assert calls[-1][:2] == ("PATCH", "/v1/budgets/x/rules/one")


def test_overlap_and_disabled(client):  # noqa: F811
    s, c = client
    refs, rows = configure(client)
    scoped = cr.shape("p", "a", False, "d")
    scoped["conditions"][-1]["value"] = -900
    refs["rules"].append(scoped)
    assert c.get(PATH).json()["items"][0]["reason"] == "Check overlapping rules"
    refs["rules"] = [cr.shape("p", "a", True, "d")]
    confirmation(c)
    s.api.category_preferences = lambda: (False, set())
    assert not c.get(PATH).json()["items"]
    s.api.save_category_rule.assert_not_called()


def test_ambiguous_save_not_retried(client):  # noqa: F811
    s, c = client
    configure(client)
    action = confirmation(c)
    s.api.save_category_rule.side_effect = TimeoutError
    assert c.post(PATH, json=action).status_code == 502
    assert c.post(PATH, json=action).status_code == 409
    assert s.api.save_category_rule.call_count == 1


def test_rule_removal_confirmation(client):  # noqa: F811
    s, c = client
    refs, rows = configure(client)
    refs["rules"] = [dict(cr.shape("p", "a", False, "c"), id=i) for i in ["r1", "r2"]]
    s.api.remove_category_rule = Mock()
    cr.daily(s)
    report = c.get(PATH).json()
    [item] = [r for r in report["health"] if r.get("remove")]
    body = dict(
        token=item["remove"], confirm="remove-in-actual", expires=report["expires"]
    )
    for changes in [
        dict(expires=0),
        dict(confirm="create-in-actual"),
        dict(token=item["keep"]),
    ]:
        assert c.post(PATH, json=dict(body, **changes)).status_code == 409
    rows[0]["category"] = "d"
    assert c.post(PATH, json=body).status_code == 409
    rows[0]["category"] = "c"
    refs["rules"][0]["actions"][0]["value"] = "d"
    assert c.post(PATH, json=body).status_code == 409
    assert all(
        "remove" not in r and "Conflicting" in str(r["reasons"])
        for r in c.get(PATH).json()["health"]
    )
    refs["rules"][0]["actions"][0]["value"] = "c"
    s.api.remove_category_rule.assert_not_called()
    assert c.post(PATH, json=body).is_success
    assert c.post(PATH, json=body).status_code == 409
    s.api.remove_category_rule.assert_called_once_with(item["id"])
    s.api.save_category_rule.assert_not_called()


def test_usage_window(client):  # noqa: F811
    s, c = client
    refs, rows = configure(client)
    rule = dict(cr.shape("p", "a", True, "c"), id="test")
    refs["rules"] = [rule]

    def get():
        return c.get(PATH).json()["health"][0]

    assert get()["days"] == 0
    for days, status in [(90, "Monitor"), (180, "Needs review"), (365, "Needs review")]:
        s.store.run("update tally_rule_watch set first_day=last_day-?", (days,))
        view = get()
        assert view["status"] == status and ("remove" in view) == (days == 365)
    rows.append(dict(rows[0], amount=200, is_parent=True, id="split"))
    assert "remove" not in get()
    rows.pop()
    rows[0]["amount"] = 200
    assert get()["status"] == "Healthy" and "remove" not in get()
    rule["actions"][0]["value"] = "missing"
    assert get()["status"] == "Broken" and get()["days"] == 0
    rule["actions"].append(dict(op="set", field="notes", value="test"))
    assert get()["count"] is None and "remove" not in get()


def test_keep_and_explain(client):  # noqa: F811
    s, c = client
    refs, rows = configure(client)
    refs["rules"] = [dict(cr.shape("p", "a", False, "d"), id="test")]
    s.api.explain_exception = Mock(
        return_value=dict(
            action="monitor",
            confidence="low",
            explanation="Possible override.",
            reason="Review more evidence.",
        )
    )
    report = c.get(PATH).json()
    [r] = report["health"]
    assert r["compared"] == 5 and not r["agreed"]
    s.api.explain_exception.assert_not_called()
    for op in ["explain", "keep"]:
        res = c.post(
            PATH, json=dict(confirm=op, token=r[op], expires=report["expires"])
        )
        assert res.is_success
        if op == "explain":
            assert res.json()["advice"]["action"] == "monitor"
            assert "Shop" not in str(s.api.explain_exception.call_args)
    assert c.get(PATH).json()["health"][0]["kept"]
    rows[0]["category"] = rows[1]["category"] = "d"
    assert not c.get(PATH).json()["health"][0]["kept"]
    s.api.save_category_rule.assert_not_called()


def test_bridge_removal():
    import httpx
    import pytest

    from budget.clients import Clients

    calls = []

    def respond(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(
            200,
            json={"message": "Rule deleted"}
            if request.method == "DELETE"
            else {"data": []},
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as h:
        a = Clients(dict(BUDGET_ID="x", ACTUAL_KEY="test", MODE="dry-run"), h)
        with pytest.raises(PermissionError):
            a.actual("/rules/test", "DELETE")
        a.remove_category_rule("test")
        assert calls == [
            ("DELETE", "/v1/budgets/x/rules/test"),
            ("GET", "/v1/budgets/x/rules"),
        ]
