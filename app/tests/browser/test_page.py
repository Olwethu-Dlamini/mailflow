"""The page as a person uses it: signing in, the queue (Open, Later, Done, the pills), the keys,
triage with Undo, taking an email, correcting the AI, snoozing, comments with a mention, the
thread and the contact panel, a new message, drafts, and email text that must stay text.
Made-up emails and what the team did with them (deck/demo_server.py): Open holds 9, High first and
oldest first; Karen Smith's interview request is snoozed until tomorrow."""

import time

import conftest
import demo_server
import pytest
from conftest import sign_in

OPEN_ORDER = [
    "Gold sponsorship: contract and invoice",
    "Report about a participant",
    "URGENT: Devpost won't accept our video",
    "Can I still register?",
    "Visa invitation letter",
    "Looking for a team",
    "Can we use code we wrote before?",
    "20% off custom hoodies for your event",
    "New submission: Smart Water Meter",
]
THE_EMAIL = "article[aria-label='The email']"


def subjects(page):
    return page.locator("#list .item .subject").all_text_contents()


def count(page, view):
    return page.locator(f".nav-item[title^='{view}'] .n").text_content()


def title(page):
    return page.locator(".list-title").text_content()


def wait_for_title(page, text):
    page.wait_for_function("(t) => document.querySelector('.list-title')?.textContent === t", arg=text)


def wait_for_subject(page, subject):
    page.wait_for_function("(s) => document.querySelector('.detail-head h1')?.textContent === s", arg=subject)


def open_email(page, subject):
    page.locator("#list .item", has_text=subject).click()
    wait_for_subject(page, subject)
    page.wait_for_selector(f"{THE_EMAIL} .body:not(.loading)")


def server_email(page, row_id):
    # A function, not a string: the page's CSP forbids eval, which string predicates need.
    return page.evaluate("async (id) => (await fetch(`/api/emails/${id}`)).json()", row_id)


def server_inbox(page, query):
    return page.evaluate("async (q) => (await fetch(`/api/inbox?${q}`)).json()", query)


def wait_for_server(page, row_id, field, value, timeout=5.0):
    deadline = time.monotonic() + timeout
    while (got := server_email(page, row_id)[field]) != value:
        assert time.monotonic() < deadline, f"email {row_id}: {field} stayed {got!r}, expected {value!r}"
        time.sleep(0.05)


def test_sign_in_shows_open_in_order_with_the_sidebar_counts(page):
    sign_in(page)
    assert subjects(page) == OPEN_ORDER
    assert title(page) == "Open"
    assert count(page, "Open") == "9"
    assert count(page, "Later") == "4"  # two waiting on the customer, the snoozed one, and Byte Me's earlier email
    assert count(page, "High priority") == "4"
    assert count(page, "Needs reply") == "7"
    assert count(page, "Mentioned") == "1"  # Thabo mentioned Olwethu on Team Byte Me's email
    held = page.locator(".nav-title:has-text('Assigned conversations') + .nav-group .nav-item")
    assert held.all_text_contents() == ["ODOlwethu Dlamini (you)1", "TNThabo Nkosi1"]


def test_a_wrong_password_is_refused_with_a_message(page):
    page.goto("/login")
    page.fill("input[name=email]", "demo@mailflow.example")
    page.fill("input[name=password]", "not the password")
    page.click("button[type=submit]")
    page.wait_for_selector("#login-error:not([hidden])")
    assert "Wrong email or password" in page.locator("#login-error").text_content()
    assert page.url.endswith("/login")


def test_the_pills_show_mine_and_unassigned(page):
    sign_in(page)
    page.click(".pill-btn:has-text('Mine')")
    page.wait_for_function("() => document.querySelectorAll('#list .item').length === 1")
    assert subjects(page) == [OPEN_ORDER[0]]  # Olwethu holds Lindiwe's sponsorship email
    page.click(".pill-btn:has-text('Unassigned')")
    page.wait_for_function("(n) => document.querySelectorAll('#list .item').length === n", arg=len(OPEN_ORDER) - 2)
    assert OPEN_ORDER[0] not in subjects(page) and OPEN_ORDER[2] not in subjects(page)
    assert "pill=unassigned" in page.url


