"""Accounts in the page: two-step sign-in from the account menu and at the next sign-in, deleting an
account from Settings → Team, and Forgot password with a reset link sent to a stand-in SMTP server
(deck/demo_n8n.FakeSmtp, which the demo app sends through)."""

import re
import time

from conftest import PASSWORD, sign_in
from demo_n8n import GOOD_PASSWORD, FakeSmtp

from mailflow import auth

NEW_PASSWORD = "a brand new passphrase"


def open_menu_item(page, item):
    page.click("#user-btn")
    page.click(item)


def test_two_step_sign_in_set_up_from_the_menu_then_asked_at_the_next_sign_in(page):
    sign_in(page)
    open_menu_item(page, "#open-two-step")
    dialog = page.locator("#two-step-dialog")
    dialog.locator("input[name=password]").fill(PASSWORD)
    dialog.get_by_role("button", name="Set it up").click()
    qr = dialog.locator("img.qr")
    qr.wait_for()
    assert qr.get_attribute("src").startswith("data:image/svg+xml")  # drawn by the server: no other site asked
    secret = dialog.locator(".secret").text_content()
    step = int(time.time() // 30)
    dialog.locator("input[name=code]").fill(auth.totp(secret, step))
    dialog.get_by_role("button", name="Turn on").click()
    codes = dialog.locator(".recovery-codes li")
    codes.first.wait_for()
    assert codes.count() == 10
    dialog.get_by_role("button", name="Done").click()

    open_menu_item(page, "#logout")
    page.wait_for_url("**/login")
    page.fill("input[name=email]", "demo@mailflow.example")
    page.fill("input[name=password]", PASSWORD)
    page.click("#login-form button[type=submit]")
    page.wait_for_selector("#code-form:not([hidden])")
    assert page.locator("h1").text_content() == "Two-step sign-in"
    page.fill("#code-form input[name=code]", "000000")
    page.click("#code-form button[type=submit]")
    page.wait_for_selector("#login-error:not([hidden])")
    assert "Wrong code" in page.locator("#login-error").text_content()
    # The step the set-up used is spent; the next one (accepted one step ahead) signs in.
    page.fill("#code-form input[name=code]", auth.totp(secret, max(step, int(time.time() // 30)) + 1))
    page.click("#code-form button[type=submit]")
    page.wait_for_selector(".item")


def test_an_admin_deletes_an_account_from_team_after_typing_the_name(page):
    sign_in(page)
    page.goto("/#settings/team")
    row = page.locator(".set-row", has_text="Thabo Nkosi")
    row.get_by_role("button", name="Delete").click()
    dialog = page.locator("#delete-dialog")
    confirm = dialog.get_by_role("button", name="Delete for good")
    assert confirm.is_disabled()
    dialog.locator("input[name=name]").fill("Thabo")
    assert confirm.is_disabled()
    dialog.locator("input[name=name]").fill("Thabo Nkosi")
    confirm.click()
    page.wait_for_selector("#toast:has-text(\"Thabo Nkosi's account is deleted\")")
    page.wait_for_function("() => document.querySelector('.set-list') && !document.querySelector('.set-list').textContent.includes('Thabo')")
    assert page.locator(".set-row", has_text="Olwethu Dlamini").get_by_text("That's you").is_visible()


def test_forgot_password_sends_a_link_that_sets_a_new_password(page):
    FakeSmtp.sent.clear()
    FakeSmtp.recipients.clear()
    page.goto("/login")
    assert not page.locator("#forgot-open").is_visible()  # no mailbox picked yet: no "Forgot password?"

    # An admin sets up SMTP for hello@ and picks it in Settings → Team.
    sign_in(page)
    answer = page.evaluate("""async (password) => (await fetch("/api/integrations/mailboxes/hello@/smtp", {
        method: "PUT", headers: {"Content-Type": "application/json", "X-MailFlow": "1"},
        body: JSON.stringify({host: "smtp.example.com", port: 465, security: "ssl", user: "hello@example.com",
                              password, from_address: "hello@example.com", from_name: "HackDay"})})).status""", GOOD_PASSWORD)
    assert answer == 200
    page.goto("/#settings/team")
    panel = page.locator("form[aria-label='Send account emails from']")
    panel.locator("select[name=mailbox]").select_option("hello@")
    panel.get_by_role("button", name="Save").click()
    panel.get_by_text("Reset links now come from hello@.").wait_for()
    open_menu_item(page, "#logout")
    page.wait_for_url("**/login")

    page.click("#forgot-open")
    page.fill("#forgot-form input[name=email]", "thabo@mailflow.example")
    page.click("#forgot-form button[type=submit]")
    page.wait_for_selector("#login-error.ok:not([hidden])")
    assert FakeSmtp.recipients == [["thabo@mailflow.example"]]
    link = re.search(r"http://\S+/reset#\S+", FakeSmtp.sent[0].get_content()).group(0)

    page.goto(link)
    page.wait_for_selector("#reset-form:not([hidden])")
    assert "#" not in page.url  # the token is out of the address bar (and history) at once
    page.fill("#reset-form input[name=password]", NEW_PASSWORD)
    page.fill("#reset-form input[name=again]", NEW_PASSWORD)
    page.click("#reset-form button[type=submit]")
    page.wait_for_url("**/login")
    assert "New password set" in page.locator("#login-error").text_content()
    page.fill("input[name=email]", "thabo@mailflow.example")
    page.fill("input[name=password]", NEW_PASSWORD)
    page.click("#login-form button[type=submit]")
    page.wait_for_selector(".item")
