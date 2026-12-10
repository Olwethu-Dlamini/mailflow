"""Settings as an admin uses it, against the demo's stand-ins (deck/demo_n8n.py): the health line,
adding a mailbox (collecting and replies in one go) and changing its sign-in, replying over SMTP,
picking an AI model from the list, and the team."""

import demo_n8n
from conftest import sign_in
from demo_n8n import GOOD_KEY, GOOD_PASSWORD, FakeSmtp


def open_settings(page, section="Mailboxes"):
    page.click("#user-btn")
    page.click("#open-settings")
    page.wait_for_selector(".set-page")
    if section != "Mailboxes":
        page.locator(".set-nav-item", has_text=section).click()
    page.wait_for_selector(f".set-section-head h2:text-is('{section}')")


def labels(page):
    return page.locator(".set-list .mailbox-name").all_text_contents()


def mailbox(page, label):
    return page.locator(".set-row", has=page.locator(".mailbox-name", has_text=label))


def test_staff_have_no_settings(page):
    sign_in(page, "thabo@mailflow.example")
    page.click("#user-btn")
    assert page.locator("#open-settings").is_hidden()
    assert page.locator("#open-password").is_visible()
    page.goto("/#settings/team")  # the address alone does not open it either
    page.wait_for_selector(".item")
    assert page.locator("#settings").is_hidden()


def test_the_health_line_leads_to_the_fix_and_a_sign_in_change(page):
    sign_in(page)
    open_settings(page)
    page.wait_for_selector(".health:not(.running)")
    assert page.locator(".health-words b").text_content().startswith("1 thing needs a look: Mailbox press@")  # press@ is paused
    page.get_by_role("button", name="Details").click()
    assert page.locator(".check-group[aria-label='n8n'] li.check.ok").count() == 2
    assert "Paused" in page.locator(".check-group[aria-label='Mailbox press@'] li.check.warn").text_content()

    # A new password for hello@: refused first, then tested and swapped in.
    mailbox(page, "hello@").get_by_role("button", name="Sign-in").click()
    form = page.locator(".set-panel form")
    assert page.locator(".set-panel h3").text_content() == "Sign-in for hello@"
    form.locator("input[name=user]").fill("hello@mailflow.example")
    form.locator("input[name=password]").fill("old password")
    form.locator("button[type=submit]").click()
    page.wait_for_selector(".set-panel .error:not([hidden])")
    assert "refused the sign-in" in form.locator(".error").text_content()
    form.locator("input[name=password]").fill(GOOD_PASSWORD)
    form.locator("button[type=submit]").click()
    page.wait_for_function("() => document.querySelector('#toast')?.textContent === 'hello@ signs in with the new settings.'")
    # Reopened, the form shows what was saved (never the password); replies start from that sign-in.
    mailbox(page, "hello@").get_by_role("button", name="Sign-in").click()
    assert form.locator("input[name=host]").input_value() == "imap.gmail.com"
    assert form.locator("input[name=user]").input_value() == "hello@mailflow.example"
    assert form.locator("input[name=password]").input_value() == ""
    mailbox(page, "hello@").get_by_role("button", name="Replies").click()
    assert page.locator(".set-panel h3").text_content() == "Replies from hello@"
    assert form.locator("input[name=host]").input_value() == "smtp.gmail.com"
    assert form.locator("input[name=user]").input_value() == "hello@mailflow.example"


