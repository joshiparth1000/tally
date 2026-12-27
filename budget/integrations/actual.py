import httpx

from ..log import log
from .http import Transport, segment


class Actual(Transport):
    def __init__(self, env, http):
        super().__init__(env, http)
        self.base = (
            env.get("ACTUAL_URL", "http://actualbudget-api:5007/v1").rstrip("/")
            + "/budgets/"
            + segment(env["BUDGET_ID"])
        )

    def actual(self, path, method="GET", **kw):
        if method != "GET" and not self.live:
            raise PermissionError("dry run")
        value = self.request(
            method,
            self.base + path,
            headers={
                self.env.get("ACTUAL_HEADER", "X-API-KEY"): self.env["ACTUAL_KEY"]
            },
            **kw,
        )
        if value.get("error"):
            raise ValueError("Actual rejected request")
        if method == "GET" and not isinstance(value.get("data"), list):
            raise ValueError("Actual response missing data")
        return value.get("data")

    def category_preferences(self):
        # The bridge exposes read-only ActualQL selects over POST. Never accept
        # a query from the browser or relax the general dry-run write barrier.
        def select(query):
            data = self.request(
                "POST",
                self.base + "/run-query",
                headers={
                    self.env.get("ACTUAL_HEADER", "X-API-KEY"): self.env["ACTUAL_KEY"]
                },
                json={"ActualQLquery": query},
            ).get("data")
            if not isinstance(data, list):
                raise ValueError("Missing category preferences")
            return data

        try:
            setting = select(
                dict(
                    table="preferences",
                    select=["id", "value"],
                    filter={"id": "learn-categories"},
                )
            )
            if setting and str(setting[0]["value"]).lower() != "true":
                return False, set()
            flags = select(dict(table="payees", select=["id", "learn_categories"]))
            return True, {p["id"] for p in flags if p["learn_categories"] is True}
        except (
            httpx.HTTPError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
        ) as exc:
            log("category_preferences_unavailable", error=type(exc).__name__)
            return None, set()

    def references(self):
        refs = {
            key: self.actual("/" + key) for key in ("accounts", "payees", "categories")
        }
        refs["categories"] = [x for x in refs["categories"] if not x.get("hidden")]
        refs["rules"] = self.actual("/rules")
        return refs

    def lookup(self, account, start, end):
        return self.actual(
            "/accounts/" + segment(account) + "/transactions",
            params={"since_date": start, "until_date": end},
        )

    def save_category_rule(self, rule):
        # Owner confirmation only. The generic Actual adapter still rejects
        # every non-GET in dry-run, including transaction and rule writes.
        response = self.request(
            "PATCH" if "id" in rule else "POST",
            self.base + "/rules" + ("/" + segment(rule["id"]) if "id" in rule else ""),
            headers={
                self.env.get("ACTUAL_HEADER", "X-API-KEY"): self.env["ACTUAL_KEY"]
            },
            json={"rule": rule},
        )
        if response.get("error") or not response.get("data"):
            raise ValueError("Rule save unconfirmed")

    def remove_category_rule(self, rule_id):
        response = self.request(
            "DELETE",
            self.base + "/rules/" + segment(rule_id),
            headers={
                self.env.get("ACTUAL_HEADER", "X-API-KEY"): self.env["ACTUAL_KEY"]
            },
        )
        if (
            response.get("error")
            or response.get("message") != "Rule deleted"
            or any(r.get("id") == rule_id for r in self.actual("/rules"))
        ):
            raise ValueError("Rule removal unconfirmed")
