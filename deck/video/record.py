"""Record a MailFlow video (the tour, the teaser or the board's how-it-works) against
deck/demo_server.py: made-up emails, stand-in n8n, so no real mail is ever on screen.

Run through make.sh, or from the app folder so Playwright and the app are importable:
  cd app && uv run --group dev python ../deck/video/record.py tour|teaser|board [--dry]

--dry drives every scene against the page without recording or waiting for the narration (a check
that every selector still finds its element).

Writes frames-<video>/ (CDP screencast JPEGs, 1920x1080) and timeline-<video>.json (frame times and
when each scene's narration starts), which build.py turns into the MP4.
"""

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from base64 import b64decode
from pathlib import Path

import uvicorn
from playwright.async_api import async_playwright

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "deck"))
sys.path.insert(0, str(HERE))
import demo_n8n
import demo_server
import explainers
from narration import VIDEOS

CHROME = os.environ.get("MAILFLOW_CHROME") or None  # None: Playwright's own Chromium
VIEW = {"width": 1440, "height": 810}  # x 4/3 = 1920x1080 frames
PAD = 1.0  # silence after each scene's narration
ADMIN, PASSWORD = "demo@mailflow.example", "demo-password-123"


def duration(name: str) -> float:
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", HERE / "audio" / f"{name}.mp3"],
        capture_output=True, text=True, check=True)
    return float(probe.stdout)


def serve() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(demo_server.build_app(port), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    return f"http://127.0.0.1:{port}"


# A visible pointer: headless Chrome draws none. CSSOM only (the app's CSP forbids style attributes).
CURSOR = """
(() => {
  const make = () => {
    if (document.getElementById('__cursor')) return;
    const c = document.createElement('div');
    c.id = '__cursor';
    Object.assign(c.style, {position: 'fixed', left: '0px', top: '0px', width: '22px', height: '22px',
      marginLeft: '-4px', marginTop: '-3px', zIndex: 2147483647, pointerEvents: 'none', transition: 'transform 120ms ease'});
    c.innerHTML = '<svg width="22" height="22" viewBox="0 0 22 22"><path d="M4 3 L4 18 L8.2 14.2 L11 20 L13.6 18.8 L10.9 13.2 L16.5 13.2 Z" fill="#111" stroke="#fff" stroke-width="1.4" stroke-linejoin="round"/></svg>';
    document.documentElement.appendChild(c);
    const ring = document.createElement('div');
    ring.id = '__ring';
    Object.assign(ring.style, {position: 'fixed', width: '34px', height: '34px', marginLeft: '-17px', marginTop: '-17px',
      borderRadius: '50%', border: '3px solid rgba(120,120,130,.85)', zIndex: 2147483646, pointerEvents: 'none',
      opacity: '0', transform: 'scale(.4)'});
    document.documentElement.appendChild(ring);
    const pos = window.__cursorPos || {x: -50, y: -50};
    c.style.left = pos.x + 'px'; c.style.top = pos.y + 'px';
  };
  addEventListener('mousemove', (e) => {
    make();
    window.__cursorPos = {x: e.clientX, y: e.clientY};
    const c = document.getElementById('__cursor');
    c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px';
  }, true);
  addEventListener('mousedown', (e) => {
    make();
    const ring = document.getElementById('__ring');
    ring.style.transition = 'none'; ring.style.left = e.clientX + 'px'; ring.style.top = e.clientY + 'px';
    ring.style.opacity = '1'; ring.style.transform = 'scale(.4)';
    requestAnimationFrame(() => { ring.style.transition = 'opacity 420ms ease, transform 420ms ease';
      ring.style.opacity = '0'; ring.style.transform = 'scale(1.4)'; });
    document.getElementById('__cursor').style.transform = 'scale(.85)';
  }, true);
  addEventListener('mouseup', () => { const c = document.getElementById('__cursor'); if (c) c.style.transform = ''; }, true);
  document.addEventListener('DOMContentLoaded', make);
})();
"""
# The video shows the product, not the first-visit tip in the sidebar.
NO_TIP = "try { localStorage.setItem('mf-guide-dismissed', '1'); } catch {}"


class Recorder:
    def __init__(self, page, cdp, out: Path):
        self.page, self.cdp, self.out = page, cdp, out
        self.frames: list[tuple[float, str]] = []
        self.scenes: list[tuple[str, float]] = []
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir()
        cdp.on("Page.screencastFrame", self._frame)

    def _frame(self, event):
        name = f"{len(self.frames):06d}.jpg"
        (self.out / name).write_bytes(b64decode(event["data"]))
        self.frames.append((event["metadata"]["timestamp"], name))
        asyncio.ensure_future(self.cdp.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]}))

    async def start(self):
        await self.cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 92, "maxWidth": 1920, "maxHeight": 1080})

    async def stop(self):
        await self.cdp.send("Page.stopScreencast")

    async def move(self, x, y, steps=24):
        await self.page.mouse.move(x, y, steps=steps)

    async def point(self, locator, steps=24, pause=0.15):
        # The list redraws as data arrives: an element found a moment ago may be replaced; find it again.
        for attempt in range(5):
            try:
                await locator.scroll_into_view_if_needed(timeout=5000)
                box = await locator.bounding_box()
                if box:
                    break
            except Exception:
                if attempt == 4:
                    raise
            await asyncio.sleep(0.3)
        await self.move(box["x"] + min(box["width"] / 2, 60), box["y"] + box["height"] / 2, steps)
        await asyncio.sleep(pause)

    async def click(self, locator, steps=24):
        await self.point(locator, steps)
        await locator.click()

    async def type(self, locator, text, delay=34):
        await self.click(locator)
        await locator.press_sequentially(text, delay=delay)


