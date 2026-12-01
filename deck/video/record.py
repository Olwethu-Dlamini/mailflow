"""Record the MailFlow walkthrough against deck/demo_server.py (made-up emails, stand-in n8n).

Run through make.sh, or from the app folder so Playwright and the app are importable:
  cd app && uv run --group dev python ../deck/video/record.py

Writes frames/ (CDP screencast JPEGs, 1920x1080) and timeline.json (frame times and when each
scene's narration starts), which build.py turns into the MP4.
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
from narration import SCENES

CHROME = os.environ.get("MAILFLOW_CHROME") or None  # None: Playwright's own Chromium
VIEW = {"width": 1440, "height": 810}  # x 4/3 = 1920x1080 frames
PAD = 1.1  # silence after each scene's narration


def durations() -> dict[str, float]:
    out = {}
    for name, _ in SCENES:
        probe = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                HERE / "audio" / f"{name}.mp3",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        out[name] = float(probe.stdout)
    return out


def serve() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            demo_server.build_app(port),
            host="127.0.0.1",
            port=port,
            log_level="warning",
        )
    )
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
      marginLeft: '-4px', marginTop: '-3px', zIndex: 2147483647, pointerEvents: 'none',
      transition: 'transform 120ms ease'});
    c.innerHTML = '<svg width="22" height="22" viewBox="0 0 22 22"><path d="M4 3 L4 18 L8.2 14.2 L11 20 L13.6 18.8 L10.9 13.2 L16.5 13.2 Z" fill="#111" stroke="#fff" stroke-width="1.4" stroke-linejoin="round"/></svg>';
    document.documentElement.appendChild(c);
    const ring = document.createElement('div');
    ring.id = '__ring';
    Object.assign(ring.style, {position: 'fixed', width: '34px', height: '34px', marginLeft: '-17px', marginTop: '-17px',
      borderRadius: '50%', border: '3px solid rgba(37,99,235,.85)', zIndex: 2147483646, pointerEvents: 'none',
      opacity: '0', transform: 'scale(.4)', transition: 'opacity 380ms ease, transform 380ms ease'});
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


class Recorder:
    def __init__(self, page, cdp):
        self.page, self.cdp = page, cdp
        self.frames: list[tuple[float, str]] = []
        self.scenes: list[tuple[str, float]] = []
        self.mouse = (VIEW["width"] / 2, VIEW["height"] / 2)
        out = HERE / "frames"
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir()
        self.out = out
        cdp.on("Page.screencastFrame", self._frame)

    def _frame(self, event):
        name = f"{len(self.frames):06d}.jpg"
        (self.out / name).write_bytes(b64decode(event["data"]))
        self.frames.append((event["metadata"]["timestamp"], name))
        asyncio.ensure_future(
            self.cdp.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})
        )

    async def start(self):
        await self.cdp.send(
            "Page.startScreencast",
            {"format": "jpeg", "quality": 92, "maxWidth": 1920, "maxHeight": 1080},
        )

    async def stop(self):
        await self.cdp.send("Page.stopScreencast")

    async def move(self, x, y, steps=24):
        await self.page.mouse.move(x, y, steps=steps)
        self.mouse = (x, y)

    async def point(self, locator, steps=24):
        await locator.scroll_into_view_if_needed()
        box = await locator.bounding_box()
        await self.move(
            box["x"] + min(box["width"] / 2, 60), box["y"] + box["height"] / 2, steps
        )
        await asyncio.sleep(0.15)

    async def click(self, locator, steps=24):
        await self.point(locator, steps)
        await locator.click()

    async def type(self, locator, text, delay=38):
        await self.click(locator)
        await locator.press_sequentially(text, delay=delay)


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


async def main():
    lengths = durations()
    site = serve()
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=CHROME)
        context = await browser.new_context(
            base_url=site,
            viewport=VIEW,
            device_scale_factor=4 / 3,
            color_scheme="light",
        )
        await context.add_init_script(CURSOR)
        page = await context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        # Signed in once off camera to dismiss the sidebar tip, then out again.
        await page.goto("/login")
        await page.fill("input[name=email]", "demo@mailflow.example")
        await page.fill("input[name=password]", "demo-password-123")
        await page.click("button[type=submit]")
        await page.wait_for_selector(".item")
        if await page.locator("#guide-tip").is_visible():
            await page.click("#guide-tip-close")
        await context.clear_cookies()
        await page.goto("/")
        await page.wait_for_selector(".wl-hero")
        await asyncio.sleep(0.5)

        cdp = await context.new_cdp_session(page)
        rec = Recorder(page, cdp)
        await rec.start()
        await rec.move(*rec.mouse, steps=1)
        await asyncio.sleep(0.6)
        L = page.locator

        async def welcome():
            await asyncio.sleep(3.0)
            await rec.move(900, 500, 30)
            await page.mouse.wheel(0, 700)
            await asyncio.sleep(3.5)
            await rec.point(L(".wl-steps h3").first)
            await asyncio.sleep(2.5)
            await page.mouse.wheel(0, -900)
            await asyncio.sleep(1.2)
            await rec.click(L(".wl-hero a.btn.primary"))
            await page.wait_for_url("**/login")

        async def queue():
            await rec.type(L("input[name=email]"), "demo@mailflow.example", 25)
            await rec.type(L("input[name=password]"), "demo-password-123", 25)
            await rec.click(L("button[type=submit]"))
            await page.wait_for_selector(".item")
            await asyncio.sleep(2.0)
            await rec.point(L("#list .item").first)
            await asyncio.sleep(1.2)
            await rec.point(L("#list .item").nth(3))
            await asyncio.sleep(1.5)
            await rec.point(L(".nav-item[title^='Needs reply']"))
            await asyncio.sleep(0.8)
            await rec.point(L(".nav-item[title^='P1']"))

        async def open_():
            await rec.click(L("#list .item", has_text="Report about a participant"))
            await page.wait_for_selector(".message .body:not(.loading)")
            await asyncio.sleep(1.5)
            await rec.point(L(".detail-tags"))
            await asyncio.sleep(2.5)
            await rec.point(L(".message .body"))

        async def correct():
            await rec.click(
                L("#list .item", has_text="Can we use code we wrote before?")
            )
            await page.wait_for_selector(".detail-tags select[aria-label=Priority]")
            await asyncio.sleep(1.2)
            sel = L(".detail-tags select[aria-label=Priority]")
            await rec.point(sel)
            await asyncio.sleep(0.6)
            await sel.select_option("P3")
            await page.wait_for_function(
                "() => document.querySelector('.ai-label')?.textContent.includes('corrected by a person')"
            )
            await asyncio.sleep(1.0)
            await rec.point(L(".ai-label"))

        async def reply():
            await rec.click(L("#list .item", has_text="Can I still register?"))
            await page.wait_for_selector("select[aria-label='Who has it']")
            await asyncio.sleep(0.8)
            await rec.point(L("select[aria-label='Who has it']"))
            await asyncio.sleep(0.4)
            await page.keyboard.press("a")
            await page.wait_for_selector("#activity li")
            await asyncio.sleep(1.2)
            await rec.point(L("#list .item.selected .holder"))
            await asyncio.sleep(1.0)
            box = L("form.reply textarea")
            await rec.type(
                box,
                "Hi Ayanda, we have a few places left on the waiting list. I've added you; "
                "we'll confirm by Thursday.",
                22,
            )
            await asyncio.sleep(0.5)
            await page.keyboard.press("Control+Enter")
            await page.wait_for_function(
                "() => document.querySelector('#toast')?.textContent.startsWith('Reply sent')"
            )

        async def keys():
            await rec.click(L("#list .item", has_text="Looking for a team"))
            await page.wait_for_selector(".message .body:not(.loading)")
            await asyncio.sleep(1.4)
            await page.keyboard.press("e")
            await page.wait_for_selector("#toast .toast-action")
            await asyncio.sleep(1.8)
            await page.keyboard.press("z")

        async def status():
            await rec.click(L("#user-btn"))
            await asyncio.sleep(0.6)
            await rec.click(L("#open-integrations"))
            await page.wait_for_selector(
                "#integrations-dialog[open] .status-summary:not(.running)"
            )
            await asyncio.sleep(2.0)
            await rec.point(L(".check-group[aria-label='n8n']"))
            await asyncio.sleep(1.5)
            await rec.point(
                L(".check-group[aria-label='Mailbox press@'] li.check.warn")
            )
            await asyncio.sleep(1.8)
            fix = L(
                ".check-group[aria-label='Mailbox press@'] li.check.warn"
            ).get_by_role("button", name="Fix")
            await rec.point(fix)

        async def connect():
            fix = L(
                ".check-group[aria-label='Mailbox press@'] li.check.warn"
            ).get_by_role("button", name="Fix")
            await rec.click(fix)
            await page.wait_for_selector("table.mailboxes")
            await asyncio.sleep(1.0)
            form = L("#integrations-body form")
            await rec.type(form.locator("input[name=label]"), "support@", 45)
            await rec.type(
                form.locator("input[name=user]"), "support@mailflow.example", 25
            )
            await rec.type(form.locator("input[name=password]"), "wrong password", 30)
            await rec.click(form.locator("button[type=submit]"))
            await page.wait_for_selector("#integrations-body .error:not([hidden])")
            await asyncio.sleep(2.2)
            pw = form.locator("input[name=password]")
            await pw.fill("")
            await rec.type(pw, demo_n8n.GOOD_PASSWORD, 30)
            await rec.click(form.locator("button[type=submit]"))
            await page.wait_for_function(
                "() => [...document.querySelectorAll('table.mailboxes .mailbox-name b')].some((b) => b.textContent === 'support@')"
            )

        async def smtp():
            form = L("#integrations-body form")
            await page.wait_for_function(
                "() => document.querySelector('#integrations-body form h3')?.textContent === 'Replies from support@'"
            )
            await rec.point(form.locator("h3"))
            await asyncio.sleep(0.8)
            await rec.type(
                form.locator("input[name=password]"), demo_n8n.GOOD_PASSWORD, 30
            )
            await rec.type(
                form.locator("input[name=from_name]"), "Hackathon support desk", 30
            )
            await rec.click(form.locator("button[type=submit]"))
            await page.wait_for_function(
                "() => document.querySelector('#toast')?.textContent.includes('now go out over SMTP')"
            )

        async def ai():
            await rec.click(page.get_by_role("tab", name="AI that sorts"))
            await asyncio.sleep(2.5)
            form = L("#integrations-body form")
            sel = form.locator("select[name=provider]")
            await rec.point(sel)
            await sel.select_option("openai")
            await asyncio.sleep(1.0)
            await rec.type(form.locator("input[name=api_key]"), demo_n8n.GOOD_KEY, 45)
            await rec.click(form.get_by_role("button", name="Check key"))
            await page.wait_for_function(
                "() => document.querySelector('#integrations-body .error.ok')?.textContent.startsWith('The key works')"
            )
            await asyncio.sleep(1.5)

        async def alerts():
            await rec.click(page.get_by_role("tab", name="Alerts"))
            await asyncio.sleep(1.5)
            await rec.point(L("#integrations-body h3", has_text="Where alerts go"))
            await asyncio.sleep(3.0)
            await rec.click(page.get_by_role("tab", name="Status"))

        async def close():
            await page.wait_for_selector(".status-summary:not(.running)")
            await asyncio.sleep(1.5)
            await page.keyboard.press("Escape")
            await asyncio.sleep(0.6)
            await page.keyboard.press("1")

        steps = {
            "welcome": welcome,
            "queue": queue,
            "open": open_,
            "correct": correct,
            "reply": reply,
            "keys": keys,
            "status": status,
            "connect": connect,
            "smtp": smtp,
            "ai": ai,
            "alerts": alerts,
            "close": close,
        }
        for name, _ in SCENES:
            try:
                await scene(rec, name, lengths[name], steps[name])
            except Exception:
                await page.screenshot(path=str(HERE / "fail.png"))
                print(f"scene {name} failed; screenshot in fail.png")
                raise
        await asyncio.sleep(0.5)
        end = time.time()
        await rec.stop()
        await asyncio.sleep(0.3)
        await browser.close()

    (HERE / "timeline.json").write_text(
        json.dumps({"frames": rec.frames, "scenes": rec.scenes, "end": end}, indent=1)
    )
    print(
        f"{len(rec.frames)} frames, {end - rec.frames[0][0]:.1f}s; page errors: {errors or 'none'}"
    )


asyncio.run(main())
