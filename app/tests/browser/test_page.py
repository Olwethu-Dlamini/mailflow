"""The page as a person uses it: signing in, the queue, the keys, triage with Undo, taking an
email, correcting the AI, and email text that must stay text. Made-up emails (deck/demo_server.py):
Needs reply holds 8, High first and oldest first."""

import time

import conftest
import demo_server
import pytest
from conftest import sign_in

REPLY_ORDER = [
    "Gold sponsorship: contract and invoice",
    "Report about a participant",
    "URGENT: Devpost won't accept our video",
    "Interview request",
    "Can I still register?",
    "Visa invitation letter",
    "Looking for a team",
    "Can we use code we wrote before?",
]


def subjects(page):
    return page.locator("#list .item .subject").all_text_contents()


def count(page, view):
    return page.locator(f".nav-item[title^='{view}'] .n").text_content()


def wait_for_subject(page, subject):
    page.wait_for_function("(s) => document.querySelector('.detail-subject')?.textContent === s", arg=subject)


def server_email(page, row_id):
    # A function, not a string: the page's CSP forbids eval, which string predicates need.
    return page.evaluate("async (id) => (await fetch(`/api/emails/${id}`)).json()", row_id)


def wait_for_server(page, row_id, field, value, timeout=5.0):
    deadline = time.monotonic() + timeout
    while (got := server_email(page, row_id)[field]) != value:
        assert time.monotonic() < deadline, f"email {row_id}: {field} stayed {got!r}, expected {value!r}"
        time.sleep(0.05)


def test_sign_in_shows_the_queue_in_order(page):
    sign_in(page)
    assert subjects(page) == REPLY_ORDER
    assert count(page, "Needs reply") == "8"
    assert count(page, "High priority") == "4"
    assert page.locator(".list-title").text_content() == "Needs reply"


def test_a_wrong_password_is_refused_with_a_message(page):
    page.goto("/login")
    page.fill("input[name=email]", "demo@mailflow.example")
    page.fill("input[name=password]", "not the password")
    page.click("button[type=submit]")
    page.wait_for_selector("#login-error:not([hidden])")
    assert "Wrong email or password" in page.locator("#login-error").text_content()
    assert page.url.endswith("/login")


def test_click_opens_an_email_and_j_k_move_through_the_list(page):
    sign_in(page)
    page.locator("#list .item").nth(1).click()
    page.wait_for_selector(".message .body:not(.loading)")
    assert page.locator(".detail-subject").text_content() == REPLY_ORDER[1]
    assert "table 14" in page.locator(".message .body").text_content()
    page.keyboard.press("j")
    wait_for_subject(page, REPLY_ORDER[2])
    page.keyboard.press("k")
    page.keyboard.press("k")
    wait_for_subject(page, REPLY_ORDER[0])
    assert page.locator("#list .item.selected .subject").text_content() == REPLY_ORDER[0]


def test_done_moves_on_and_undo_brings_the_email_back_on_the_server_too(page):
    sign_in(page)
    page.locator("#list .item").first.click()
    page.wait_for_selector(".detail-subject")
    page.keyboard.press("e")
    wait_for_subject(page, REPLY_ORDER[1])
    assert REPLY_ORDER[0] not in subjects(page)
    assert count(page, "Needs reply") == "7"
    assert count(page, "Done") == "2"
    wait_for_server(page, 3, "status", "done")
    page.wait_for_selector("#toast .toast-action")
    page.keyboard.press("z")
    wait_for_subject(page, REPLY_ORDER[0])
    wait_for_server(page, 3, "status", "open")
    # The list redraws inside a view transition, a frame or so after the email opens.
    page.wait_for_function("(n) => document.querySelectorAll('#list .item').length === n", arg=len(REPLY_ORDER))
    assert subjects(page) == REPLY_ORDER
    assert count(page, "Needs reply") == "8"