def test_click_opens_an_email_and_j_k_move_through_the_list(page):
    sign_in(page)
    page.locator("#list .item").nth(1).click()
    page.wait_for_selector(f"{THE_EMAIL} .body:not(.loading)")
    assert page.locator(".detail-head h1").text_content() == OPEN_ORDER[1]
    assert "table 14" in page.locator(f"{THE_EMAIL} .body").text_content()
    assert page.locator("#list .item.selected").count() == 1
    assert "unread" not in page.locator("#list .item.selected").get_attribute("class")
    page.keyboard.press("j")
    wait_for_subject(page, OPEN_ORDER[2])
    page.keyboard.press("k")
    page.keyboard.press("k")
    wait_for_subject(page, OPEN_ORDER[0])
    assert page.locator("#list .item.selected .subject").text_content() == OPEN_ORDER[0]


def test_done_moves_on_and_undo_brings_the_email_back_on_the_server_too(page):
    sign_in(page)
    page.locator("#list .item").first.click()
    page.wait_for_selector(".detail-head h1")
    page.keyboard.press("e")
    wait_for_subject(page, OPEN_ORDER[1])
    assert OPEN_ORDER[0] not in subjects(page)
    assert count(page, "Open") == "8"
    assert count(page, "Needs reply") == "6"
    wait_for_server(page, 3, "status", "done")
    page.wait_for_selector("#toast .toast-action")
    page.keyboard.press("z")
    wait_for_subject(page, OPEN_ORDER[0])
    wait_for_server(page, 3, "status", "open")
    # The list redraws inside a view transition, a frame or so after the email opens.
    page.wait_for_function("(n) => document.querySelectorAll('#list .item').length === n", arg=len(OPEN_ORDER))
    assert subjects(page) == OPEN_ORDER
    assert count(page, "Open") == "9"


def test_undo_on_an_email_not_in_the_list_adds_no_row(page):
    sign_in(page)
    page.evaluate("() => go({ view: 'all' })")  # Everything: loaded, and kept for later
    wait_for_title(page, "Everything")
    everything = subjects(page)
    open_email(page, OPEN_ORDER[0])
    # Switch to Later with the email still open (as Back/Forward can): it is not in that list.
    page.evaluate("() => go({ view: 'later' })")
    wait_for_title(page, "Later")
    page.keyboard.press("e")
    wait_for_server(page, 3, "status", "done")
    page.wait_for_selector("#toast .toast-action")
    page.keyboard.press("z")
    wait_for_server(page, 3, "status", "open")
    # Show the kept Everything list as the page has it: no fresh copy from the server may replace it.
    page.route("**/api/inbox**", lambda route: route.abort())
    page.evaluate("() => go({ view: 'all' })")
    wait_for_title(page, "Everything")
    assert page.locator("#list .item[data-id='undefined']").count() == 0
    assert subjects(page) == everything


def test_switching_views_with_the_number_keys(page):
    sign_in(page)
    page.keyboard.press("4")
    wait_for_title(page, "High priority")
    assert len(subjects(page)) == 4
    page.keyboard.press("2")
    wait_for_title(page, "Later")
    assert "Interview request" in subjects(page)
    page.keyboard.press("1")
    wait_for_title(page, "Open")
    assert subjects(page) == OPEN_ORDER


def test_taking_an_email_puts_it_under_mine_and_in_its_activity(page):
    sign_in(page, "thabo@mailflow.example")
    open_email(page, "Report about a participant")
    page.wait_for_selector(".detail-head button:has-text('Take')")
    page.keyboard.press("a")
    page.click(".rail-btn[title=Activity]")
    page.wait_for_selector("#activity li")
    assert "Thabo Nkosi took it" in page.locator("#activity li").first.text_content()
    page.wait_for_function("() => document.querySelector(\".item[data-id='1'] .holder\")?.textContent === 'TN'")
    page.click(".pill-btn:has-text('Mine')")
    page.wait_for_function("() => document.querySelectorAll('#list .item').length === 2")
    assert subjects(page) == ["Report about a participant", "URGENT: Devpost won't accept our video"]


