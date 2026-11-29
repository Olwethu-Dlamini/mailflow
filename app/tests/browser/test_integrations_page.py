"""The Integrations dialog as an admin uses it, against the demo's stand-ins (deck/demo_n8n.py):
the status check, connecting a mailbox and changing its sign-in, replying over SMTP, switching the AI."""

import demo_n8n
from conftest import sign_in
from demo_n8n import GOOD_KEY, GOOD_PASSWORD, FakeSmtp


def open_integrations(page, tab="Mailboxes"):
    page.click("#user-btn")
    page.click("#open-integrations")
    # It opens on Status, which checks everything at once.
    page.wait_for_selector("#integrations-dialog[open] .status-summary:not(.running)")
    if tab:
        page.get_by_role("tab", name=tab).click()
        page.wait_for_selector("#integrations-dialog[open] table.mailboxes")


def labels(page):
    return page.locator("table.mailboxes tbody .mailbox-name b").all_text_contents()


def test_staff_have_no_integrations(page):
    sign_in(page, "thabo@mailflow.example")
    page.click("#user-btn")
    assert page.locator("#open-integrations").is_hidden()
    assert page.locator("#open-password").is_visible()


def test_the_status_tab_checks_everything_and_leads_to_the_fix(page):
    sign_in(page)
    open_integrations(page, tab=None)
    assert page.locator(".status-summary").text_content().startswith("Working; 1 thing needs a look")  # press@ is paused
    assert page.locator(".check-group[aria-label='n8n'] li.check.ok").count() == 2
    paused = page.locator(".check-group[aria-label='Mailbox press@'] li.check.warn")
    assert "Paused" in paused.text_content()
    paused.get_by_role("button", name="Fix").click()
    page.wait_for_selector("table.mailboxes")

    # A new password for hello@: refused first, then tested and swapped in.
    page.locator("tr", has=page.locator("b", has_text="hello@")).get_by_role("button", name="Sign-in…").click()
    form = page.locator("#integrations-body form")
    assert form.locator("h3").text_content() == "Sign-in for hello@"
    form.locator("input[name=user]").fill("hello@mailflow.example")
    form.locator("input[name=password]").fill("old password")
    form.locator("button[type=submit]").click()
    page.wait_for_selector("#integrations-body .error:not([hidden])")
    assert "refused the sign-in" in form.locator(".error").text_content()
    form.locator("input[name=password]").fill(GOOD_PASSWORD)
    form.locator("button[type=submit]").click()
    page.wait_for_function("() => document.querySelector('#toast')?.textContent === 'hello@ signs in with the new settings.'")

    # Reopened, the form shows what was saved (never the password); Status checks again.
    page.locator("tr", has=page.locator("b", has_text="hello@")).get_by_role("button", name="Sign-in…").click()
    assert form.locator("input[name=host]").input_value() == "imap.gmail.com"
    assert form.locator("input[name=user]").input_value() == "hello@mailflow.example"
    assert form.locator("input[name=password]").input_value() == ""
    # Its reply settings start from that sign-in: Gmail's SMTP server and the same address.
    page.locator("tr", has=page.locator("b", has_text="hello@")).get_by_role("button", name="Replies…").click()
    assert form.locator("h3").text_content() == "Replies from hello@"
    assert form.locator("input[name=host]").input_value() == "smtp.gmail.com"
    assert form.locator("input[name=user]").input_value() == "hello@mailflow.example"
    page.get_by_role("tab", name="Status").click()
    page.wait_for_selector(".status-summary:not(.running)")
    assert page.locator(".check-group[aria-label='Mailbox hello@']").count() == 1