def test_add_a_mailbox_with_replies_in_one_go_then_reply_from_another_over_smtp(page):
    FakeSmtp.sent.clear()
    sign_in(page)
    open_settings(page)
    assert labels(page) == ["hello@", "press@", "sponsors@"]

    page.get_by_role("button", name="Add mailbox").click()
    page.locator(".tile", has_text="Gmail").click()
    form = page.locator(".set-panel form")
    form.locator("input[name=user]").fill("support@mailflow.example")
    assert form.locator("input[name=label]").input_value() == "support@"  # made from the address
    assert form.locator("input[name=replies]").is_checked()
    form.locator("input[name=password]").fill("wrong password")
    form.locator("button[type=submit]").click()
    page.wait_for_selector(".set-panel .error:not([hidden])")
    assert "refused the sign-in" in form.locator(".error").text_content()
    assert labels(page) == ["hello@", "press@", "sponsors@"]

    form.locator("input[name=password]").fill(GOOD_PASSWORD)
    form.locator("button[type=submit]").click()
    page.wait_for_function("() => document.querySelector('#toast')?.textContent.startsWith('support@ is connected')")
    assert labels(page) == ["hello@", "press@", "sponsors@", "support@"]
    assert "Replies from support@mailflow.example" in mailbox(page, "support@").text_content()
    assert page.locator(".set-panel").count() == 0

    # Replies for an existing mailbox: sponsors@, then answer one of its emails from the page.
    mailbox(page, "sponsors@").get_by_role("button", name="Replies").click()
    smtp = page.locator(".set-panel form")
    smtp.locator("input[name=host]").fill("smtp.mailflow.example")
    smtp.locator("input[name=user]").fill("sponsors@mailflow.example")
    smtp.locator("input[name=password]").fill(GOOD_PASSWORD)
    smtp.locator("input[name=from_address]").fill("sponsors@mailflow.example")
    smtp.locator("input[name=from_name]").fill("Hackathon sponsors desk")
    smtp.locator("button[type=submit]").click()
    page.wait_for_function("() => document.querySelector('#toast')?.textContent.includes('now go out over SMTP')")
    assert "Replies from sponsors@mailflow.example" in mailbox(page, "sponsors@").text_content()
    page.keyboard.press("Escape")
    page.wait_for_selector("#settings", state="hidden")

    page.goto("/?view=all&id=3")  # Gold sponsorship: contract and invoice, to sponsors@
    page.wait_for_selector("article[aria-label='The email'] .body:not(.loading)")
    page.keyboard.press("r")  # the reply box opens in place of the comment bar
    page.wait_for_selector("form.reply textarea")
    page.fill("form.reply textarea", "The contract and invoice are attached.")
    page.click("form.reply button[type=submit]")
    page.wait_for_function("() => document.querySelector('#toast')?.textContent.startsWith('Reply sent')")
    sent = FakeSmtp.sent[-1]
    assert sent["From"] == "Hackathon sponsors desk <sponsors@mailflow.example>"
    assert sent["In-Reply-To"] == "<demo-3@mailflow.example>"
    assert sent["Subject"] == "Re: Gold sponsorship: contract and invoice"


def test_pick_a_cloud_model_from_the_list_with_a_checked_key(page):
    sign_in(page)
    open_settings(page, "AI model")
    assert "Mistral on your own server" in page.locator(".set-current").text_content()
    page.locator(".provider").first.click()  # the model on our own server: no model list
    local = page.locator(".set-card form")
    assert "nothing leaves it" in local.locator(".note").text_content()
    assert "null" not in local.text_content()  # the list's empty place, once written as the word
    page.locator(".provider", has_text="OpenAI").click()
    form = page.locator(".set-card form")
    assert "go to OpenAI" in form.locator(".note").text_content()
    page.wait_for_selector(".model")  # the public catalogue, before any key
    form.locator("input[name=api_key]").fill("not-a-key")
    form.get_by_role("button", name="Check key").click()
    page.wait_for_function("() => document.querySelector('.set-card .error:not([hidden])')?.textContent.includes('refused')")
    form.locator("input[name=api_key]").fill(GOOD_KEY)
    form.get_by_role("button", name="Check key").click()
    page.wait_for_function("() => document.querySelector('.set-card .error.ok')?.textContent.startsWith('The key works')")
    assert form.locator("input[name=api_key]").input_value() == GOOD_KEY  # the list arriving left the key alone
    page.locator(".model-browser input").fill("terra")
    assert page.locator(".model").count() == 1
    page.locator(".model").first.click()
    assert form.locator("input[name=model]").input_value() == "gpt-6.1-terra"
    form.get_by_role("button", name="Use gpt-6.1-terra").click()
    page.wait_for_function("() => document.querySelector('.set-current b')?.textContent.startsWith('OpenAI · gpt-6.1-terra')")
    assert GOOD_KEY not in page.content()
    assert demo_n8n.GOOD_KEY not in page.locator(".set-card").inner_html()


def test_add_a_person_and_disable_them(page):
    sign_in(page)
    open_settings(page, "Team")
    form = page.locator("form[aria-label='Add a person']")
    form.locator("input[name=name]").fill("Ayanda Mokoena")
    form.locator("input[name=email]").fill("ayanda@mailflow.example")
    form.locator("input[name=password]").fill("a first password 123")
    form.locator("button[type=submit]").click()
    row = page.locator(".set-row", has_text="ayanda@mailflow.example")
    row.wait_for()
    assert "Staff" in row.text_content()
    row.get_by_role("button", name="Disable").click()
    page.wait_for_function("() => document.querySelector('#toast')?.textContent.includes('can no longer sign in')")
    assert "Disabled" in page.locator(".set-row", has_text="ayanda@mailflow.example").text_content()


def topic_names(page):
    return page.locator('.label-list[aria-label="Topics"] input[name="name"]').evaluate_all("(inputs) => inputs.map((x) => x.value)")