def test_undo_on_an_email_not_in_the_list_adds_no_row(page):
    sign_in(page)
    page.keyboard.press("6")  # Everything: loaded, and kept for later
    page.wait_for_function("() => document.querySelector('.list-title')?.textContent === 'Everything'")
    everything = subjects(page)
    page.locator("#list .item", has_text=REPLY_ORDER[0]).click()
    page.wait_for_selector(".message .body:not(.loading)")
    # Switch to Waiting with the email still open (as Back/Forward can): it is not in that list.
    page.evaluate("() => go({ view: 'waiting' })")
    page.wait_for_function("() => document.querySelector('.list-title')?.textContent.startsWith('Waiting')")
    page.keyboard.press("e")
    wait_for_server(page, 3, "status", "done")
    page.wait_for_selector("#toast .toast-action")
    page.keyboard.press("z")
    wait_for_server(page, 3, "status", "open")
    # Show the kept Everything list as the page has it: no fresh copy from the server may replace it.
    page.route("**/api/inbox**", lambda route: route.abort())
    page.keyboard.press("6")
    page.wait_for_function("() => document.querySelector('.list-title')?.textContent === 'Everything'")
    assert page.locator("#list .item[data-id='undefined']").count() == 0
    assert subjects(page) == everything


def test_switching_views_with_the_number_keys(page):
    sign_in(page)
    page.keyboard.press("3")
    page.wait_for_function("() => document.querySelector('.list-title')?.textContent.startsWith('High')")
    assert len(subjects(page)) == 4
    page.keyboard.press("1")
    page.wait_for_function("() => document.querySelector('.list-title')?.textContent === 'Needs reply'")
    assert subjects(page) == REPLY_ORDER


def test_taking_an_email_puts_it_under_mine_and_in_its_activity(page):
    sign_in(page, "thabo@mailflow.example")
    page.locator("#list .item").first.click()
    page.wait_for_selector(".detail-bar button:has-text('Take')")
    page.keyboard.press("a")
    page.wait_for_selector("#activity li")
    assert "Thabo Nkosi took it" in page.locator("#activity li").first.text_content()
    assert count(page, "Mine") == "1"
    assert page.locator("#list .item").first.locator(".holder.mine").text_content() == "TNYou"
    page.keyboard.press("2")
    page.wait_for_function("() => document.querySelector('.list-title')?.textContent === 'Mine'")
    assert subjects(page) == [REPLY_ORDER[0]]


def test_correcting_the_priority_reorders_the_list_and_reaches_n8n(page):
    sign_in(page)
    page.locator("#list .item").first.click()
    page.wait_for_selector(".detail-tags select[aria-label=Priority]")
    page.select_option(".detail-tags select[aria-label=Priority]", "Low")
    page.wait_for_function("() => document.querySelector('.ai-label')?.textContent.includes('corrected by a person')")
    assert subjects(page)[-1] == REPLY_ORDER[0]  # Low now: last in Needs reply
    wait_for_server(page, 3, "priority", "Low")
    row = next(r for r in demo_server.ROWS if r["id"] == 3)  # what the stand-in n8n now holds
    assert (row["priority"], row["sorted_by"]) == ("Low", "person")


@pytest.fixture
def html_email(monkeypatch):
    """Email 3 with markup in its subject, text and attachment names, in place before the app starts."""
    row = next(r for r in conftest.ORIGINAL_ROWS if r["id"] == 3)
    monkeypatch.setitem(row, "body", '<img src=x onerror="window.pwned=1"><b>bold?</b><script>window.pwned=2</script>')
    monkeypatch.setitem(row, "subject", "<i>tags in the subject</i>")
    monkeypatch.setitem(row, "attachments", '<img src=x onerror="window.pwned=3">.pdf\n<b>plan</b>.docx')
    return row


def test_email_text_with_html_is_shown_as_text(html_email, page):
    sign_in(page)
    assert page.locator("#list .item .subject").first.text_content() == "<i>tags in the subject</i>"
    assert page.locator("#list .item .subject i").count() == 0
    page.locator("#list .item").first.click()
    page.wait_for_selector(".message .body:not(.loading)")
    body = page.locator(".message .body")
    assert body.text_content() == html_email["body"]
    assert body.locator("img, b, script").count() == 0
    names = page.locator(".detail-body .attachments li")
    assert names.all_text_contents() == ['<img src=x onerror="window.pwned=3">.pdf', "<b>plan</b>.docx"]
    assert names.locator("img, b").count() == 0
    assert page.evaluate("() => window.pwned") is None


def test_an_open_email_lists_its_attachments_names_under_the_subject_and_one_without_lists_none(page):
    sign_in(page)
    page.locator("#list .item", has_text="Visa invitation letter").click()
    page.wait_for_selector(".message .body:not(.loading)")
    names = page.locator(".detail-subject + .attachments li")
    assert names.all_text_contents() == ["passport-ahmed-hassan.pdf", "flight-booking-HD2026.pdf"]
    assert names.locator("svg.icon").count() == 2  # a paperclip each
    page.locator("#list .item", has_text="Looking for a team").click()
    wait_for_subject(page, "Looking for a team")
    page.wait_for_selector(".message .body:not(.loading)")
    assert page.locator(".detail-body .attachments").count() == 0