def scenes_for(page, rec):
    """Every scene's actions, by name. Each runs while its narration plays."""
    L = page.locator
    wait = asyncio.sleep

    async def open_email(subject):
        await rec.click(L("#list .item", has_text=subject))
        await page.wait_for_selector("article[aria-label='The email'] .body:not(.loading)")

    async def panel(name):
        """Open the right-hand app panel `name` (AI, Activity, ...) unless it is open already."""
        button = L(f".rail-btn[title={name}]")
        if await button.get_attribute("aria-pressed") != "true":
            await rec.click(button)
        await L(".panel-body").wait_for()

    async def relabel(priority):
        await panel("AI")
        select = L(".panel-body select[aria-label=Priority]")
        await rec.point(select, pause=0.6)
        await select.select_option(priority)
        await page.wait_for_function("() => document.querySelector('.head-ai')?.title.includes('corrected by a person')")

    async def start_reply():
        await rec.click(L("article[aria-label='The email'] button[aria-label=Reply]"))  # the reply box replaces the comment bar
        return L("textarea[aria-label=Reply]")

    async def to_settings(section):
        if await L("#settings").is_hidden():
            await rec.click(L("#user-btn"))
            await wait(0.5)
            await rec.click(L("#open-settings"))
            await page.wait_for_selector(".set-page")
        heading = L(f".set-section-head h2:text-is('{section}')")
        if not await heading.is_visible():  # Settings opens on Mailboxes
            await rec.click(L(".set-nav-item", has_text=section))
        await heading.wait_for()

    async def add_mailbox(good_password_only):
        await rec.click(page.get_by_role("button", name="Add mailbox"))
        await wait(0.8)
        await rec.click(L(".tile", has_text="Gmail"))
        form = L(".set-panel form")
        await rec.type(form.locator("input[name=user]"), "support@mailflow.example", 30)
        await wait(0.4)
        if not good_password_only:
            await rec.type(form.locator("input[name=password]"), "wrong password", 30)
            await rec.click(form.get_by_role("button", name="Connect", exact=True))  # not "Connect Google"
            await page.wait_for_selector(".set-panel .error:not([hidden])")
            await wait(1.5)
            await rec.point(form.locator(".error"))
            return
        await rec.type(form.locator("input[name=password]"), demo_n8n.GOOD_PASSWORD, 30)
        await rec.click(form.get_by_role("button", name="Connect", exact=True))
        await page.wait_for_function("() => document.querySelector('#toast')?.textContent.startsWith('support@ is connected')")

    async def model_list():
        await rec.click(L(".provider", has_text="OpenRouter"))
        await page.wait_for_selector(".model")
        await wait(0.8)
        await rec.point(L(".model-browser"), pause=0.6)
        await rec.type(L(".model-browser input"), "flash", 70)
        await wait(1.2)
        await rec.click(L(".model").first)

    # --- the tour -----------------------------------------------------------------
    async def intro():
        await wait(2.5)
        await rec.point(L(".wl-hero h1"), pause=1.5)
        await rec.point(L(".wl-queue-row").first, pause=1.2)
        await rec.point(L(".wl-queue-row").nth(3), pause=1.5)
        await page.mouse.wheel(0, 650)
        await wait(3)
        await page.mouse.wheel(0, -650)

    async def theme():
        toggle = L(".wl-header [data-theme-toggle]")
        await rec.click(toggle)  # system (light here) → light
        await wait(0.3)
        await toggle.click()  # → dark
        await wait(2.6)
        await toggle.click()  # → as the system again
        await wait(0.6)

    async def signin():
        await rec.click(L(".wl-header a.btn.primary"))
        await page.wait_for_url("**/login")
        login = L("#login-form")  # the sign-in page also holds the forgot-password and reset forms
        await rec.type(login.locator("input[name=email]"), ADMIN, 28)
        await rec.type(login.locator("input[name=password]"), PASSWORD, 28)
        await rec.click(login.locator("button[type=submit]"))
        await page.wait_for_selector(".item")

    async def queue():
        await rec.point(L("#list .item").first, pause=1.2)
        await rec.point(L(".nav-item[title='Open']"), pause=0.5)
        await rec.point(L(".nav-item[title='Mentioned']"), pause=0.4)
        await rec.point(L(".nav-item[title='Later']"), pause=0.3)
        await rec.point(L(".nav-item[title='Done']"), pause=0.5)
        await rec.point(L(".nav-item[title='High priority']"), pause=0.5)
        await rec.point(L(".nav-item[title='Needs reply']"), pause=0.5)
        await rec.point(L(".nav-item[title='hello@']"), pause=0.6)
        await rec.point(L(".nav-item[title='Thabo Nkosi']"), pause=1.0)
        await rec.point(L(".pill-btn:has-text('Mine')"), pause=0.5)
        await rec.point(L(".pill-btn:has-text('Unassigned')"), pause=0.3)

    async def urgency():
        await rec.point(L("#list .item .tag.High").first, pause=2.6)
        await rec.point(L("#list .item:not(:has(.tag.High))").first, pause=1.6)  # rows tag High only
        await rec.point(L("#list .item .age.late").first, pause=1.0)

    async def open_():
        await open_email("Report about a participant")
        await wait(1.0)
        await rec.point(L(".head-ai"), pause=1.4)
        await rec.point(L(".head-meta .tags"), pause=1.4)
        await rec.point(L(".head-ai .next"), pause=1.2)
        await rec.point(L("article[aria-label='The email'] .body"), pause=1.0)

    async def thread():
        await open_email("URGENT: Devpost won't accept our video")
        cards = L("#thread .msg")
        await page.wait_for_selector("#thread .comment")
        await rec.point(cards.nth(0), pause=1.6)  # the earlier email, folded
        await rec.point(cards.nth(1), pause=1.6)  # our reply from MailFlow
        await rec.point(L("#thread .comment").first, pause=1.6)
        await rec.click(cards.nth(0).locator(".msg-head"))
        await page.wait_for_selector("#thread .msg .folded-body .body")
        await wait(0.6)
        await rec.point(L("#thread .msg .folded-body .body").first, pause=0.6)

    async def contact():
        await panel("Contact")
        await page.wait_for_selector(".panel-body .links li")
        await rec.point(L("#app-panel .panel-who"), pause=1.0)
        await rec.point(L("#app-panel .facts"), pause=1.4)
        await rec.point(L("#app-panel .links li").nth(1), pause=1.0)

    async def correct():
        await open_email("Can we use code we wrote before?")
        await relabel("Low")
        await wait(0.8)
        await rec.point(L(".head-ai"))

    async def take():
        await open_email("Can I still register?")
        await rec.point(L("select[aria-label='Who has it']"), pause=0.6)
        await page.keyboard.press("a")
        await page.wait_for_selector("#list .item.selected .holder")
        await wait(0.8)
        await rec.point(L("#list .item.selected .holder"), pause=1.0)
        await rec.point(L(".pill-btn:has-text('Mine')"), pause=0.8)
        await panel("Activity")
        await rec.point(L("#activity li").first)

    async def reply():
        await rec.type(await start_reply(), "Hi Ayanda, there are a few places left on the waiting list. I've added you; we'll confirm by Thursday.", 18)
        await wait(0.4)
        await page.keyboard.press("Control+Enter")
        await page.wait_for_function("() => document.querySelector('#toast')?.textContent.startsWith('Reply sent')")

    async def snooze():
        await open_email("Can we use code we wrote before?")
        await wait(0.6)
        await page.keyboard.press("h")
        tomorrow = L(".pop-item:has-text('Tomorrow')")
        await tomorrow.wait_for()
        await rec.point(L(".pop-item").first, pause=0.6)
        await rec.click(tomorrow)
        await page.wait_for_function("() => ![...document.querySelectorAll('#list .item .subject')]"
                                     ".some((s) => s.textContent === 'Can we use code we wrote before?')")
        await wait(0.6)
        await rec.point(L(".nav-item[title='Later']"), pause=0.8)

    async def comment():
        await open_email("Visa invitation letter")
        await wait(0.4)
        await page.keyboard.press("m")
        bar = L(".comment-bar textarea")
        await rec.type(bar, "Can you send the letter today @Tha", 45)
        await page.wait_for_selector(".mentions-list:not([hidden]) button:has-text('Thabo Nkosi')")
        await wait(0.8)
        await page.keyboard.press("Enter")  # picks Thabo from the list
        await bar.press_sequentially("please?", delay=45)
        await page.keyboard.press("Enter")  # sends
        sent = L("#thread .comment", has_text="Can you send the letter today")
        await sent.wait_for()
        await rec.point(sent.locator(".at"), pause=1.0)

    async def assign():
        await open_email("Visa invitation letter")
        who = L("select[aria-label='Who has it']")
        await rec.point(who, pause=0.8)
        await who.select_option(label="Thabo Nkosi")
        await page.wait_for_selector("#list .item.selected .holder")
        await wait(0.8)
        await rec.point(L("#list .item.selected .holder"), pause=0.6)
        await rec.point(L(".nav-item[title='Thabo Nkosi']"), pause=0.8)

    async def views():
        await page.keyboard.press("2")
        await page.wait_for_function("() => document.querySelector('.list-title')?.textContent.startsWith('Later')")
        await rec.point(L("#list .item .tag.later").first, pause=2.2)  # snoozed: when it comes back
        await page.keyboard.press("3")
        await page.wait_for_function("() => document.querySelector('.list-title')?.textContent.startsWith('Done')")
        await open_email("I'd like to volunteer")
        await rec.point(L(".head-btn[title^=Status]"), pause=1.6)  # Open puts it back in the queue
        await rec.click(L(".nav-item[title='More']"))
        await rec.click(L(".nav-item[title='Everything']"))
        await page.wait_for_function("() => document.querySelector('.list-title')?.textContent === 'Everything'")
        await wait(1.2)
        await page.keyboard.press("1")

    async def compose():
        await page.keyboard.press("c")
        form = L("#compose")
        await form.wait_for()
        await rec.type(form.locator("input[name=to]"), "judges@example.com", 30)
        await rec.type(form.locator("input[name=subject]"), "Late video links", 30)
        await rec.type(form.locator("textarea"), "Team Byte Me will send their video link by 18:30.", 24)
        await rec.click(L("#compose-close"))
        await page.wait_for_function("() => document.querySelector('.nav-item[title=Drafts] .n')?.textContent === '1'")
        await rec.click(L(".nav-item[title=Drafts]"))
        await page.wait_for_function("() => document.querySelector('.list-title')?.textContent.startsWith('Drafts')")
        await rec.click(L("#list .item", has_text="Late video links"))
        await form.wait_for()
        await wait(0.6)
        await page.keyboard.press("Control+Enter")
        await page.wait_for_selector("#toast:has-text('Sent from hello@')")
        await wait(1.0)
        await page.keyboard.press("1")

    async def keys():
        await open_email("Looking for a team")
        await wait(0.6)
        await page.keyboard.press("j")
        await wait(1.0)
        await page.keyboard.press("k")
        await wait(0.8)
        await page.keyboard.press("e")
        await page.wait_for_selector("#toast .toast-action")
        await wait(1.4)
        await page.keyboard.press("z")
        await wait(1.0)
        await page.keyboard.press("?")
        await page.wait_for_selector("#shortcuts-dialog[open]")
        await wait(2.0)
        await page.keyboard.press("Escape")

    async def filter_():
        search = L("#search")
        await rec.click(L("#search-btn"))  # the box stays hidden until opened
        await rec.type(search, "visa", 90)
        await wait(1.8)
        await search.fill("")
        await search.press("Enter")
        await wait(0.6)
        await rec.click(L(".nav-item[title='sponsors@']"))
        await wait(1.8)
        await rec.click(L(".nav-item[title='sponsors@']"))

    async def health():
        await to_settings("Mailboxes")
        await page.wait_for_selector(".health:not(.running)")
        await wait(0.8)
        await rec.point(L(".health-words"), pause=1.2)
        await rec.click(page.get_by_role("button", name="Details"))
        await wait(1.0)
        await rec.point(L(".check-group[aria-label='Mailbox press@'] li.check.warn"), pause=1.0)

    async def boxes():
        await rec.click(page.get_by_role("button", name="Hide details"))
        rows = L(".set-list .set-row")
        await rec.point(rows.nth(0).locator(".set-row-main"), pause=1.2)
        await rec.point(rows.nth(0).locator(".chip"), pause=0.8)
        await rec.point(rows.nth(0).locator(".set-row-meta"), pause=0.8)
        await rec.point(rows.nth(1).locator(".chip"), pause=0.4)

    async def add():
        await add_mailbox(good_password_only=False)

    async def added():
        form = L(".set-panel form")
        password = form.locator("input[name=password]")
        await password.fill("")
        await rec.type(password, demo_n8n.GOOD_PASSWORD, 30)
        await rec.click(form.get_by_role("button", name="Connect", exact=True))
        await page.wait_for_function("() => document.querySelector('#toast')?.textContent.startsWith('support@ is connected')")
        await wait(0.6)
        row = L(".set-row", has=L(".mailbox-name", has_text="support@"))
        await rec.point(row, pause=1.2)
        await rec.point(row.locator(".row-actions"), pause=0.5)

    async def replies():
        await rec.click(L(".set-row", has=L(".mailbox-name", has_text="sponsors@")).get_by_role("button", name="Replies"))
        form = L(".set-panel form")
        await rec.type(form.locator("input[name=from_address]"), "sponsors@mailflow.example", 18)
        await rec.type(form.locator("input[name=user]"), "sponsors@mailflow.example", 18)
        await rec.type(form.locator("input[name=password]"), demo_n8n.GOOD_PASSWORD, 24)
        await rec.type(form.locator("input[name=host]"), "smtp.mailflow.example", 22)
        await rec.click(form.get_by_role("button", name="Test and save"))
        await page.wait_for_function("() => document.querySelector('#toast')?.textContent.includes('now go out over SMTP')")

    async def ai():
        await to_settings("AI model")
        await rec.point(L(".set-current"), pause=2.0)
        await rec.point(L(".provider-grid"), pause=0.8)
        await model_list()

    async def back():
        await rec.click(L(".provider").first)
        await wait(0.6)
        use = L(".set-card form button[type=submit]")
        await rec.click(use)
        await page.wait_for_function("() => document.querySelector('#toast')?.textContent.startsWith('The next emails')")

    async def labels_():
        await to_settings("Labels")
        await page.wait_for_selector(".labels-form")
        await rec.point(L(".preset-row"), pause=1.2)
        await rec.point(L(".labels-form .label-row").first, pause=1.0)
        await rec.point(L(".labels-form .label-row").nth(2), pause=0.8)
        await rec.point(L(".set-card[aria-label='Priority']"), pause=1.2)

    async def alerts():
        await to_settings("Alerts")
        await rec.point(L(".set-card"), pause=0.4)

    async def team():
        await to_settings("Team")
        form = L(".set-card form")
        await rec.type(form.locator("input[name=name]"), "Ayanda Mokoena", 30)
        await rec.type(form.locator("input[name=email]"), "ayanda@mailflow.example", 24)
        await rec.type(form.locator("input[name=password]"), "a first password 123", 20)
        await rec.click(form.get_by_role("button", name="Add person"))
        await L(".set-row", has_text="ayanda@mailflow.example").wait_for()

    async def close():
        await wait(0.6)
        await rec.click(page.get_by_role("button", name="Inbox"))
        await wait(1.2)
        await page.keyboard.press("1")

    # --- the teaser ---------------------------------------------------------------------
    async def t_intro():
        await rec.point(L("#list .item").first, pause=0.8)

    async def t_queue():
        await open_email("Report about a participant")
        await rec.point(L(".head-ai"), pause=0.6)

    async def t_take():
        await open_email("Can I still register?")
        await page.keyboard.press("a")
        await page.wait_for_selector("#list .item.selected .holder")
        await rec.type(await start_reply(), "Hi Ayanda, you're on the waiting list.", 16)
        await page.keyboard.press("Control+Enter")
        await page.wait_for_function("() => document.querySelector('#toast')?.textContent.startsWith('Reply sent')")

    async def t_add():
        await to_settings("Mailboxes")
        await add_mailbox(good_password_only=True)

    async def t_ai():
        await to_settings("AI model")
        await model_list()

    async def t_team():
        await to_settings("Team")
        form = L(".set-card form")
        await rec.type(form.locator("input[name=name]"), "Ayanda Mokoena", 22)
        await rec.type(form.locator("input[name=email]"), "ayanda@mailflow.example", 16)
        await rec.type(form.locator("input[name=password]"), "a first password 123", 14)
        await rec.click(form.get_by_role("button", name="Add person"))
        await L(".set-row", has_text="ayanda@mailflow.example").wait_for()

    async def t_close():
        await rec.click(page.get_by_role("button", name="Inbox"))

    # --- how it works, for the board ------------------------------------------------------
    async def b_intro():
        await wait(1.0)
        await rec.point(L("#list .item").first, pause=1.6)
        await rec.point(L("#list .item .tag.High").first, pause=1.6)
        for box in ("hello@", "sponsors@", "press@"):
            await rec.point(L(f".nav-item[title='{box}']"), pause=0.8)

    async def b_problem():
        await page.goto(explainers.url(explainers.PROBLEM))  # the screencast carries on across the move
        await wait(3.0)
        await rec.point(L("li.late"), pause=2.5)
        await rec.point(L("li.twice"), pause=1.5)

    async def b_how():
        start = time.time()
        await page.goto(explainers.url(explainers.HOW))
        text = next(words for name, _, words in VIDEOS["board"] if name == "b-how")
        length = duration("b-how")
        for n, word in enumerate(("One:", "Two:", "Three:", "Four:"), 1):  # each step lights as it is named
            await asyncio.sleep(max(start + length * text.index(word) / len(text) - time.time(), 0))
            await page.evaluate(f"show({n})")
            await rec.point(L(".step").nth(n - 1), pause=0.3)

    async def b_queue():
        await page.goto("/")
        await page.wait_for_selector("#list .item")
        await rec.point(L("#list .item .tag.High").first, pause=1.4)
        await rec.point(L("#list .item").nth(3), pause=0.8)
        await rec.point(L(".nav-item[title='Needs reply']"), pause=0.6)
        await rec.point(L(".pill-btn:has-text('Mine')"), pause=0.6)
        for view in ("Later", "Done"):
            await rec.point(L(f".nav-item[title='{view}']"), pause=0.6)

    async def b_open():
        await open_email("Visa invitation letter")
        await wait(0.3)
        await rec.point(L(".head-ai"), pause=0.8)
        await rec.point(L(".head-meta .tags"), pause=0.7)
        await rec.point(L(".head-ai .next"), pause=0.5)
        await rec.point(L(".attachments"), pause=1.2)
        await relabel("High")
        await rec.point(L(".head-ai"))

    async def b_take():
        await open_email("Can I still register?")
        await rec.point(L("select[aria-label='Who has it']"), pause=0.5)
        await page.keyboard.press("a")
        await page.wait_for_selector("#list .item.selected .holder")
        await rec.point(L("#list .item.selected .holder"), pause=0.8)
        await rec.type(await start_reply(), "Hi Ayanda, there are a few places left on the waiting list. I've added you.", 16)
        await page.keyboard.press("Control+Enter")
        await page.wait_for_function("() => document.querySelector('#toast')?.textContent.startsWith('Reply sent')")

    async def b_connect():
        await to_settings("Mailboxes")
        await rec.click(page.get_by_role("button", name="Add mailbox"))
        await wait(0.6)
        form = L(".connect-form")
        await rec.type(form.locator("input[name=label]"), "sponsors@", 40)
        await rec.type(form.locator("input[name=shared]"), "sponsors@unitedhacks.example", 24)
        await rec.point(form.get_by_role("button", name="Connect Microsoft 365"), pause=0.8)
        await rec.point(form.get_by_role("button", name="Connect Google"), pause=0.6)
        await rec.click(L(".tile", has_text="IMAP"))
        password = L(".set-panel form input[name=password]")
        await rec.point(password, pause=0.8)
        await rec.point(L(".set-panel form").get_by_role("button", name="Connect", exact=True), pause=1.0)
        await rec.click(L(".set-panel").get_by_role("button", name="Close"))

    async def b_safe():
        await to_settings("Team")
        thabo = L(".set-row", has_text="Thabo Nkosi")
        await rec.point(thabo.locator(".set-row-main"), pause=0.6)
        await rec.click(thabo.locator("button[aria-expanded]"))
        panel = L(".access-panel")
        await rec.click(panel.get_by_text("Only these mailboxes"))
        await rec.click(panel.locator("input[name=mailbox]").first)
        await rec.point(panel, pause=1.0)
        await to_settings("Mailboxes")
        await page.wait_for_selector(".health:not(.running)")
        await rec.point(L(".health-words"), pause=1.4)
        await rec.point(L(".set-list .set-row").first.locator(".chip"), pause=1.0)
        await to_settings("Alerts")
        await rec.point(L(".set-card"), pause=0.6)

    async def b_close():
        await rec.click(page.get_by_role("button", name="Inbox"))
        await wait(1.0)
        await page.keyboard.press("1")

    return {
        "intro": intro, "theme": theme, "signin": signin, "queue": queue, "urgency": urgency, "open": open_,
        "thread": thread, "contact": contact, "correct": correct, "take": take, "reply": reply, "snooze": snooze,
        "comment": comment, "assign": assign, "views": views, "compose": compose, "keys": keys, "filter": filter_,
        "health": health,
        "boxes": boxes, "add": add, "added": added, "replies": replies, "ai": ai, "back": back, "labels": labels_, "alerts": alerts, "team": team,
        "close": close,
        "t-intro": t_intro, "t-queue": t_queue, "t-take": t_take, "t-add": t_add, "t-ai": t_ai, "t-team": t_team,
        "t-close": t_close,
        "b-intro": b_intro, "b-problem": b_problem, "b-how": b_how, "b-queue": b_queue, "b-open": b_open,
        "b-take": b_take, "b-connect": b_connect, "b-labels": labels_, "b-safe": b_safe, "b-close": b_close,
    }