def test_rename_add_and_remove_topics_and_the_email_picker_offers_them(page):
    sign_in(page)
    open_settings(page, "Labels")
    page.wait_for_selector(".label-list")
    names = page.locator('.label-list[aria-label="Topics"] input[name="name"]')
    assert topic_names(page)[0] == "Registration" and topic_names(page)[-1] == "Other"
    names.nth(topic_names(page).index("Sponsorship")).fill("Sponsors & partners")
    page.get_by_role("button", name="Add a topic").click()
    page.keyboard.type("Visa letters")  # the new row has the focus, just before Other
    page.get_by_role("button", name="Remove Withdrawal").click()
    names.nth(topic_names(page).index("Marketing")).fill("Promotions")  # chosen for newsletters: the choice follows
    assert page.locator("select[name=newsletter_topic]").input_value() == "Promotions"
    shown = topic_names(page)  # a redraw keeps what was typed
    assert "Sponsors & partners" in shown and "Withdrawal" not in shown and shown[-2:] == ["Visa letters", "Other"]
    page.get_by_role("button", name="Save labels").click()
    page.wait_for_function("() => document.querySelector('#toast')?.textContent.startsWith('Labels saved')")

    page.reload()  # saved on the server, not just on the page
    page.wait_for_selector(".label-list")
    assert topic_names(page) == shown
    page.keyboard.press("Escape")
    page.locator(".item").first.click()
    page.click(".rail-btn[title=AI]")
    picker = page.locator(".panel-body select[aria-label='Topic']")
    picker.wait_for(state="attached")
    offered = picker.locator("option").all_text_contents()
    assert "Visa letters" in offered and "Sponsors & partners" in offered and "Withdrawal" not in offered


def test_labels_that_cannot_work_are_refused_on_the_page(page):
    sign_in(page)
    open_settings(page, "Labels")
    page.wait_for_selector(".label-list")
    page.get_by_role("button", name="Remove Other").first.click()
    page.get_by_role("button", name="Save labels").click()
    page.wait_for_selector(".labels-form .error:not([hidden])")
    assert "Keep “Other” in the topics" in page.locator(".labels-form .error").text_content()


def test_narrow_a_person_to_one_mailbox_and_they_see_only_its_mail(page):
    sign_in(page)
    open_settings(page, "Team")
    row = page.locator(".set-row", has_text="thabo@mailflow.example")
    row.get_by_role("button", name="All mailboxes").click()
    form = page.locator(".access-panel form")
    hello = form.locator("input[name=mailbox][value='hello@']")
    assert hello.is_disabled()  # All mailboxes is the default: nothing to tick yet
    form.get_by_label("Only these mailboxes:").check()
    hello.check()
    form.get_by_role("button", name="Save").click()
    page.wait_for_function("() => document.querySelector('#toast')?.textContent === 'Thabo Nkosi now sees only hello@.'")
    row.get_by_role("button", name="hello@ only").wait_for()  # the Team list is fetched again after the save

    sign_in(page, "thabo@mailflow.example")
    inbox = page.evaluate("fetch('/api/inbox?view=all').then((r) => r.json())")
    assert inbox["items"] and {item["mailbox"] for item in inbox["items"]} == {"hello@"}
    assert page.locator(".item").count() == len(page.evaluate("fetch('/api/inbox').then((r) => r.json())")["items"])


def test_connect_by_signing_in_is_offered_with_the_redirect_uri_to_register(page):
    sign_in(page)
    open_settings(page)
    page.get_by_role("button", name="Add mailbox").click()
    connect = page.locator(".connect-form")
    # The demo has a Google and a Microsoft client set up, so both are offered next to IMAP.
    assert connect.get_by_role("button", name="Connect Google").is_visible()
    assert connect.get_by_role("button", name="Connect Microsoft 365").is_visible()
    origin = page.evaluate("location.origin")
    assert connect.locator(".redirect-uri code").text_content() == f"{origin}/auth/mailbox/callback"
    # A name first: nothing leaves the page without one.
    connect.get_by_role("button", name="Connect Google").click()
    assert "name in MailFlow first" in connect.locator(".error").text_content()
    assert page.evaluate("location.pathname") == "/"
    # The Gmail password form points to the sign-in instead of an app password.
    page.locator(".tile", has_text="Gmail").click()
    page.locator(".set-panel .note").get_by_role("button", name="Connect Google").click()
    # The name field takes the focus on the next frame, once the form is on the page.
    page.wait_for_function("() => document.activeElement?.name === 'label' && document.activeElement.closest('.connect-form')")