def test_correcting_the_priority_reorders_the_list_and_reaches_n8n(page):
    sign_in(page)
    page.locator("#list .item").first.click()
    page.click(".rail-btn[title=AI]")
    page.wait_for_selector(".panel-body select[aria-label=Priority]")
    page.select_option(".panel-body select[aria-label=Priority]", "Low")
    page.wait_for_function("() => document.querySelector('.head-ai')?.title.includes('corrected by a person')")
    # Low now: among the Low ones, oldest first (the hoodie offer is older, the Devpost notice newer).
    # The row moves after the header changes (a short animation): wait for it, then check.
    expected = [OPEN_ORDER[7], OPEN_ORDER[0], OPEN_ORDER[8]]
    page.wait_for_function("(want) => JSON.stringify([...document.querySelectorAll('#list .item .subject')]"
                           ".map((s) => s.textContent).slice(-3)) === JSON.stringify(want)", arg=expected)
    assert subjects(page)[-3:] == expected
    wait_for_server(page, 3, "priority", "Low")
    row = next(r for r in demo_server.ROWS if r["id"] == 3)  # what the stand-in n8n now holds
    assert (row["priority"], row["sorted_by"]) == ("Low", "person")


def test_snoozing_moves_the_email_to_later_until_its_time(page):
    sign_in(page)
    open_email(page, "Can I still register?")
    page.keyboard.press("h")
    page.click(".pop-item:has-text('Next week')")
    wait_for_subject(page, "Visa invitation letter")  # it left Open: the next one opened
    assert "Can I still register?" not in subjects(page)
    assert count(page, "Later") == "5"
    deadline = time.monotonic() + 5
    while (later := server_inbox(page, "view=later&pill=snoozed"))["matched"] != 2:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    snoozed = next(item for item in later["items"] if item["id"] == 5)
    assert snoozed["snoozed_until"] > time.time()
    page.keyboard.press("2")
    wait_for_title(page, "Later")
    row = page.locator("#list .item", has_text="Can I still register?")
    assert row.locator(".tag.later").text_content().startswith("Until Mon")


def test_a_comment_with_a_mention_shows_in_the_thread_and_under_mentioned(page):
    sign_in(page)
    open_email(page, "Visa invitation letter")
    bar = page.locator(".comment-bar textarea")
    bar.click()
    bar.type("Can you send it today @Tha")
    page.wait_for_selector(".mentions-list:not([hidden]) button:has-text('Thabo Nkosi')")
    page.keyboard.press("Enter")  # picks Thabo from the list
    bar.type("please")
    page.keyboard.press("Enter")  # sends
    comment = page.locator(".comment").last
    comment.wait_for()
    assert comment.locator(".bubble").text_content() == "Can you send it today @Thabo Nkosi please"
    assert comment.locator(".at").text_content() == "@Thabo Nkosi"
    page.wait_for_function("() => document.querySelector(\".item[data-id='8'] .comment-count\")?.textContent === '1'")
    # Thabo sees it under Mentioned; it is not sent anywhere else.
    page.context.clear_cookies()
    sign_in(page, "thabo@mailflow.example")
    assert count(page, "Mentioned") == "1"
    page.click(".nav-item[title=Mentioned]")
    wait_for_title(page, "Mentioned")
    assert subjects(page) == ["Visa invitation letter"]


def test_the_thread_shows_the_earlier_email_our_reply_and_the_teams_comments(page):
    sign_in(page)
    open_email(page, "URGENT: Devpost won't accept our video")
    page.wait_for_selector(".comment")
    cards = page.locator("#thread .msg")
    assert cards.count() == 3  # the earlier email, our reply to it, this email
    assert "Asks which video formats Devpost accepts" in cards.nth(0).text_content()
    assert "Olwethu Dlamini" in cards.nth(1).text_content() and "via hello@" in cards.nth(1).text_content()
    assert page.locator("#thread .event", has_text="sent a reply").count() == 0  # the reply's card says it
    cards.nth(0).locator(".msg-head").click()
    page.wait_for_function("() => document.querySelector('#thread .msg .folded-body .body')?.textContent.includes('600 MB')")
    bubbles = page.locator(".comment .bubble").all_text_contents()
    assert bubbles[0].startswith("@Olwethu Dlamini can we accept links")