@pytest.fixture
def long_list(monkeypatch):
    """150 more emails, done and older than the made-up ones, in place before the app starts: Everything
    then holds more than one page (the server sends 100 at a time)."""
    base = conftest.ORIGINAL_ROWS[0]
    extra = [
        {**base, "id": 1000 + i, "message_id": f"<old-{i}@mailflow.example>", "subject": f"Old email {i}",
         "body": f"The whole text of old email {i}. " * 40, "received_at": demo_server.ago(400 + i), "status": "done", "needs_reply": False}
        for i in range(150)
    ]
    monkeypatch.setattr(conftest, "ORIGINAL_ROWS", conftest.ORIGINAL_ROWS + extra)
    return extra


def test_a_long_list_loads_page_by_page_searches_all_of_it_and_opens_with_the_full_text(long_list, page):
    sign_in(page)
    page.goto("/?view=all")
    page.wait_for_selector("#list .item")
    total = len(conftest.ORIGINAL_ROWS)
    assert page.locator(".list-title-row .count").text_content() == str(total)
    assert page.locator("#list .item").count() < total

    # A search finds an email the page has not loaded yet: the server searches the whole view.
    page.fill("#search", "old email 149")
    page.wait_for_function("() => [...document.querySelectorAll('#list .item .subject')].map((s) => s.textContent).join() === 'Old email 149'")
    page.fill("#search", "")

    while (shown := page.locator("#list .item").count()) < total:
        page.locator("#list .more-btn").click()
        page.wait_for_function("(n) => document.querySelectorAll('#list .item').length > n", arg=shown)
    assert page.locator("#list .more").is_hidden()
    assert subjects(page)[-1] == "Old email 149"  # Everything: newest first

    page.locator("#list .item").last.click()
    page.wait_for_selector(".message .body:not(.loading)")
    assert page.locator(".message .body").text_content() == long_list[-1]["body"]


def test_signed_out_visitors_see_how_it_works_and_can_sign_in(page):
    page.goto("/")
    assert page.locator("h1").text_content() == "Every mailbox.One calm queue."
    steps = page.locator(".wl-steps h3").all_text_contents()
    assert steps == ["Collect", "Sort", "Work the queue", "Reply and close"]
    page.locator(".wl-hero a.btn.primary").click()
    page.wait_for_url("**/login")
    assert page.locator("h1").text_content() == "Sign in"


def test_the_guide_opens_from_the_sidebar_tip_and_the_tip_stays_dismissed(page):
    sign_in(page)
    tip = page.locator("#guide-tip")
    assert tip.is_visible()
    page.click("#guide-tip-open")
    dialog = page.locator("#guide-dialog")
    assert dialog.is_visible()
    assert "Work the queue" in dialog.text_content()
    dialog.locator("[data-close]").click()
    assert not dialog.is_visible()
    page.click("#guide-tip-close")
    assert not tip.is_visible()
    page.reload()
    page.wait_for_selector(".item")
    assert page.locator("#user-btn").is_visible()  # the sidebar is there; only the tip is gone
    assert not tip.is_visible()


def test_the_theme_switch_steps_system_light_dark_and_is_remembered(page):
    page.emulate_media(color_scheme="dark")
    page.goto("/")
    theme = "() => document.documentElement.dataset.theme"
    assert page.evaluate(theme) == "dark"  # follows the system first
    page.click("[data-theme-toggle]")
    assert page.evaluate(theme) == "light"
    background = "() => getComputedStyle(document.body).backgroundColor"
    assert page.evaluate(background) == "rgb(255, 255, 255)"
    sign_in(page)  # another page: the choice carries over, and the app has the switch too
    assert page.evaluate(theme) == "light"
    page.click("#sidebar [data-theme-toggle]")
    assert page.evaluate(theme) == "dark"
    assert page.evaluate(background) != "rgb(255, 255, 255)"
    page.reload()
    page.wait_for_selector(".item")
    assert page.evaluate(theme) == "dark"
    page.emulate_media(color_scheme="light")
    page.click("#sidebar [data-theme-toggle]")  # back to the system's choice, which is now light
    assert page.evaluate(theme) == "light"
