"""The two drawn pages of the board video (record.py shows them in the browser it records): the
hackathon's mail before MailFlow (PROBLEM), and how MailFlow handles it in four steps (HOW; show(n)
lights step n while the narration names it). Made-up emails only, in MailFlow's own colours."""

from urllib.parse import quote

STYLE = """
html,body{margin:0;width:1440px;height:810px;font-family:"Noto Sans",system-ui,sans-serif;color:#1c1d22;
  background:radial-gradient(1200px 600px at 50% 0%,#efeffd,#fff 70%)}
h1{font-size:44px;margin:56px 0 8px;text-align:center;letter-spacing:-.5px}
.lead{font-size:22px;color:#5c5f6b;text-align:center;margin:0 0 40px}
b.accent{color:#5b5bd6}
"""

INBOXES = {  # inbox: (unread, rows of sender, subject, mark)
    "hello@": (214, [("Ayanda M.", "Can I still register?", ""), ("Sipho D.", "Registration question", ""),
                     ("Lerato K.", "Waiting list?", "twice"), ("Musa T.", "Team of five allowed?", ""),
                     ("Naledi P.", "Registration confirmation", ""), ("Bongani S.", "Forgot my ticket", "")]),
    "sponsors@": (96, [("Newsletter", "Your weekly digest", ""), ("Platform", "New sign-up on the event page", ""),
                       ("Platform", "New sign-up on the event page", ""), ("Acme Cloud", "We want to sponsor the finals", "late"),
                       ("Newsletter", "Webinar invitation", ""), ("Platform", "New sign-up on the event page", "")]),
    "press@": (41, [("Daily News", "Interview request", ""), ("Platform", "Reminder: update your event", ""),
                    ("Radio 1", "Live slot on Friday?", ""), ("Newsletter", "Media kit tips", ""),
                    ("Blogger", "Photos from last year?", ""), ("Platform", "Weekly statistics", "")]),
}


def _row(sender: str, subject: str, mark: str) -> str:
    badge = {"late": "<em class=late>2 days, no answer</em>", "twice": "<em class=twice>answered twice</em>"}.get(mark, "")
    return f"<li class='{mark}'><b>{sender}</b><span>{subject}</span>{badge}</li>"


PROBLEM = f"""<!doctype html><html><head><meta charset=utf-8><style>{STYLE}
.cols{{display:flex;gap:28px;justify-content:center}}
.col{{width:400px;background:#fff;border:1px solid #e3e4ea;border-radius:14px;box-shadow:0 6px 24px #1c1d2210;overflow:hidden}}
.col h2{{margin:0;padding:16px 20px;font-size:22px;border-bottom:1px solid #e3e4ea;background:#f7f7fb}}
.col h2 small{{float:right;font-size:16px;color:#8a8d99;font-weight:normal;margin-top:4px}}
ul{{list-style:none;margin:0;padding:0}}
li{{padding:12px 20px;border-bottom:1px solid #f0f0f4;display:flex;flex-direction:column;gap:2px;font-size:17px}}
li span{{color:#5c5f6b}}
li em{{font-style:normal;font-size:14px;font-weight:bold;align-self:flex-start;border-radius:6px;padding:2px 8px;margin-top:4px}}
li.late{{background:#fff4f2}} em.late{{color:#c2410c;background:#ffe4dc}}
li.twice{{background:#fffbea}} em.twice{{color:#a16207;background:#fef3c7}}
</style></head><body>
<h1>Today: three inboxes</h1>
<p class=lead>Hundreds of emails near a deadline, and <b class=accent>nobody sees the whole picture</b></p>
<div class=cols>{"".join(
    f"<section class=col><h2>{box}<small>{unread} unread</small></h2><ul>{''.join(_row(*r) for r in rows)}</ul></section>"
    for box, (unread, rows) in INBOXES.items())}</div>
</body></html>"""

STEPS = [
    ("Collect", "Every new email from hello@, sponsors@ and press@, within a minute",
     "Gmail · Microsoft 365 · any IMAP"),
    ("Sort", "Rules for newsletters and notifications; an AI model reads the rest",
     "The AI runs on our own server: no email leaves it"),
    ("One queue", "Topic, High / Medium / Low, a one-line summary and the next step",
     "The urgent ones on top"),
    ("Reply", "An organiser takes it and replies from the same address",
     "Same conversation, no double answers"),
]

HOW = f"""<!doctype html><html><head><meta charset=utf-8><style>{STYLE}
body{{display:flex;flex-direction:column;justify-content:center}} h1{{margin-top:0}}
.steps{{display:flex;align-items:stretch;justify-content:center;gap:0}}
.step{{box-sizing:border-box;width:290px;background:#fff;border:2px solid #e3e4ea;border-radius:16px;padding:28px 24px;
  opacity:.32;transition:opacity .5s,border-color .5s,box-shadow .5s}}
.step.on{{opacity:1;border-color:#5b5bd6;box-shadow:0 10px 30px #5b5bd622}}
.step i{{display:inline-flex;width:44px;height:44px;border-radius:50%;background:#5b5bd6;color:#fff;font-style:normal;
  font-weight:bold;font-size:22px;align-items:center;justify-content:center}}
.step h2{{font-size:28px;margin:16px 0 10px}}
.step p{{font-size:20px;line-height:1.45;margin:0 0 16px}}
.step small{{display:block;font-size:16px;color:#5b5bd6;font-weight:bold}}
.arrow{{align-self:center;font-size:40px;color:#c7c8d6;padding:0 10px}}
</style><script>function show(n){{document.querySelectorAll('.step')[n-1].classList.add('on')}}</script></head><body>
<h1>How MailFlow works</h1>
<p class=lead>Four steps for every email to <b class=accent>United Hacks</b></p>
<div class=steps>{'<div class=arrow>→</div>'.join(
    f"<div class=step><i>{n}</i><h2>{title}</h2><p>{text}</p><small>{note}</small></div>"
    for n, (title, text, note) in enumerate(STEPS, 1))}</div>
</body></html>"""


def url(page: str) -> str:
    """The page as a data: URL, for page.goto (no server, no CSP)."""
    return "data:text/html;charset=utf-8," + quote(page)
