"""The contact form on the welcome page of a copy that sells hosting, and the request it sends in
Settings → Requests, where an admin marks it handled."""

import functools

import demo_server
import pytest
from conftest import sign_in

from mailflow.config import Settings


@pytest.fixture(autouse=True)
def offer(monkeypatch):
    """The demo app with the hosting offer on its welcome page (autouse: before `site` builds it)."""
    monkeypatch.setattr(demo_server, "Settings", functools.partial(Settings, hosted_price="$15", contact_email="sales@mailflow.example"))


def test_a_request_sent_from_the_welcome_page_shows_in_settings_requests(page):
    page.goto("/")
    form = page.locator("#wl-contact")
    form.locator("input[name=name]").fill("Ann <b>Buyer</b>")
    form.locator("input[name=email]").fill("ann@buyer.example")
    form.locator("select[name=team_size]").select_option("6–20")
    form.locator("textarea[name=message]").fill("Two mailboxes on Microsoft 365.\n<script>alert(1)</script>")
    form.get_by_role("button", name="Send").click()
    said = form.locator(".wl-contact-said")
    said.wait_for()
    assert "your request is in" in said.text_content()
    assert form.locator("input[name=name]").input_value() == ""  # the form is cleared for the next one

    sign_in(page)
    page.goto("/#settings/requests")
    request = page.locator(".request", has_text="ann@buyer.example")
    request.wait_for()
    assert request.locator("b").first.text_content() == "Ann <b>Buyer</b>"  # shown as typed, not as markup
    assert "<script>alert(1)</script>" in request.locator(".request-message").text_content()
    assert "6–20 people" in request.text_content()
    assert page.locator(".set-nav-item.active").text_content() == "Requests"
    request.get_by_role("button", name="Mark handled").click()
    page.locator(".request.handled", has_text="ann@buyer.example").wait_for()
    assert page.locator(".request.handled .chip").text_content() == "Handled"