def test_the_sidebar_and_the_ai_panel_leave_out_the_parts_they_do_not_show(page):
    """Seen live: with nobody holding an email the sidebar said "nullnull", and the AI panel wrote its
    optional parts (Next step, Sender) as "[object HTMLHeadingElement]"."""
    sign_in(page)
    for row_id in (2, 3):  # the demo's two held emails let go: no Assigned conversations
        page.evaluate("""async (id) => {
            const answer = await fetch(`/api/emails/${id}/assign`, {method: "POST", body: JSON.stringify({user_id: null}),
                headers: {"Content-Type": "application/json", "X-MailFlow": "1"}});
            if (!answer.ok) throw new Error(await answer.text());
        }""", row_id)
    page.reload()
    page.wait_for_selector("#list .item")
    nav = page.locator("#nav").text_content()
    assert "All mailboxes" in nav and "Assigned conversations" not in nav and "null" not in nav
    open_email(page, "Report about a participant")
    if page.get_attribute(".rail-btn[title=AI]", "aria-pressed") != "true":
        page.click(".rail-btn[title=AI]")
    panel = page.locator("#app-panel .panel-body")
    panel.locator("h4", has_text="Next step").wait_for()
    assert "Sender" in panel.text_content() and "[object" not in panel.text_content()


def test_the_contact_panel_lists_the_senders_conversations(page):
    sign_in(page)
    open_email(page, "URGENT: Devpost won't accept our video")
    page.click(".rail-btn[title=Contact]")
    page.wait_for_selector(".panel-body .links li")
    panel = page.locator("#app-panel")
    assert "bytemeteam@example.com" in panel.locator(".panel-who").text_content()
    assert panel.locator(".facts dd").nth(3).text_content() == "4"  # emails from them
    assert panel.locator(".links b").all_text_contents() == ["URGENT: Devpost won't accept our video", "Team name change", "Can we have 5 members?"]
    panel.locator(".links button", has_text="Team name change").click()
    wait_for_subject(page, "Team name change")


def test_a_new_message_goes_out_with_copies_and_its_draft_is_kept_until_then(page):
    sign_in(page)
    page.keyboard.press("c")
    form = page.locator("#compose")
    assert form.locator("input[name=cc]").is_hidden()  # Cc and Bcc open from their links, as in Gmail
    form.locator("input[name=to]").fill("judges@example.com, Thandi <thandi@example.com>")
    form.locator(".cc-links").get_by_role("button", name="Cc", exact=True).click()  # "Bcc" holds "Cc" too
    form.locator("input[name=cc]").fill("mentors@example.com")
    form.locator("input[name=subject]").fill("Late video links")
    form.locator("textarea").fill("Team Byte Me will send a link by 18:30.")
    form.locator("#compose-close").click()
    page.wait_for_function("() => document.querySelector(\".nav-item[title=Drafts] .n\")?.textContent === '1'")
    page.click(".nav-item[title=Drafts]")
    wait_for_title(page, "Drafts")
    page.locator("#list .item", has_text="Late video links").click()
    assert form.locator("textarea").input_value() == "Team Byte Me will send a link by 18:30."
    assert form.locator("input[name=cc]").input_value() == "mentors@example.com"  # its line open again, with the draft
    assert form.locator("input[name=bcc]").is_hidden()
    with page.expect_request("**/api/messages") as sent:
        page.keyboard.press("Control+Enter")
    assert sent.value.post_data_json == {"mailbox": "hello@", "to": "judges@example.com, Thandi <thandi@example.com>",
                                         "cc": "mentors@example.com", "bcc": "", "subject": "Late video links",
                                         "text": "Team Byte Me will send a link by 18:30."}
    page.wait_for_selector("#toast:has-text('Sent from hello@ to judges@example.com')")
    assert form.is_hidden()
    assert page.locator(".nav-item[title=Drafts] .n").count() == 0