def test_connect_a_mailbox_then_reply_from_it_over_smtp(page):
    FakeSmtp.sent.clear()
    sign_in(page)
    open_integrations(page)
    assert labels(page) == ["hello@", "press@", "sponsors@"]

    form = page.locator("#integrations-body form")
    form.locator("input[name=label]").fill("support@")
    form.locator("input[name=user]").fill("support@mailflow.example")
    form.locator("input[name=password]").fill("wrong password")
    form.locator("button[type=submit]").click()
    page.wait_for_selector("#integrations-body .error:not([hidden])")
    assert "refused the sign-in" in form.locator(".error").text_content()
    assert labels(page) == ["hello@", "press@", "sponsors@"]

    form.locator("input[name=password]").fill(GOOD_PASSWORD)
    form.locator("button[type=submit]").click()
    page.wait_for_function("() => [...document.querySelectorAll('table.mailboxes .mailbox-name b')].some((b) => b.textContent === 'support@')")
    assert page.locator("#toast").text_content().startswith("support@ is connected")
    # Straight on to its replies, with the sign-in filled in from the mailbox (Gmail is preselected).
    smtp = page.locator("#integrations-body form")
    assert smtp.locator("h3").text_content() == "Replies from support@"
    assert smtp.locator("input[name=host]").input_value() == "smtp.gmail.com"
    assert smtp.locator("input[name=from_address]").input_value() == "support@mailflow.example"

    # Replies for an existing mailbox: sponsors@, then answer one of its emails from the page.
    page.locator("tr", has=page.locator("b", has_text="sponsors@")).get_by_role("button", name="Replies…").click()
    smtp = page.locator("#integrations-body form")
    smtp.locator("input[name=host]").fill("smtp.mailflow.example")
    smtp.locator("input[name=user]").fill("sponsors@mailflow.example")
    smtp.locator("input[name=password]").fill(GOOD_PASSWORD)
    smtp.locator("input[name=from_address]").fill("sponsors@mailflow.example")
    smtp.locator("input[name=from_name]").fill("Hackathon sponsors desk")
    smtp.locator("button[type=submit]").click()
    page.wait_for_function("() => document.querySelector('#toast')?.textContent.includes('now go out over SMTP')")
    row = page.locator("tr", has=page.locator("b", has_text="sponsors@"))
    assert "SMTP · sponsors@mailflow.example" in row.text_content()
    page.keyboard.press("Escape")

    page.goto("/?view=all&id=3")  # Gold sponsorship: contract and invoice, to sponsors@
    page.wait_for_selector("form.reply textarea")
    page.fill("form.reply textarea", "The contract and invoice are attached.")
    page.click("form.reply button[type=submit]")
    page.wait_for_function("() => document.querySelector('#toast')?.textContent.startsWith('Reply sent')")
    sent = FakeSmtp.sent[-1]
    assert sent["From"] == "Hackathon sponsors desk <sponsors@mailflow.example>"
    assert sent["In-Reply-To"] == "<demo-3@mailflow.example>"
    assert sent["Subject"] == "Re: Gold sponsorship: contract and invoice"


def test_switch_the_ai_to_a_cloud_provider_with_a_checked_key(page):
    sign_in(page)
    open_integrations(page)
    page.get_by_role("tab", name="AI that sorts").click()
    assert "Mistral on your own server" in page.locator(".tab-panel").text_content()
    form = page.locator("#integrations-body form")
    form.locator("select[name=provider]").select_option("openai")
    assert "go to OpenAI" in form.locator(".note").text_content()
    form.locator("input[name=api_key]").fill("not-a-key")
    form.get_by_role("button", name="Check key").click()
    page.wait_for_function("() => document.querySelector('#integrations-body .error:not([hidden])')?.textContent.includes('refused')")
    form.locator("input[name=api_key]").fill(GOOD_KEY)
    form.get_by_role("button", name="Check key").click()
    page.wait_for_function("() => document.querySelector('#integrations-body .error.ok')?.textContent.startsWith('The key works')")
    assert page.locator("#ai-models option").count() == 2
    form.locator("input[name=model]").fill("model-small")
    form.get_by_role("button", name="Use this model").click()
    page.wait_for_function("() => document.querySelector('.tab-panel b')?.textContent.startsWith('OpenAI · model-small')")
    assert demo_n8n.GOOD_KEY not in page.content()
