"""Title and end cards (1920x1080 PNG) in MailFlow's own colours, for build.py: title.png and end.png
for the tour and the teaser, board-title.png and board-end.png for the board's how-it-works."""

import asyncio
import os
from pathlib import Path

from playwright.async_api import async_playwright

HERE = Path(__file__).resolve().parent
LOGO = (
    '<svg viewBox="0 0 32 32" width="120" height="120"><rect width="32" height="32" rx="8" fill="#5b5bd6"/>'
    '<path d="M8 23V9h3.2l4.8 7.4L20.8 9H24v14h-3.2v-8.9L16 21l-4.8-6.9V23z" fill="#fff"/></svg>'
)
PAGE = """<!doctype html><html><head><style>
html,body{margin:0;width:1440px;height:810px;background:#fff;font-family:"Noto Sans",system-ui,sans-serif;color:#1c1d22}
.wrap{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:26px;
  background:radial-gradient(1200px 600px at 50% 0%,#efeffd,#fff 70%)}
h1{font-size:76px;margin:0;letter-spacing:-1.5px}
p{font-size:30px;margin:0;color:#5c5f6b}
.small{font-size:22px;color:#8a8d99;margin-top:30px}
b{color:#5b5bd6}
</style></head><body><div class="wrap">%s</div></body></html>"""

CARDS = {
    "title": LOGO + "<h1>MailFlow</h1><p>Every mailbox. <b>One calm queue.</b></p>"
    "<p class=small>Product walkthrough</p>",
    "end": LOGO
    + "<h1>MailFlow</h1><p>One queue, every mailbox, <b>nothing missed.</b></p>"
    "<p class=small>mailflow.22112002.xyz</p>",
    "board-title": LOGO + "<h1>MailFlow</h1><p>How it works for <b>United Hacks</b></p>"
    "<p class=small>Every hackathon mailbox, one calm queue</p>",
    "board-end": LOGO + "<h1>Thank you</h1><p>MailFlow · one queue for every <b>United Hacks</b> mailbox</p>"
    "<p class=small>mailflow.22112002.xyz</p>",
}


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            executable_path=os.environ.get("MAILFLOW_CHROME") or None
        )
        page = await browser.new_page(
            viewport={"width": 1440, "height": 810}, device_scale_factor=4 / 3
        )
        for name, body in CARDS.items():
            await page.set_content(PAGE.replace("%s", body))
            await page.screenshot(path=str(HERE / f"{name}.png"))
        await browser.close()


asyncio.run(main())
