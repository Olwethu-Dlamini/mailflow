"""The contact form on the welcome page's "Get MailFlow" part (only on a copy that sells hosting), and
Settings → Requests, where admins read what came in and mark it handled.

POST /api/contact is public. Like every change it needs the page's X-MailFlow header from the site's
own origin (web.py's guard), so another site cannot post it from a visitor's browser. A hidden field
people leave empty catches simple bots (before any counting, so they use up nobody's allowance); each
address may send REQUESTS_PER_IP an hour. Past ALL_PER_HOUR from everyone together, requests are still
kept but the Telegram alerts' chat hears of no more of them, so a flood cannot flood the chat too. Requests are kept CONTACT_SECONDS (store.py) and deleted with the other old rows.
"""

import logging
import re
from collections.abc import Callable
from typing import Annotated

from fastapi import BackgroundTasks, Depends, FastAPI, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import auth, mailer
from .notify import Notifier
from .store import Store, User

log = logging.getLogger(__name__)

TEAM_SIZES = ("1–5", "6–20", "21–50", "51+")
MAX_NAME = 100
MAX_EMAIL = 254
MAX_MESSAGE = 4000
REQUESTS_PER_IP = 3  # an hour
ALL_PER_HOUR = 30  # notices an hour, from everyone together: a flood from many addresses stays out of the chat
HOUR = 3600
SHOWN = 500  # Settings → Requests lists at most this many


class ContactRequest(BaseModel):
    name: str
    email: str
    team_size: str
    message: str
    website: str = ""  # the hidden field: people never see it, so never fill it in


def _refused(status: int, text: str) -> JSONResponse:
    return JSONResponse({"error": text}, status)


def _one_line(text: str) -> str:
    """Line breaks, tabs and other control characters as one space: a name cannot add lines to a notice."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+", " ", text).strip()


def _problem(body: ContactRequest) -> str | None:
    """Why the request cannot be taken, or None."""
    if not body.name.strip() or len(body.name.strip()) > MAX_NAME:
        return f"Enter your name (at most {MAX_NAME} characters)."
    if len(body.email.strip()) > MAX_EMAIL or not mailer.ADDRESS.fullmatch(body.email.strip()):
        return "Enter an email address we can answer, like you@example.com."
    if body.team_size not in TEAM_SIZES:
        return "Choose how many people would use MailFlow."
    if not body.message.strip() or len(body.message.strip()) > MAX_MESSAGE:
        return f"Write a message of at most {MAX_MESSAGE} characters."
    return None


def add_routes(
    app: FastAPI, *, store: Store, admin_user: Callable, client_ip: Callable[[Request], str], clock: Callable[[], float], offered: bool,
    notifier: Notifier | None = None,
) -> None:
    """Add /api/contact (public, only while the welcome page `offered` hosting) and the admins' list;
    `notifier` tells the Telegram alerts' chat of each new request (when alerts are set up)."""

    @app.post("/api/contact")
    def contact(body: ContactRequest, request: Request, background: BackgroundTasks):
        if not offered:
            return _refused(404, "This copy of MailFlow takes no requests.")
        problem = _problem(body)
        if problem:
            return _refused(400, problem)
        if body.website:  # a bot: it hears what a person hears, nothing is kept, and nothing counted
            return {"ok": True}
        now = clock()
        if store.try_attempt([(f"contact-{auth._ip_key(client_ip(request))}", REQUESTS_PER_IP)], now - HOUR, now) is None:  # auth's one IP rule
            return _refused(429, "Too many requests from here just now. Try again in an hour, or write to us by email.")
        flood = store.try_attempt([("contact-all", ALL_PER_HOUR)], now - HOUR, now) is None
        store.add_contact_request(body.name.strip(), body.email.strip(), body.team_size, body.message.strip(), now)
        log.info("a contact request came in (%s people)%s", body.team_size, "; too many this hour to tell the chat" if flood else "")
        if notifier and not flood:  # after the answer: the visitor does not wait for n8n and Telegram
            background.add_task(notifier.send, f"MailFlow: a new request from {_one_line(body.name)} <{_one_line(body.email)}>, "
                                f"{body.team_size} people. Read it in Settings → Requests.")
        return {"ok": True}

    @app.get("/api/contact/requests", dependencies=[Depends(admin_user)])
    def requests():
        return {"offered": offered, "requests": store.contact_requests(SHOWN)}

    @app.post("/api/contact/requests/{request_id}/handled")
    def handled(request_id: Annotated[int, PathParam(ge=1, le=2**63 - 1)], admin: Annotated[User, Depends(admin_user)]):
        if not store.handle_contact_request(request_id, clock()):
            return _refused(404, "That request is gone (requests are kept 180 days).")
        log.info("%s marked contact request %d handled", admin.email, request_id)
        return {"ok": True}