def test_a_reply_draft_with_a_copy_survives_a_reload_and_is_listed_under_drafts(page):
    sign_in(page)
    open_email(page, "Looking for a team")
    page.keyboard.press("r")
    page.locator(".reply .cc-links button", has_text="Bcc").click()
    page.locator(".reply input[name=bcc]").fill("mentors@example.com")
    page.locator(".reply textarea").fill("Hi Kabelo, try the #team-matching channel.")
    page.wait_for_function("() => document.querySelector(\".nav-item[title=Drafts] .n\")?.textContent === '1'")
    page.reload()
    page.wait_for_selector(".reply textarea")
    assert page.locator(".reply textarea").input_value() == "Hi Kabelo, try the #team-matching channel."
    assert page.locator(".reply input[name=bcc]").input_value() == "mentors@example.com"
    assert page.locator(".reply input[name=cc]").is_hidden()
    page.locator(".reply textarea").click()  # Ctrl+Enter sends from inside the reply
    with page.expect_request("**/api/emails/*/reply") as sent:
        page.keyboard.press("Control+Enter")
    assert sent.value.post_data_json == {"text": "Hi Kabelo, try the #team-matching channel.", "cc": "", "bcc": "mentors@example.com"}
    page.wait_for_selector("#toast:has-text('Reply sent')")
    assert page.locator(".nav-item[title=Drafts] .n").count() == 0


def test_the_reply_box_and_the_new_message_window_can_be_made_bigger_and_stay_so(page):
    sign_in(page)
    open_email(page, "Looking for a team")
    page.keyboard.press("r")
    small = page.locator(".reply textarea").bounding_box()["height"]
    page.click(".reply .size-btn")
    assert page.locator(".reply textarea").bounding_box()["height"] > 2 * small
    assert page.get_attribute(".reply .size-btn", "aria-pressed") == "true"
    page.keyboard.press("Escape")  # the size button has the focus: Esc leaves the email
    page.keyboard.press("c")
    page.click("#compose .size-btn")
    window = page.locator("#compose").bounding_box()
    assert window["width"] > 0.6 * page.viewport_size["width"]
    page.reload()  # both stay as they were left
    page.wait_for_selector("#list .item")
    page.keyboard.press("c")
    assert "big" in page.get_attribute("#compose", "class")
    page.keyboard.press("Escape")  # closes the window (the big one covers the list)
    open_email(page, "Looking for a team")
    page.keyboard.press("r")
    assert "big" in page.get_attribute(".reply", "class")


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
    page.wait_for_selector(f"{THE_EMAIL} .body:not(.loading)")
    body = page.locator(f"{THE_EMAIL} .body")
    assert body.text_content() == html_email["body"]
    assert body.locator("img, b, script").count() == 0
    names = page.locator(f"{THE_EMAIL} .attachments li")
    assert names.all_text_contents() == ['<img src=x onerror="window.pwned=3">.pdf', "<b>plan</b>.docx"]
    assert names.locator("img, b").count() == 0
    assert page.evaluate("() => window.pwned") is None


def test_an_open_email_lists_its_attachments_names_and_one_without_lists_none(page):
    sign_in(page)
    open_email(page, "Visa invitation letter")
    names = page.locator(f"{THE_EMAIL} .attachments li")
    assert names.all_text_contents() == ["passport-ahmed-hassan.pdf", "flight-booking-HD2026.pdf"]
    assert names.locator("svg.icon").count() == 2  # a paperclip each
    open_email(page, "Looking for a team")
    assert page.locator(f"{THE_EMAIL} .attachments").count() == 0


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
    page.keyboard.press("/")
    page.fill("#search", "old email 149")
    page.wait_for_function("() => [...document.querySelectorAll('#list .item .subject')].map((s) => s.textContent).join() === 'Old email 149'")
    page.fill("#search", "")

    while (shown := page.locator("#list .item").count()) < total:
        page.locator("#list .more-btn").click()
        page.wait_for_function("(n) => document.querySelectorAll('#list .item').length > n", arg=shown)
    assert page.locator("#list .more").is_hidden()
    assert subjects(page)[-1] == "Old email 149"  # Everything: newest first

    page.locator("#list .item").last.click()
    page.wait_for_selector(f"{THE_EMAIL} .body:not(.loading)")
    assert page.locator(f"{THE_EMAIL} .body").text_content() == long_list[-1]["body"]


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
    assert page.evaluate(background) != "rgb(243, 243, 245)"  # the grey frame of the light theme
    page.reload()
    page.wait_for_selector(".item")
    assert page.evaluate(theme) == "dark"
    page.emulate_media(color_scheme="light")
    page.click("#sidebar [data-theme-toggle]")  # back to the system's choice, which is now light
    assert page.evaluate(theme) == "light"
