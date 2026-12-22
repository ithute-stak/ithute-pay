"""Run with Playwright and Chromium. Every HTTP request is intercepted."""
import json
import os
from uuid import uuid4

from playwright.sync_api import sync_playwright, expect
from routers.iveri_laboratory import laboratory


def test_lab_browser():
    shell = laboratory()
    profile = dict(merchant_id=str(uuid4()), application_id=str(uuid4()),
                   merchant="Sample", application="Test", version=2)
    base = "/api/v1/admin/iveri/merchants/{merchant_id}/applications/{application_id}/environment-profiles/sandbox/debit-certification-test".format(**profile)
    attempt = dict(trace="TRACE", profile_version=2, audit_id=str(uuid4()), reference="SAMPLE", outcome="response_review_required",
                   gateway_evidence={"diagnostic": {"Code": "255"}})
    observation = dict(trace="TRACE", profile_version=2, debit_audit_id=attempt["audit_id"], reference="SAMPLE",
                       outcome="correlation_mismatch", gateway_evidence={
                           "diagnostic": {"field_mismatches": {"MerchantTrace": "missing"}}})
    ledger_base = base.rsplit("/", 1)[0]
    token = str(uuid4())
    replies = {ledger_base + "/sandbox-tokens": {"tokens": [{"id":token, "version":3}]},"/api/v1/auth/me": {"role": "platform_admin"},
               "/iveri-test/profiles": {"profiles": [profile]},
               base: {"environment": "sandbox", "attempt": attempt},
               base + "/status": {"environment": "sandbox", "observations": [
                   observation, dict(observation, trace="OTHER", outcome="unrelated")]}}
    errors, calls = [], []

    def serve(route):
        path = route.request.url.removeprefix("https://lab.invalid")
        calls.append((route.request.method, path))
        if path == "/iveri-test":
            route.fulfill(body=shell.body, headers=dict(shell.headers))
        elif path in replies:
            route.fulfill(json=replies[path])
        else:
            errors.append(path)
            route.abort()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        page = browser.new_page()
        page.set_default_timeout(4000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", serve)
        page.goto("https://lab.invalid/iveri-test")
        expect(page.locator("#profile")).to_have_value("0")
        page.click("#studioTab")
        count = len(calls)
        for i in range(15):
            page.select_option("#fixture", str(i))
            page.click("#simulate")
            assert "Simulation only" in page.inner_text("#demoResult")
            assert json.loads(page.inner_text("#packet"))["body"]["Transaction"]["Mode"] == "Test"
        page.click("#challenge")
        assert "completed" in page.inner_text("#demoResult")
        page.select_option("#method", "token")
        assert not page.inner_text("#packet")
        page.select_option("#fixture", "0")
        page.select_option("#authMode", "Digest")
        page.fill("#minor", "350")
        packet = json.loads(page.inner_text("#packet"))
        assert "AuthenticationKey" in packet["headers"]
        assert packet["body"]["Transaction"]["Amount"] == "350"
        assert packet["body"]["Transaction"]["PANFormat"] == "TransactionIndex"
        page.fill("#minor", "0")
        assert not page.inner_text("#packet")
        page.click("#resetDemo")
        for width in (390, 1280):
            page.set_viewport_size({"width": width, "height": 850})
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        assert len(calls) == count
        page.click("#consoleTab")
        page.click("summary:text('Reconcile saved debit')")
        page.click("#review")
        expect(page.locator("#ledger")).to_contain_text("MerchantTrace")
        assert "255" in page.inner_text("#ledger")
        assert "unrelated" not in page.inner_text("#ledger")
        page.select_option("#operation", label=page.locator("#operation option").all_text_contents()[-1])
        page.click("#readTokens")
        page.select_option("#tokenList", "0")
        assert page.input_value("#arg-token_id") == token
        assert page.input_value("#arg-token_version") == "3"
        assert not page.is_checked("#arg-confirm_non_3ds_cit")
        page.select_option("#operation", label=page.locator("#operation option").all_text_contents()[-2])
        page.select_option("#arg-mpi", "cybersource")
        page.select_option("#arg-scenario", "challenge")
        assert json.loads(page.input_value("#args"))["mpi"] == "cybersource"
        assert all(method == "GET" for method, _ in calls)
        # Prevent navigation and inspect the exact form submitted by the console.
        page.evaluate("""() => {
            window.sent = null;
            HTMLFormElement.prototype.submit = function() {
                window.sent = {action:this.action, fields:Object.fromEntries(new FormData(this))};
            };
        }""")
        replies[ledger_base+"/3ds-enrollment"] = {
            "endpoint":"https://portal.nedsecure.co.za/threedsecure/EnrollmentInitial",
            "fields":dict(Amount="100", Currency="LSL", MerchantReference="lab3ds-sample",
                PAN="private-test-fixture", ApplicationID="test-app", ExpiryDate="012029",
                ReturnUrl="https://api.pay.ithute.co.ls/iveri-test/3ds-return")}
        page.on("dialog", lambda dialog: dialog.accept())
        for name in ("confirm_test_application", "confirm_test_instrument", "confirm_mpi"):
            page.check("#arg-"+name)
        page.click("#run")
        expect(page.locator("#response")).to_contain_text("browser_handoff")
        assert page.evaluate("window.sent.fields.PAN") == "private-test-fixture"
        assert "private-test-fixture" not in page.inner_text("#response")
        assert calls[-1] == ("POST", ledger_base+"/3ds-enrollment")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    test_lab_browser()