async def scene(rec, name, length, actions):
    """Start the narration for `name` now; run the actions; hold until the narration has finished."""
    start = time.time()
    rec.scenes.append((name, start))
    await actions()
    left = start + length + PAD - time.time()
    if left > 0:
        await asyncio.sleep(left)
    else:
        print(f"scene {name}: actions overran the narration by {-left:.1f}s")


async def main(video: str, dry: bool = False):
    plan = VIDEOS[video]
    site = serve()
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=CHROME)
        context = await browser.new_context(base_url=site, viewport=VIEW, device_scale_factor=4 / 3, color_scheme="light")
        await context.add_init_script(CURSOR)
        await context.add_init_script(NO_TIP)
        page = await context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        if video in ("teaser", "board"):  # these open in the queue: sign in off camera
            await page.goto("/login")
            await page.fill("#login-form input[name=email]", ADMIN)
            await page.fill("#login-form input[name=password]", PASSWORD)
            await page.click("#login-form button[type=submit]")
            await page.wait_for_selector(".item")
            if video == "board":  # the demo pauses press@ for the tour's health scene; the board sees all well
                resumed = await page.request.post("/api/integrations/mailboxes/press@/resume", headers={"x-mailflow": "1"})
                assert resumed.ok, await resumed.text()
                status = await (await page.request.get("/api/integrations/status")).json()
                if left := [c["title"] for c in status["checks"] if c["state"] in ("warn", "fail")]:
                    print("board: health still shows", left)
                await page.reload()
                await page.wait_for_selector(".item")
        else:
            await page.goto("/")
            await page.wait_for_selector(".wl-hero")
        await asyncio.sleep(0.5)

        cdp = await context.new_cdp_session(page)
        rec = Recorder(page, cdp, HERE / ("dry-frames" if dry else f"frames-{video}"))
        if not dry:
            await rec.start()
        await rec.move(VIEW["width"] / 2, VIEW["height"] / 2, steps=1)
        await asyncio.sleep(0.6)
        steps = scenes_for(page, rec)
        for name, _chapter, _text in plan:
            try:
                started = time.time()
                await scene(rec, name, 0 if dry else duration(name), steps[name])
                if dry:
                    print(f"scene {name}: ok, {time.time() - started:.1f}s")
            except Exception:
                await page.screenshot(path=str(HERE / "fail.png"))
                print(f"scene {name} failed; screenshot in fail.png")
                raise
        await asyncio.sleep(0.5)
        end = time.time()
        if dry:
            await browser.close()
            shutil.rmtree(rec.out)
            print(f"{video}: every scene ran; page errors: {errors or 'none'}")
            return
        await rec.stop()
        await asyncio.sleep(0.3)
        await browser.close()

    (HERE / f"timeline-{video}.json").write_text(json.dumps({"frames": rec.frames, "scenes": rec.scenes, "end": end}, indent=1))
    print(f"{video}: {len(rec.frames)} frames, {end - rec.frames[0][0]:.1f}s; page errors: {errors or 'none'}")


if __name__ == "__main__":
    args = sys.argv[1:]
    asyncio.run(main(next((a for a in args if not a.startswith("--")), "tour"), dry="--dry" in args))
