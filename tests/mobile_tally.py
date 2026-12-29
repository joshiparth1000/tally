"""Exercise the built Tally frontend over HTTPS with fake banking data."""

import os
import re
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from fastapi.responses import FileResponse
from playwright.sync_api import sync_playwright
from starlette.staticfiles import StaticFiles
from test_category_review import sample
from test_processor import TX, build

from budget.access import issue
from budget.category_review import shape
from budget.receipt import today
from budget.web import create


def run(engine):
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
        d = Path(folder)
        s = build(d, False, [dict(TX, requires_review=True)])
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        origin = f"https://127.0.0.1:{sock.getsockname()[1]}"
        s.api.env = dict(
            s.api.env,
            TALLY_PASSWORD="testing",
            RECEIPT_MODE="dry-run",
            PUBLIC_URL=origin,
        )
        app = create(s)

        headers = dict(
            re.findall(
                r'add_header ([\w-]+) "([^"]+)" always;',
                Path("frontend/nginx.conf").read_text(),
            )
        )
        assert headers["Referrer-Policy"] and headers["Content-Security-Policy"]

        @app.middleware("http")
        async def frontend(request, call_next):
            if request.method == "GET" and request.url.path in (
                "/",
                "/login",
                "/activity",
                "/transactions",
                "/refunds",
                "/merchants",
                "/rules",
                "/exceptions",
                "/coverage",
                "/health",
                "/inbox",
                "/receipts",
                "/review",
                "/reconcile",
                "/tally.svg",
            ):
                return FileResponse(
                    "frontend/dist/"
                    + (
                        "tally.svg"
                        if request.url.path == "/tally.svg"
                        else "index.html"
                    ),
                    headers=headers,
                )
            return await call_next(request)

        app.mount("/assets", StaticFiles(directory="frontend/dist/assets"))
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                "k",
                "-out",
                "c",
                "-subj",
                "/CN=localhost",
                "-days",
                "1",
            ],
            check=True,
            cwd=d,
            stderr=subprocess.DEVNULL,
        )
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                ssl_keyfile=str(d / "k"),
                ssl_certfile=str(d / "c"),
                access_log=False,
                log_level="error",
            )
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        until = time.monotonic() + 10
        while not server.started:
            assert time.monotonic() < until
            time.sleep(0.05)
        browser = getattr(pw, engine).launch(
            executable_path=os.getenv(
                "CHROME_PATH" if engine == "chromium" else "WEBKIT_PATH"
            )
        )
        page = browser.new_page(
            viewport={"width": 390, "height": 844},
            ignore_https_errors=True,
            is_mobile=True,
            has_touch=True,
        )
        page.set_default_timeout(7000)
        errors = []
        page.on("pageerror", errors.append)

        home_bar = {}

        def check(selector, name):
            page.wait_for_selector(selector)
            for width in (390, 320, 820, 1280):
                page.set_viewport_size({"width": width, "height": 844})
                assert page.evaluate(
                    "document.documentElement.scrollWidth<=innerWidth"
                ), (name, width)
                if width <= 820 and name in {
                    "home",
                    "receipt",
                    "reconcile",
                    "comparison",
                    "edit",
                }:
                    bounds = page.locator(".sidebar .nav > *").evaluate_all(
                        """tabs => tabs.map(tab => {
                            const {x,width,height} = tab.getBoundingClientRect();
                            return [x,width,height].map(Math.round);
                        })"""
                    )
                    assert len(bounds) == 5 and all(
                        abs(w - width / 5) <= 3 for _, w, _ in bounds
                    ), (name, width, bounds)
                    if name == "home":
                        home_bar[width] = bounds
                    else:
                        assert bounds == home_bar[width], (
                            name,
                            width,
                            bounds,
                            home_bar[width],
                        )
                if width == 390 and os.environ.get("TALLY_SCREENSHOTS"):
                    page.screenshot(path=f"/tmp/tally-{name}.png")

        try:
            page.goto(origin + "/activity?tab=transactions&transaction=1")
            check("[name=password]", "login")
            page.fill("[name=password]", "testing")
            page.click("button.solid")
            page.wait_for_url(origin + "/transactions?transaction=1")
            page.wait_for_selector(".timeline strong")
            page.goto(origin)
            check(".hero", "home")
            assert page.locator(".secondary-nav").is_visible()
            page.click("button[aria-label='Toggle sidebar']")
            assert page.locator(".compact").count()
            page.click("button[aria-label='Toggle sidebar']")
            page.set_viewport_size({"width": 390, "height": 844})
            page.click(".more-trigger")
            page.wait_for_selector(".more-sheet")
            assert page.locator(".more-sheet a").count() == 8
            assert (
                page.locator(".more-sheet a[target=_blank]").get_attribute("href")
                == "https://budget.pajos.us"
            )
            if os.environ.get("TALLY_SCREENSHOTS"):
                page.wait_for_timeout(350)
                page.screenshot(path=f"/tmp/tally-menu-{engine}.png")
            page.set_viewport_size({"width": 320, "height": 480})
            page.locator(".more-sheet a[target=_blank]").scroll_into_view_if_needed()
            assert page.evaluate(
                "document.querySelector('.more-sheet').scrollWidth<=innerWidth"
            )
            page.keyboard.press("Escape")
            page.wait_for_selector(".more-sheet", state="hidden")
            page.click(".more-trigger")
            page.click(".more-sheet a[href='/transactions']")
            page.wait_for_selector(".rowlink")
            assert page.locator(".more-trigger").get_attribute("aria-current") == "true"
            page.fill("input[type=search]", "Shop")
            page.wait_for_selector(".rowlink")
            page.click(".rowlink")
            page.wait_for_selector(".timeline strong")
            page.evaluate("window.scrollTo(0,120)")
            page.wait_for_function("scrollY>=115")
            page.click(".nav a[href='/inbox']")
            page.wait_for_selector("h1")
            page.go_back()
            page.wait_for_selector(".rowlink")
            assert page.input_value("input[type=search]") == "Shop"
            page.wait_for_selector(".timeline strong")
            page.wait_for_function("scrollY>=115")
            page.goto(origin + "/activity?view=automatic")
            page.wait_for_url(origin + "/transactions?view=automatic")
            page.goto(origin + "/activity")
            check(".rowlink", "activity")
            page.click(".rowlink")
            page.wait_for_selector(".timeline strong")
            check(".insight dl", "evidence")
            page.goto(origin + "/?health=1")
            check("text=Scan Gmail", "health")
            assert page.url == origin + "/health"
            check(".health-bars", "system-health")
            page.get_by_role("button", name="30d").click()
            page.wait_for_selector(".health-bars g:nth-child(30)")
            page.select_option("[aria-label='Chart metric']", "agreement")
            page.get_by_role("button", name="Previous period").click()
            page.get_by_role("button", name="24h").click()
            page.wait_for_selector(".health-bars g:nth-child(24)")
            page.select_option("[aria-label='Chart metric']", "transactions")
            page.locator("#processing a[href*='view=processed']").click()
            page.wait_for_url("**/transactions?view=processed*")
            page.wait_for_selector("[aria-label='Search transactions']")
            page.goto(origin + "/activity?tab=merchants")
            check("[aria-label='Find a merchant']", "merchants")
            s.api.existing = [
                dict(
                    id=str(i),
                    date=str(today()),
                    amount=amount,
                    cleared=True,
                    account="a",
                    imported_payee="Example Shop",
                )
                for i, amount in enumerate([-1500, 500])
            ]
            page.goto(origin + "/activity?tab=refunds")
            page.select_option("[aria-label='Refund account']", "a")
            check("text=Match credit", "refunds")
            page.click("text=Expect a refund")
            page.click("text=Track refund")
            page.wait_for_selector("text=Stop tracking")
            page.once("dialog", lambda dialog: dialog.accept())
            page.click("text=Match credit")
            page.wait_for_selector("text=Unlink")
            page.wait_for_selector("text=$10.00 outstanding")
            s.api.existing = []
            page.goto(origin + "/reconcile")
            check("select[name=account]", "reconcile")
            page.select_option("select[name=account]", "a")
            page.set_input_files(
                "[name=files]",
                {
                    "name": "statement.csv",
                    "mimeType": "text/csv",
                    "buffer": b"Date,Amount,Description\n2026-12-04,-10.50,Test store\n",
                },
            )
            page.click("#content button.primary")
            check("#projection", "comparison")
            page.goto(origin)
            page.get_by_text("Statement discrepancies").click()
            check("#find-row", "resumed")
            assert not page.locator("input[name=files]").count()
            assert page.locator(".choice select").count() == 1
            assert (
                s.store.run("select state from proposal where kind='missing'")[0][
                    "state"
                ]
                == "inline"
            )
            page.locator(".choice select").select_option("keep")
            page.get_by_text("Save selections").click()
            page.get_by_text("Decisions saved", exact=False).wait_for()
            page.reload()
            page.get_by_text("No pending statement discrepancies remain.").wait_for()
            page.wait_for_selector("input[name=files]")
            page.context.clear_cookies()
            page.goto(origin + "/reconcile?resume=1")
            page.fill("[name=password]", "testing")
            page.click("button.solid")
            page.get_by_text("No pending statement discrepancies remain.").wait_for()
            page.goto(origin + "/receipts")
            check("#workspace", "receipt")
            page.goto(origin + "/inbox")
            check("article", "inbox")
            page.get_by_text("Edit", exact=True).first.click()
            check("input[name=merchant]", "edit")
            page.goto(origin + "/inbox")
            page.get_by_text("Approve", exact=True).first.click()
            page.wait_for_selector(".success")
            assert not s.store.pending(1)
            s.store.run(
                """update item set state='completed',outcome='simulated',payload=json_set(payload,'$.date',?) where id=1""",
                (str(today()),),
            )
            s.store.run(
                "insert into pattern(fingerprint,bank,kind,status,verified,observations,failures) values('sample','chase','purchase','investigate',0,2,1)"
            )
            page.goto(origin + "/inbox")
            s.api.explain_exception = lambda evidence: {}
            check("text=Analyze & review", "exceptions")
            page.click("text=Analyze & review")
            check("text=Retry AI analysis", "retry-analysis")
            s.api.explain_exception = lambda evidence: dict(
                explanation="Validation has too little evidence.",
                reason="Wait for independent confirmation.",
                action="monitor",
                confidence="medium",
            )
            page.get_by_role("button", name="Retry AI analysis").click()
            check("text=AI suggestion", "analysis")
            page.get_by_role("button", name="Keep learning automatically").click()
            page.wait_for_selector("text=Monitoring continues")
            page.goto(origin + "/activity?tab=exceptions")
            page.wait_for_selector("text=Keep learning automatically")
            original = s.api.references
            refs, rows = sample()
            s.api.references = lambda: refs
            s.api.existing = rows
            s.api.category_preferences = lambda: (True, {"p"})
            saved = []
            s.api.save_category_rule = saved.append
            page.goto(origin + "/activity?tab=rules")
            page.locator("summary", has_text="Suggested rules · 1").click()
            page.locator("summary", has_text="Some Shop").click()
            check("text=Review rule", "category-evidence")
            page.get_by_role("button", name="Review rule", exact=True).click()
            check(".confirm-rule", "category-confirm")
            assert not saved
            page.locator(".confirm-rule").get_by_text("Cancel").click()
            assert not saved
            page.locator("summary", has_text="Suggested rules · 1").click()
            page.locator("summary", has_text="Some Shop").click()
            page.get_by_role("button", name="Review rule", exact=True).click()
            page.get_by_role("button", name="Create rule in Actual", exact=True).click()
            page.wait_for_selector("text=Rule saved in Actual")
            assert len(saved) == 1
            refs["rules"] = [
                dict(shape("p", "a", False, "c"), id=i) for i in ("first", "second")
            ]
            s.api.remove_category_rule = saved.append
            page.reload()
            page.locator("summary", has_text="Rule health").click()
            page.locator(".rule-list .candidate summary").evaluate_all(
                "(els)=>els.forEach(el=>el.click())"
            )
            page.get_by_text("Review removal", exact=True).click()
            check(".danger-rule", "remove-rule")
            page.locator(".confirm-rule").get_by_text("Cancel").click()
            assert len(saved) == 1
            s.api.existing = []
            s.api.references = original
            check("text=Bank templates", "rules")
            if os.environ.get("TALLY_SCREENSHOTS"):
                page.evaluate("window.scrollTo(0,0)")
                page.screenshot(path=f"/tmp/tally-sidebar-{engine}.png")
            assert page.url == origin + "/rules"
            assert page.locator("h1").inner_text() == "Rules & Learning"
            page.locator("summary", has_text="How this template works").first.click()
            check("text=Example email", "guide")
            page.wait_for_selector("text=Validation progress")
            page.locator("summary", has_text="How this template works").first.click()
            page.once("dialog", lambda dialog: dialog.accept())
            page.get_by_role("button", name="Pause", exact=True).first.click()
            page.get_by_role("button", name="Resume", exact=True).first.wait_for()
            page.goto(origin + "/activity?tab=coverage")
            check("summary", "coverage")
            page.click("summary")
            page.click("text=Correct transaction")
            check("input[name=amount]", "correction")
            page.fill("input[name=amount]", "-24.50")
            page.click("text=Save dry-run correction")
            page.wait_for_selector("text=After correction")
            page.once("dialog", lambda dialog: dialog.accept())
            page.click("text=Discard projection")
            page.wait_for_selector("text=Simulate missing import")
            page.click(".profile")
            page.get_by_text("Sign out", exact=True).click()
            page.wait_for_selector("[name=password]")
            s.store.run("update access set created=0")
            page.goto(origin + "/review#" + issue(s.store, "upload"))
            check("select[name=account]", "email")
            assert "#" not in page.url
            page.goto(origin + "/inbox")
            page.wait_for_selector("[name=password]")
            assert not errors, errors
            print(engine, "Tally browser checks passed")
        except Exception:
            print(errors, page.locator("body").inner_text()[:440])
            raise
        finally:
            browser.close()
            server.should_exit = True
            thread.join(5)


if __name__ == "__main__":
    for name in ("chromium", "webkit"):
        run(name)
