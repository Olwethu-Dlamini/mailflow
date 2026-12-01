"""docs/WALKTHROUGH.md (the presenter's script) as deck/MailFlow-walkthrough.pdf, A4."""

import asyncio
import os
from pathlib import Path

import markdown
from playwright.async_api import async_playwright

REPO = Path(__file__).resolve().parents[2]
SOURCE = REPO / "docs" / "WALKTHROUGH.md"
OUT = REPO / "deck" / "MailFlow-walkthrough.pdf"
CSS = """body{font-family:'Noto Sans',sans-serif;font-size:10.5pt;line-height:1.45;color:#1c1d22;margin:0}
h1{color:#5b5bd6;font-size:22pt;margin:0 0 6pt}
h2{font-size:13.5pt;border-bottom:2px solid #efeffd;padding-bottom:3pt;margin:16pt 0 6pt;break-after:avoid}
table{border-collapse:collapse;width:100%;margin:6pt 0}
td,th{border:1px solid #dcdce6;padding:4pt 6pt;vertical-align:top;text-align:left}
th{background:#efeffd}tr{break-inside:avoid}
blockquote{border-left:4px solid #5b5bd6;margin:6pt 0;padding:4pt 10pt;background:#f7f7fe}
pre{background:#f4f4f7;padding:8pt;font-size:8pt;overflow:hidden;white-space:pre}code{font-size:9pt}ul{padding-left:16pt}"""


async def main():
    text = SOURCE.read_text().replace("- [ ]", "- ☐")
    body = markdown.markdown(text, extensions=["tables", "fenced_code"])
    html = f"<!doctype html><meta charset=utf-8><title>MailFlow walkthrough</title><style>{CSS}</style>{body}"
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            executable_path=os.environ.get("MAILFLOW_CHROME") or None
        )
        page = await browser.new_page()
        await page.set_content(html)
        await page.pdf(
            path=str(OUT),
            format="A4",
            margin={"top": "16mm", "bottom": "16mm", "left": "15mm", "right": "15mm"},
        )
        await browser.close()
    print(OUT)


asyncio.run(main())
