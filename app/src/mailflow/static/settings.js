"use strict";
// Settings (admins): one page for everything MailFlow is connected to. A health line on top, then
// Mailboxes (add one in a minute; sign-in and replies), the AI model that sorts the mail (a provider,
// a key, a model from a searchable list), Alerts, the Team, and Requests sent with the welcome page's
// contact form (only on a copy that sells hosting).
// Uses app.js's helpers (el, api, icon, toast, openDialog, showTime, fullTime, avatar, colourOf, me,
// googleSignIn). Passwords and keys are sent once and never come back from the server.
// Address: #settings/<section>, so a reload or Back keeps the place.

const SECTIONS = [["mailboxes", "Mailboxes", "mail"], ["ai", "AI model", "cpu"], ["labels", "Labels", "tag"], ["alerts", "Alerts", "bell"], ["team", "Team", "users"], ["requests", "Requests", "inbox"]];
const EXPECT_HOURS = [6, 12, 24, 48, 72, 168]; // "expect an email at least every …" choices on a mailbox
const NO_HEALTH = ["team", "requests"]; // sections without the health line
const MAILBOX_PRESETS = {
  gmail: {
    label: "Gmail or Google Workspace", short: "Gmail", imap: ["imap.gmail.com", 993], smtp: ["smtp.gmail.com", 465, "ssl"],
    password: "App password", help: ["Make an app password: Google Account → Security → 2-Step Verification → App passwords.", "https://myaccount.google.com/apppasswords"],
  },
  microsoft: {
    label: "Outlook or Microsoft 365", short: "Microsoft 365", imap: ["outlook.office365.com", 993], smtp: ["smtp.office365.com", 587, "starttls"],
    password: "Password", help: ["The mailbox must allow IMAP and SMTP AUTH; many Microsoft 365 tenants turn password sign-in off.", "https://learn.microsoft.com/exchange/clients-and-mobile-in-exchange-online/authenticated-client-smtp-submission"],
  },
  other: {
    label: "Another provider (IMAP)", short: "IMAP", imap: ["", 993], smtp: ["", 587, "starttls"],
    password: "Password", help: ["Your provider's IMAP and SMTP settings, with TLS. They are under Advanced below.", ""],
  },
};
const SINCE = [["0", "From today"], ["7", "From the last 7 days"], ["30", "From the last 30 days"]];
// Mailboxes connected by signing in: their kind → the provider (/auth/mailbox/start?provider=) and its name.
const SIGN_IN = { gmail: ["google", "Google"], outlook: ["microsoft", "Microsoft 365"] };
const PRESET_SIGN_IN = { gmail: "google", microsoft: "microsoft" }; // an IMAP preset → the provider that can sign it in instead
const NEW_KEY = "__new__";
const CHECK_STATES = { ok: ["check", "Working"], warn: ["warning", "Needs a look"], fail: ["x", "Not working"], info: ["info", "Note"] };
const KIND_TAG = { local: "Private", router: "Hundreds of models", cloud: "Cloud" };

let settings = null; // the last overview from the server (/api/integrations)
let contactRequests = null; // {offered, requests} from the welcome page's contact form, or null when unknown
let section = "mailboxes";
let panel = null; // the open form on Mailboxes: {kind: "add" | "signin" | "replies", label?, preset?}
let health = null; // the last status check ({checks, at}), or null when it should run again
let healthRunning = false;
let healthOpen = false; // the details under the health line
let aiProvider = null; // the provider picked on AI model
let aiModels = null; // its models ([{id, name, context, price_in, price_out, recommended}]), null while loading
let aiModel = ""; // the model picked
let aiQuery = "";
const catalogue = new Map(); // provider → its models from the public catalogue
let redrawModels = null; // the shown model list's redraw, so a list that arrives late does not reset the form

// --- small parts ------------------------------------------------------------

function field(label, input, hint = null) {
  return el("label", {}, label, input, hint ? el("span", { class: "hint", text: hint }) : null);
}

function select(name, pairs, value) {
  const box = el("select", { name });
  for (const [key, text] of pairs) box.append(el("option", { value: key, text, selected: key === value }));
  return box;
}

function errorLine() {
  return el("p", { class: "error", role: "alert", hidden: true });
}

function busy(button, text) {
  const before = button.textContent;
  button.disabled = true;
  button.textContent = text;
  return () => { button.disabled = false; button.textContent = before; };
}

// Run a request from a form: errors show in the form; `done` gets the result.
async function attempt(form, button, working, request, done) {
  const box = form.querySelector(".error");
  box.hidden = true;
  box.classList.remove("ok");
  const restore = busy(button, working);
  try {
    const result = await request();
    if (done) await done(result, box);
  } catch (error) {
    box.textContent = error.message;
    box.hidden = false;
  } finally {
    restore();
  }
}

function said(box, text) {
  box.textContent = text;
  box.classList.add("ok");
  box.hidden = false;
}

function sectionHead(title, text, ...actions) {
  return el("div", { class: "set-section-head" },
    el("div", {}, el("h2", { text: title }), el("p", { class: "muted", text })),
    actions.length ? el("div", { class: "set-actions" }, actions) : null);
}

// --- open, close, draw ------------------------------------------------------------

function settingsOpen() {
  return !$("settings").hidden;
}

function openSettings(to = section) {
  location.hash = `settings/${to}`;
}

function closeSettings() {
  // Back to the inbox: drop the #settings part, keep the queue's own address.
  history.pushState(null, "", location.pathname + location.search);
  showSettings();
}

async function showSettings() {
  const wanted = location.hash.match(/^#settings(?:\/(\w+))?$/);
  if (!wanted || !me?.is_admin) {
    if (settingsOpen()) {
      $("settings").hidden = true;
      document.body.classList.remove("settings-open");
    }
    return;
  }
  const next = SECTIONS.some(([key]) => key === wanted[1]) ? wanted[1] : "mailboxes";
  if (next !== section) panel = null;
  section = next;
  toggleMenu(false);
  closeDrawer();
  $("settings").hidden = false;
  document.body.classList.add("settings-open");
  if (!settings) {
    $("settings").replaceChildren(settingsFrame(el("div", { class: "set-loading" }, el("span", { class: "spinner" }), "Loading settings…")));
    try {
      await loadSettings();
    } catch (error) {
      $("settings").replaceChildren(settingsFrame(el("p", { class: "note warn" }, icon("warning"), el("span", { text: error.message }))));
      return;
    }
  }
  renderSettings();
  $("settings").querySelector(".set-main").focus({ preventScroll: true });
}

async function loadSettings() {
  [settings, contactRequests] = await Promise.all([api("/api/integrations"), api("/api/contact/requests").catch(() => null)]);
  health = null; // something may have changed: check again
}

// Requests shows only on a copy whose welcome page takes them (or that still keeps some).
function shownSections() {
  return SECTIONS.filter(([key]) => key !== "requests" || contactRequests?.offered || contactRequests?.requests.length);
}

function settingsFrame(content) {
  return el("div", { class: "set-page" },
    el("header", { class: "set-top" },
      el("button", { type: "button", class: "btn ghost", onclick: closeSettings }, icon("arrowLeft"), "Inbox"),
      el("h1", { text: "Settings" })),
    el("div", { class: "set-body" },
      el("nav", { class: "set-nav", "aria-label": "Settings" }, shownSections().map(([key, text, iconName]) => el("button", {
        type: "button", class: key === section ? "set-nav-item active" : "set-nav-item", "aria-current": key === section ? "page" : null,
        onclick: () => openSettings(key),
      }, icon(iconName), text))),
      el("div", { class: "set-main", tabindex: "-1" }, content)));
}

function renderSettings() {
  if (!settingsOpen() || !settings) return;
  const scroll = $("settings").querySelector(".set-main")?.scrollTop || 0;
  const body = { mailboxes: mailboxesSection, ai: aiSection, labels: labelsSection, alerts: alertsSection, team: teamSection, requests: requestsSection }[section]();
  $("settings").replaceChildren(settingsFrame([
    settings.error ? el("p", { class: "note warn" }, icon("warning"), el("span", { text: settings.error })) : null,
    NO_HEALTH.includes(section) ? null : el("div", { class: "health-slot" }, healthLine()),
    body,
  ]));
  $("settings").querySelector(".set-main").scrollTop = scroll;
  if (!NO_HEALTH.includes(section) && !health && !healthRunning) runHealth();
}

async function reload(message) {
  await loadSettings();
  renderSettings();
  if (message) toast(message);
}

// --- health: one line that says whether everything works ---------------------------

// Only the health line is redrawn when the check ends, so nothing typed in a form below is lost.
function drawHealth() {
  $("settings").querySelector(".health-slot")?.replaceChildren(healthLine());
}

async function runHealth() {
  healthRunning = true;
  health = null;
  drawHealth();
  try {
    health = await api("/api/integrations/status");
  } catch (error) {
    health = { checks: [{ area: "MailFlow", state: "fail", title: "Status check", detail: error.message, fix: null }], at: null };
  } finally {
    healthRunning = false;
    drawHealth();
  }
}

function healthLine() {
  if (!health) {
    return el("div", { class: "health running", role: "status" }, el("span", { class: "spinner", "aria-hidden": "true" }),
      el("span", { class: "health-words" }, el("b", { text: "Checking every connection…" })));
  }
  const { checks, at } = health;
  const bad = checks.filter((c) => c.state === "fail");
  const look = checks.filter((c) => c.state === "warn");
  const worst = bad.length ? "fail" : look.length ? "warn" : "ok";
  const first = bad[0] || look[0];
  // Collectors the watchdog switched off and on in the last day: worth a word even when all is well.
  const restarted = checks.filter((c) => c.title === "Restarted").map((c) => c.mailbox);
  const headline = worst === "ok"
    ? `Everything is connected${restarted.length ? ` · MailFlow restarted ${restarted.join(", ")} after a dropped connection` : ""}`
    : `${bad.length + look.length} ${bad.length + look.length === 1 ? "thing needs" : "things need"} a look: ${first.area} · ${first.title}`;
  const details = el("button", {
    type: "button", class: "btn small ghost", "aria-expanded": String(healthOpen),
    onclick: () => { healthOpen = !healthOpen; drawHealth(); },
  }, healthOpen ? "Hide details" : "Details", icon(healthOpen ? "chevronUp" : "chevronDown"));
  return el("section", { class: `health ${worst}`, "aria-label": "Health" },
    el("div", { class: "health-row", role: "status" },
      el("span", { class: "check-icon", "aria-hidden": "true" }, icon(CHECK_STATES[worst][0])),
      el("span", { class: "health-words" }, el("b", { text: headline }),
        at ? el("span", { class: "muted", text: `Checked ${showTime(at, fullTime)}` }) : null),
      first?.fix ? el("button", { type: "button", class: "btn small", onclick: () => fixCheck(first) }, "Fix") : null,
      el("button", { type: "button", class: "btn small ghost", onclick: runHealth }, icon("refresh"), "Check again"),
      details),
    healthOpen ? healthDetails(checks) : null);
}

function healthDetails(checks) {
  const areas = [...new Set(checks.map((c) => c.area))];
  return el("div", { class: "health-details" }, areas.map((area) => el("section", { class: "check-group", "aria-label": area },
    el("h4", { text: area }),
    el("ul", { class: "checks" }, checks.filter((c) => c.area === area).map((c) => el("li", { class: `check ${c.state}` },
      el("span", { class: "check-icon", title: CHECK_STATES[c.state][1] }, icon(CHECK_STATES[c.state][0])),
      el("span", { class: "check-words" },
        el("b", {}, c.title, el("span", { class: "sr-only", text: `: ${CHECK_STATES[c.state][1]}` })),
        el("span", { class: "muted", text: c.detail })),
      c.fix && c.state !== "ok" ? el("button", { type: "button", class: "btn small", onclick: () => fixCheck(c) }, c.state === "info" ? "Set up" : "Fix") : null))))));
}

// A check's Fix: the section where it is put right, or that mailbox's sign-in or replies form.
function fixCheck(check) {
  panel = check.fix === "signin" || check.fix === "replies" ? { kind: check.fix, label: check.mailbox } : null;
  const to = check.fix === "signin" || check.fix === "replies" ? "mailboxes" : check.fix;
  if (to === section) renderSettings();
  else openSettings(to);
  requestAnimationFrame(() => $("settings").querySelector(".set-panel")?.scrollIntoView({ block: "nearest" }));
}

// --- mailboxes ----------------------------------------------------------------------

function mailboxesSection() {
  const boxes = settings.mailboxes;
  return [
    sectionHead("Mailboxes", "Each mailbox is checked about every minute; new emails are sorted and land in the queue.",
      el("button", { type: "button", class: "btn primary", onclick: () => { panel = { kind: "add" }; renderSettings(); } }, icon("plus"), "Add mailbox")),
    panel ? mailboxPanel(boxes) : null,
    boxes.length ? el("ul", { class: "set-list" }, boxes.map(mailboxRow))
      : el("div", { class: "set-empty" }, el("b", { text: "No mailboxes yet" }), el("p", { class: "muted", text: "Add the first one: it takes a minute." })),
  ];
}

function mailboxPanel(boxes) {
  if (panel.kind === "add") return addMailbox();
  const box = boxes.find((b) => b.label === panel.label);
  if (!box) return null;
  return panel.kind === "signin" ? signInForm(box) : repliesForm(box);
}

function mailboxRow(box) {
  const signedIn = box.account ? SIGN_IN[box.kind] : null;  // made by MailFlow's Connect; a collector imported by hand has no account
  const replies = signedIn ? `Replies through ${signedIn[1]}` : box.smtp ? `Replies from ${box.smtp.from_address}`
    : box.replies === "gmail" ? "Replies through Gmail (n8n)" : "Replies off";
  const state = !box.workflow_id || box.stopped ? ["off", "Not collecting"] : box.active ? ["on", "Collecting"] : ["off", "Paused"];
  const seen = box.last_email ? `Last email ${showTime(box.last_email, fullTime)}`
    : settings.emails_known ? "No email in 30 days" : "Last email not known right now";
  const restarted = box.restarted_at ? `Restarted ${showTime(box.restarted_at, clockTime)} after its connection dropped` : null;
  const open = (kind) => () => { panel = { kind, label: box.label }; renderSettings(); };
  return el("li", { class: "set-row" },
    el("span", { class: `dot ${colourOf(box.label)}`, "aria-hidden": "true" }),
    el("span", { class: "set-row-main" },
      el("b", { class: "mailbox-name", text: box.label }),
      el("span", { class: "muted", text: [signedIn ? signedInAs(box) : box.imap?.user, seen, restarted].filter(Boolean).join(" · ") })),
    el("span", { class: `chip ${state[0]}`, text: state[1], title: box.stopped ? `n8n cannot start it: ${box.stopped}` : null }),
    el("span", { class: "set-row-meta muted", text: replies }),
    el("span", { class: "row-actions" },
      box.workflow_id ? expectSelect(box) : null,
      box.workflow_id ? el("button", {
        type: "button", class: "btn small",
        onclick: () => mailboxAction(`/api/integrations/mailboxes/${encodeURIComponent(box.label)}/${box.active ? "pause" : "resume"}`, "POST",
          box.active ? `${box.label} is paused: no new emails are collected.` : `${box.label} collects again.`),
      }, box.active ? "Pause" : "Resume") : null,
      box.workflow_id && signedIn && settings.connect?.[signedIn[0]] ? el("button", {
        type: "button", class: "btn small", title: `Sign in again as ${box.account}`, onclick: () => startConnect(signedIn[0], box.label, 0, true),
      }, "Reconnect") : null,
      box.workflow_id && !signedIn ? el("button", { type: "button", class: "btn small", onclick: open("signin") }, "Sign-in") : null,
      signedIn ? null : el("button", { type: "button", class: "btn small", onclick: open("replies") }, "Replies"),
      box.managed ? el("button", {
        type: "button", class: "btn small danger",
        onclick: () => {
          if (confirm(`Remove ${box.label}? MailFlow stops collecting from it; emails already in the queue stay.`)) {
            mailboxAction(`/api/integrations/mailboxes/${encodeURIComponent(box.label)}`, "DELETE", `${box.label} removed.`);
          }
        },
      }, "Remove") : null));
}

// How often an email is expected: quieter for longer and the health line warns (for a signed-in mailbox: press Reconnect).
function expectSelect(box) {
  const hours = EXPECT_HOURS.includes(box.expect_hours) ? EXPECT_HOURS : [...EXPECT_HOURS, box.expect_hours].sort((a, b) => a - b);
  const choice = select("expect", hours.map((h) => [String(h), h % 24 ? `Mail every ${h} h` : `Mail every ${h / 24 === 1 ? "day" : `${h / 24} days`}`]), String(box.expect_hours));
  choice.className = "btn small expect";
  choice.setAttribute("aria-label", `Warn when no email comes into ${box.label} for this long`);
  choice.title = "Warn when no email comes in for this long";
  choice.addEventListener("change", async () => {
    try {
      await api(`/api/integrations/mailboxes/${encodeURIComponent(box.label)}/expect`, { method: "PUT", body: { hours: Number(choice.value) } });
      box.expect_hours = Number(choice.value);
      toast(`MailFlow warns when ${box.label} is quiet for longer than that.`);
      runHealth();
    } catch (error) {
      choice.value = String(box.expect_hours);
      toast(error.message, true);
    }
  });
  return choice;
}

async function mailboxAction(path, method, message) {
  try {
    await api(path, { method });
    await reload(message);
  } catch (error) {
    toast(error.message, true);
  }
}

function panelCard(title, text, ...content) {
  return el("section", { class: "set-panel", "aria-label": title },
    el("div", { class: "set-panel-head" },
      el("div", {}, el("h3", { text: title }), text ? el("p", { class: "muted", text }) : null),
      el("button", { type: "button", class: "icon-btn", "aria-label": "Close", title: "Close", onclick: () => { panel = null; renderSettings(); } }, icon("x"))),
    content);
}

// Add a mailbox: pick the provider, then the address and password; replies use the same sign-in.
function addMailbox() {
  if (!panel.preset) {
    return panelCard("Add a mailbox", "Where is the mailbox?",
      el("div", { class: "tiles" }, Object.entries(MAILBOX_PRESETS).map(([key, p]) => el("button", {
        type: "button", class: "tile", onclick: () => { panel = { kind: "add", preset: key }; renderSettings(); },
      }, el("b", { text: p.short }), el("span", { class: "muted", text: p.label })))),
      connectForm());
  }
  const p = MAILBOX_PRESETS[panel.preset];
  const user = el("input", { name: "user", type: "email", required: true, autocomplete: "off", placeholder: "support@example.com" });
  const label = el("input", { name: "label", required: true, maxlength: "32", placeholder: "support@" });
  let labelTouched = false;
  label.addEventListener("input", () => { labelTouched = true; });
  user.addEventListener("input", () => {
    if (!labelTouched) label.value = user.value.includes("@") ? `${user.value.split("@")[0].toLowerCase()}@` : "";
  });
  const replies = el("input", { type: "checkbox", name: "replies", checked: settings.secret_key });
  const connect = el("button", { type: "submit", class: "btn primary" }, "Connect");
  const progress = el("ol", { class: "steps-done", hidden: true });
  const instead = settings.connect?.[PRESET_SIGN_IN[panel.preset]] ? PRESET_SIGN_IN[panel.preset] : null;
  const form = el("form", { class: "set-form", novalidate: true },
    instead ? el("p", { class: "note" }, icon("info"), el("span", {},
      `No ${p.password.toLowerCase()} needed: sign in with ${instead === "google" ? "Google" : "Microsoft"} instead. `,
      el("button", { type: "button", class: "btn small", onclick: () => { panel = { kind: "add" }; renderSettings(); focusConnect(); } },
        instead === "google" ? "Connect Google" : "Connect Microsoft 365"))) : null,
    el("div", { class: "grid" },
      field("Email address", user),
      field(p.password, el("input", { name: "password", type: "password", required: true, autocomplete: "new-password" })),
      field("Name in MailFlow", label, "Shown on every email from it")),
    el("label", { class: "check" }, replies, settings.secret_key
      ? "Send replies from this address too (same sign-in)"
      : "Send replies from this address too (needs MAILFLOW_SECRET_KEY on the server; the next deploy makes one)"),
    p.help[0] ? el("p", { class: "muted small" }, p.help[0], " ", p.help[1] ? el("a", { href: p.help[1], target: "_blank", rel: "noopener" }, "Open") : null) : null,
    el("details", { class: "advanced", open: panel.preset === "other" ? true : null },
      el("summary", { text: "Advanced: servers and what to collect" }),
      el("div", { class: "grid" },
        field("IMAP server", el("input", { name: "host", required: true, value: p.imap[0], placeholder: "imap.example.com" })),
        field("IMAP port", el("input", { name: "port", type: "number", min: "1", max: "65535", value: String(p.imap[1]) })),
        field("SMTP server", el("input", { name: "smtp_host", value: p.smtp[0], placeholder: "smtp.example.com" })),
        field("SMTP port", el("input", { name: "smtp_port", type: "number", min: "1", max: "65535", value: String(p.smtp[1]) })),
        field("SMTP security", select("security", [["ssl", "SSL/TLS (usually 465)"], ["starttls", "STARTTLS (usually 587)"]], p.smtp[2])),
        field("Name on replies", el("input", { name: "from_name", maxlength: "100", placeholder: "Support team" })),
        field("Collect", select("since_days", SINCE, "0"), "Older emails stay out of the queue"))),
    progress,
    errorLine(),
    el("div", { class: "row-buttons" }, connect,
      el("button", { type: "button", class: "btn ghost", onclick: () => { panel = { kind: "add" }; renderSettings(); } }, "Another provider")));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const step = (text) => {
      progress.hidden = false;
      const item = el("li", {}, icon("check"), text);
      progress.append(item);
      return item;
    };
    progress.replaceChildren();
    attempt(form, connect, "Connecting…", async () => {
      const box = await api("/api/integrations/mailboxes", {
        method: "POST",
        body: {
          host: form.host.value, port: Number(form.port.value), user: form.user.value, password: form.password.value,
          label: form.label.value, since_days: Number(form.since_days.value),
        },
      });
      step(`Signed in and collecting into ${box.label}`);
      if (!form.replies.checked) return { box, replies: false };
      try {
        await api(`/api/integrations/mailboxes/${encodeURIComponent(box.label)}/smtp`, {
          method: "PUT",
          body: {
            host: form.smtp_host.value, port: Number(form.smtp_port.value), security: form.security.value, user: form.user.value,
            password: form.password.value, from_address: form.user.value, from_name: form.from_name.value,
          },
        });
        step(`Replies leave from ${form.user.value}`);
        return { box, replies: true };
      } catch (error) {
        return { box, replies: false, repliesError: error.message };
      }
    }, async (result) => {
      panel = result.repliesError ? { kind: "replies", label: result.box.label } : null;
      await reload(result.repliesError
        ? `${result.box.label} is connected, but replies are not: ${result.repliesError}`
        : `${result.box.label} is connected. New emails appear within a few minutes.`);
    });
  });
  return panelCard(`Add a mailbox · ${p.short}`, "MailFlow signs in first, so a wrong password shows here, not days later.", form);
}

function presetOf(host) {
  return Object.keys(MAILBOX_PRESETS).find((key) => MAILBOX_PRESETS[key].imap[0] === host) || "other";
}

// Who a signed-in mailbox signs in as: its own account, or a member of the shared mailbox it collects.
function signedInAs(box) {
  return box.shared ? `Shared mailbox ${box.shared}, signed in as ${box.account}` : `Signed in as ${box.account}`;
}

// Connect by signing in: the browser goes to Google or Microsoft, and the server's answer page brings
// it back to Settings → Mailboxes. Nothing is changed until the mailbox's own account signed in.
function startConnect(provider, label, since, reconnect = false, shared = "") {
  const query = new URLSearchParams({ provider, label, since: String(since) });
  if (reconnect) query.set("reconnect", "1");
  if (shared) query.set("shared", shared);
  location.assign(`/auth/mailbox/start?${query}`);
}

function focusConnect() {
  requestAnimationFrame(() => $("settings").querySelector(".connect-form input[name=label]")?.focus());
}

function connectForm() {
  const connect = settings.connect || {};
  const providers = [["google", "Connect Google"], ["microsoft", "Connect Microsoft 365"]].filter(([key]) => connect[key]);
  if (!providers.length) return null;
  const label = el("input", { name: "label", required: true, maxlength: "32", placeholder: "support@" });
  // A Microsoft 365 shared mailbox has no sign-in of its own: a member with access signs in for it.
  const shared = connect.microsoft
    ? el("input", { name: "shared", type: "email", maxlength: "254", placeholder: "help@contoso.com", autocomplete: "off" })
    : null;
  const copy = el("button", {
    type: "button", class: "btn small",
    onclick: async () => {
      try {
        await navigator.clipboard.writeText(connect.redirect_uri);
        toast("Redirect URI copied.");
      } catch {
        toast("Copy it by hand: the browser did not allow copying.", true);
      }
    },
  }, "Copy");
  const form = el("form", { class: "set-form connect-form", novalidate: true, "aria-label": "Connect by signing in" },
    el("h4", { text: "Or sign in as the mailbox" }),
    el("p", { class: "muted small", text: "No password is kept: you sign in with the mailbox's own account, and n8n keeps that sign-in. Replies go out through it too." }),
    el("div", { class: "grid" },
      field("Name in MailFlow", label, "Shown on every email from it"),
      field("Collect", select("since_days", SINCE, "0"), "Older emails stay out of the queue"),
      shared ? field("Shared mailbox (Microsoft 365, optional)", shared, "Its address; sign in as a member with access to it") : null),
    errorLine(),
    el("div", { class: "row-buttons" }, providers.map(([key, text]) => el("button", { type: "submit", class: "btn primary", value: key }, text))),
    el("div", { class: "redirect-uri" },
      el("span", { class: "muted small", text: "Redirect URI to register in the Google and Microsoft app:" }),
      el("code", { text: connect.redirect_uri }), copy));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const box = form.querySelector(".error");
    const provider = event.submitter?.value || providers[0][0];
    const sharedAddress = shared ? shared.value.trim() : "";
    const problem = !label.value.trim() ? [label, "Enter the mailbox's name in MailFlow first."]
      : sharedAddress && provider !== "microsoft" ? [shared, "A shared mailbox is connected through Microsoft 365. A Google Group cannot be connected by signing in."]
      : null;
    if (problem) {
      box.textContent = problem[1];
      box.hidden = false;
      problem[0].focus();
      return;
    }
    startConnect(provider, label.value, form.since_days.value, false, sharedAddress);
  });
  return form;
}

// A mailbox connected by signing in has no password here: it signs in again as the same account.
function reconnectPanel(box) {
  const [provider, name] = SIGN_IN[box.kind];
  return panelCard(`Sign-in for ${box.label}`, `${signedInAs(box)}, with ${name}.`,
    settings.connect?.[provider]
      ? el("div", { class: "set-form" },
        el("p", { class: "muted small", text: `After a password change, or when ${name} stopped the access, sign in again as ${box.account}.` }),
        el("div", { class: "row-buttons" },
          el("button", { type: "button", class: "btn primary", onclick: () => startConnect(provider, box.label, 0, true) }, "Reconnect")))
      : el("p", { class: "note warn" }, icon("warning"), el("span", {
        text: `${name} sign-in is not set up on the server any more (its client id and secret are missing from the .env), so this mailbox cannot be reconnected.`,
      })));
}

// A new sign-in for a mailbox already collecting: a changed password, server or account.
function signInForm(box) {
  if (SIGN_IN[box.kind]) return reconnectPanel(box);
  // A mailbox set up in n8n by hand has no known server: the provider picked here fills it in.
  const known = box.imap ? presetOf(box.imap.host) : "gmail";
  const p = MAILBOX_PRESETS[known];
  const host = el("input", { name: "host", required: true, value: box.imap?.host || p.imap[0], placeholder: "imap.example.com" });
  const port = el("input", { name: "port", type: "number", min: "1", max: "65535", value: String(box.imap?.port || p.imap[1]) });
  const provider = select("preset", Object.entries(MAILBOX_PRESETS).map(([key, preset]) => [key, preset.label]), known);
  provider.addEventListener("change", () => { [host.value, port.value] = MAILBOX_PRESETS[provider.value].imap.map(String); });
  const save = el("button", { type: "submit", class: "btn primary" }, "Test and save");
  const form = el("form", { class: "set-form", novalidate: true },
    el("div", { class: "grid" },
      box.imap ? null : field("Provider", provider),
      field("Email address (sign-in)", el("input", { name: "user", type: "email", required: true, autocomplete: "off", value: box.imap?.user || "" })),
      field(p.password, el("input", { name: "password", type: "password", required: true, autocomplete: "new-password" })),
      field("IMAP server", host),
      field("Port", port)),
    errorLine(),
    el("div", { class: "row-buttons" }, save));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    attempt(form, save, "Testing…",
      () => api(`/api/integrations/mailboxes/${encodeURIComponent(box.label)}/imap`, {
        method: "PUT", body: { host: form.host.value, port: Number(form.port.value), user: form.user.value, password: form.password.value },
      }),
      async () => {
        panel = null;
        await reload(`${box.label} signs in with the new settings.`);
      });
  });
  return panelCard(`Sign-in for ${box.label}`, box.imap
    ? "Change the password, server or account. It is tested before it replaces the old sign-in."
    : "This mailbox was set up in n8n by hand, so MailFlow does not know its server. Enter it; it is tested before it replaces the old sign-in.", form);
}

function repliesForm(box) {
  const saved = box.smtp;
  const p = MAILBOX_PRESETS[box.imap ? presetOf(box.imap.host) : "other"];
  const value = (key, fallback) => (saved ? String(saved[key] ?? "") : fallback);
  const save = el("button", { type: "submit", class: "btn primary" }, "Test and save");
  const form = el("form", { class: "set-form", novalidate: true },
    settings.secret_key ? null : el("p", { class: "note warn" }, icon("warning"), el("span", {
      text: "The server has no MAILFLOW_SECRET_KEY, so it cannot keep an SMTP password. The next deploy makes one.",
    })),
    el("div", { class: "grid" },
      field("From address", el("input", { name: "from_address", type: "email", required: true, value: value("from_address", box.imap?.user || "") })),
      field("Name on replies", el("input", { name: "from_name", maxlength: "100", value: value("from_name", ""), placeholder: "Support team" })),
      field("Sign-in", el("input", { name: "user", required: true, autocomplete: "off", value: value("user", box.imap?.user || "") })),
      field("Password", el("input", { name: "password", type: "password", autocomplete: "new-password", placeholder: saved ? "Unchanged" : "", required: !saved }),
        saved ? null : "Often the same as for collecting"),
      field("SMTP server", el("input", { name: "host", required: true, value: value("host", p.smtp[0]), placeholder: "smtp.example.com" })),
      field("Port", el("input", { name: "port", type: "number", min: "1", max: "65535", value: value("port", String(p.smtp[1])) })),
      field("Security", select("security", [["ssl", "SSL/TLS (usually 465)"], ["starttls", "STARTTLS (usually 587)"]], value("security", p.smtp[2])))),
    errorLine(),
    el("div", { class: "row-buttons" }, save,
      saved ? el("button", {
        type: "button", class: "btn danger",
        onclick: () => {
          panel = null;
          mailboxAction(`/api/integrations/mailboxes/${encodeURIComponent(box.label)}/smtp`, "DELETE", `Replies from ${box.label} over SMTP are off.`);
        },
      }, "Turn off") : null));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    attempt(form, save, "Testing…",
      () => api(`/api/integrations/mailboxes/${encodeURIComponent(box.label)}/smtp`, {
        method: "PUT",
        body: {
          host: form.host.value, port: Number(form.port.value), security: form.security.value, user: form.user.value,
          password: form.password.value, from_address: form.from_address.value, from_name: form.from_name.value,
        },
      }),
      async () => {
        panel = null;
        await reload(`Replies from ${box.label} now go out over SMTP.`);
      });
  });
  return panelCard(`Replies from ${box.label}`, box.replies === "gmail" && !saved
    ? "This mailbox replies through n8n's Gmail workflow. Set up SMTP to send from the app instead."
    : "Replies leave in the same conversation, from the address below.", form);
}

// --- the AI model: a provider, a key, a model from a searchable list ---------------------

function aiSection() {
  const now = settings.ai;
  const providers = settings.providers;
  if (!aiProvider || !(aiProvider in providers)) aiProvider = now?.provider in providers ? now.provider : Object.keys(providers)[0];
  const current = providers[now?.provider];
  return [
    sectionHead("AI model", "The model that reads each new email and sets its topic, urgency, whether it needs a reply, a summary and the next step."),
    el("div", { class: "set-current" },
      el("span", { class: "muted", text: "Sorting with" }),
      el("b", { text: now?.provider ? `${current?.label || "another model"} · ${now.model}` : "no model (Sort with AI has none attached)" }),
      current ? el("span", { class: current.kind === "local" ? "chip on" : "chip", text: current.kind === "local" ? "Emails stay on your server" : `Emails go to ${current.label}` }) : null),
    el("div", { class: "provider-grid", role: "radiogroup", "aria-label": "Provider" }, Object.entries(providers).map(([key, p]) => {
      const saved = (settings.credentials[p.credential_type] || []).length;
      return el("button", {
        type: "button", role: "radio", "aria-checked": String(key === aiProvider), class: key === aiProvider ? "provider active" : "provider",
        onclick: () => pickProvider(key),
      },
        el("span", { class: "provider-top" }, el("b", { text: p.label }),
          key === now?.provider ? el("span", { class: "chip on", text: "In use" }) : saved ? el("span", { class: "chip", text: "Key saved" }) : null),
        el("span", { class: "muted", text: p.blurb }),
        el("span", { class: "provider-tag", text: KIND_TAG[p.kind] || "" }));
    })),
    aiSetup(providers[aiProvider]),
  ];
}

function pickProvider(key) {
  aiProvider = key;
  aiModel = key === settings.ai?.provider ? settings.ai.model : settings.providers[key].model;
  aiQuery = "";
  aiModels = catalogue.get(key) || null;
  renderSettings();
}

const loadingCatalogue = new Set();
async function loadCatalogue(key) {
  if (loadingCatalogue.has(key)) return;
  loadingCatalogue.add(key);
  try {
    const { models } = await api(`/api/integrations/ai/catalog?provider=${encodeURIComponent(key)}`);
    catalogue.set(key, models);
  } catch {
    catalogue.set(key, []); // no list: the model name can still be typed
  } finally {
    loadingCatalogue.delete(key);
  }
  if (aiProvider === key) {
    aiModels = catalogue.get(key);
    redrawModels?.(); // just the list: a key being typed above stays
  }
}

function money(value) {
  if (value === null || value === undefined) return "";
  return value === 0 ? "free" : `$${value.toFixed(value < 10 ? 2 : 0)}`;
}

function contextSize(tokens) {
  if (!tokens) return "";
  return tokens >= 1_000_000 ? `${(tokens / 1_000_000).toFixed(tokens % 1_000_000 ? 1 : 0)}M` : `${Math.round(tokens / 1000)}K`;
}

function aiSetup(p) {
  if (!aiModel) aiModel = aiProvider === settings.ai?.provider ? settings.ai.model : p.model;
  if (aiModels === null) {
    if (catalogue.has(aiProvider)) aiModels = catalogue.get(aiProvider);
    else loadCatalogue(aiProvider);
  }
  const saved = (settings.credentials[p.credential_type] || []).map((c) => [c.id, c.name]);
  const save = el("button", { type: "submit", class: "btn primary" }, `Use ${aiModel || "this model"}`);
  const form = el("form", { class: "set-form", novalidate: true });
  const keyRow = [];
  if (p.needs_key) {
    const choice = select("credential", [...saved, [NEW_KEY, "Paste a new key…"]], saved.length ? saved[0][0] : NEW_KEY);
    const key = el("input", { name: "api_key", type: "password", autocomplete: "off", placeholder: "Paste the API key" });
    const check = el("button", { type: "button", class: "btn" }, "Check key");
    const keyField = field("New key", key);
    const toggle = () => { keyField.hidden = choice.value !== NEW_KEY; check.hidden = choice.value !== NEW_KEY; };
    choice.addEventListener("change", toggle);
    check.addEventListener("click", () => attempt(form, check, "Checking…",
      () => api("/api/integrations/ai/check", { method: "POST", body: { provider: aiProvider, api_key: form.api_key.value } }),
      (result, box) => {
        if (result.models.length) {
          aiModels = result.models;
          catalogue.set(aiProvider, result.models);
          drawModels();
        }
        said(box, `The key works${result.models.length ? `: ${result.models.length} models to choose from` : ""}.`);
      }));
    keyRow.push(el("div", { class: "grid" }, field("Key", choice), keyField),
      el("div", { class: "row-buttons key-buttons" }, check,
        p.key_url ? el("a", { class: "btn ghost", href: p.key_url, target: "_blank", rel: "noopener" }, `Get a ${p.label} key`, icon("externalLink")) : null));
    queueMicrotask(toggle);
  } else if (!saved.length) {
    keyRow.push(el("p", { class: "note warn" }, icon("warning"),
      el("span", { text: "n8n has no connection to Ollama yet: add an Ollama credential in n8n, then come back here." })));
    save.disabled = true;
  } else {
    keyRow.push(field("Server", select("credential", saved, saved[0][0])));
  }

  // The model: picked from the list, or typed (any id the provider knows).
  const typed = el("input", { name: "model", required: true, autocomplete: "off", value: aiModel, "aria-label": "Model id" });
  typed.addEventListener("input", () => { aiModel = typed.value.trim(); save.textContent = `Use ${aiModel || "this model"}`; drawModels(); });
  const search = el("input", { type: "search", placeholder: "Search models", value: aiQuery, "aria-label": "Search models" });
  const list = el("div", { class: "model-list", role: "listbox", "aria-label": "Models" });
  redrawModels = drawModels;
  function drawModels() {
    if (aiModels === null) {
      list.replaceChildren(el("p", { class: "muted small model-note", text: "Loading the model list…" }));
      return;
    }
    const words = aiQuery.toLowerCase().split(/\s+/).filter(Boolean);
    const shown = aiModels
      .filter((m) => words.every((w) => `${m.name} ${m.id}`.toLowerCase().includes(w)))
      .sort((a, b) => Number(b.recommended) - Number(a.recommended))
      .slice(0, 200);
    list.replaceChildren(...(shown.length ? shown.map((m) => el("button", {
      type: "button", role: "option", "aria-selected": String(m.id === aiModel), class: m.id === aiModel ? "model active" : "model",
      onclick: () => { aiModel = m.id; typed.value = m.id; save.textContent = `Use ${m.id}`; drawModels(); },
    },
      el("span", { class: "model-name" }, el("b", { text: m.name || m.id }), m.recommended ? el("span", { class: "chip on", text: "Recommended" }) : null),
      el("code", { text: m.id }),
      el("span", { class: "model-facts" },
        m.context ? el("span", { text: `${contextSize(m.context)} context` }) : null,
        m.price_in !== null && m.price_in !== undefined ? el("span", { text: `${money(m.price_in)} in · ${money(m.price_out)} out per 1M tokens` }) : null)))
      : [el("p", { class: "muted small model-note", text: aiModels.length ? "No model matches." : "No list for this provider: type the model's name above." })]));
  }
  search.addEventListener("input", () => { aiQuery = search.value; drawModels(); });
  drawModels();

  fill(form, [...keyRow,
    field("Model", typed, p.kind === "local" ? "The name as Ollama knows it, like mistral:latest" : null),
    p.kind === "local" ? null : el("div", { class: "model-browser" }, search, list),
    el("p", { class: "note" }, icon("info"), el("span", {
      text: p.kind === "local"
        ? "Emails are sorted on your own server; nothing leaves it."
        : `Each email's sender, subject and first 4,000 characters go to ${p.label} to be sorted. Check that the team agrees.`,
    })),
    errorLine(),
    el("div", { class: "row-buttons" }, save)]);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const fresh = !form.credential || form.credential.value === NEW_KEY;
    attempt(form, save, "Switching…",
      () => api("/api/integrations/ai", {
        method: "POST",
        body: {
          provider: aiProvider, model: typed.value.trim(),
          credential_id: fresh ? "" : form.credential.value, api_key: fresh && form.api_key ? form.api_key.value : "",
        },
      }),
      () => reload("The next emails are sorted with the new model. Check the first few; you can switch back here at any time."));
  });
  return panelLess(`Set up ${p.label}`, form);
}

function panelLess(title, ...content) {
  return el("section", { class: "set-card", "aria-label": title }, el("h3", { text: title }), content);
}

// --- alerts -----------------------------------------------------------------------

function alertsSection() {
  const now = settings.alerts;
  const saved = (settings.credentials.telegramApi || []).map((c) => [c.id, c.name]);
  const bot = select("credential", [...saved, [NEW_KEY, "A new bot…"]], saved.length ? saved[0][0] : NEW_KEY);
  const token = el("input", { name: "token", type: "password", autocomplete: "off", placeholder: "123456:ABC… from @BotFather" });
  const tokenField = field("Bot token", token);
  const test = el("button", { type: "button", class: "btn" }, "Send a test");
  const save = el("button", { type: "submit", class: "btn primary" }, "Save");
  const toggle = () => { tokenField.hidden = bot.value !== NEW_KEY; test.hidden = bot.value !== NEW_KEY; };
  bot.addEventListener("change", toggle);
  const form = el("form", { class: "set-form", novalidate: true },
    el("div", { class: "grid" },
      field("Chat id", el("input", { name: "chat_id", required: true, value: now?.chat_id || "", placeholder: "7769198902" }),
        "A person's or group's id (groups start with -100), or @channel"),
      field("Bot", bot), tokenField),
    errorLine(),
    el("div", { class: "row-buttons" }, save, test));
  toggle();
  test.addEventListener("click", () => attempt(form, test, "Sending…",
    () => api("/api/integrations/alerts/check", { method: "POST", body: { token: form.token.value, chat_id: form.chat_id.value } }),
    (result, box) => said(box, `${result.bot} sent a test message. Check the chat.`)));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const fresh = bot.value === NEW_KEY;
    attempt(form, save, "Saving…",
      () => api("/api/integrations/alerts", {
        method: "POST",
        body: { chat_id: form.chat_id.value, credential_id: fresh ? "" : bot.value, token: fresh ? form.token.value : "" },
      }),
      () => reload("Alerts go to the new chat from now on."));
  });
  return [
    sectionHead("Alerts", "A High-priority email and any MailFlow error send a Telegram message, so the urgent ones reach a phone."),
    el("div", { class: "set-current" }, el("span", { class: "muted", text: "Now" }),
      el("b", { text: now?.chat_id ? `chat ${now.chat_id}${now.credential ? ` with the bot “${now.credential}”` : ""}` : "no Telegram alerts set up" })),
    panelLess("Where alerts go", form),
  ];
}

// --- labels: what the AI may call each email (sorting.py) ------------------------------------

let labels = null; // {profile, presets} from the server, loaded when Labels is shown
let draft = null; // the profile being edited; every keystroke lands here, so a redraw loses nothing
let presetChoice = null; // the set picked under "Start from a set", kept across redraws

async function loadLabels() {
  try {
    labels = await api("/api/integrations/labels");
    draft = structuredClone(labels.profile);
  } catch (error) {
    toast(error.message, true);
    labels = { profile: null, presets: {} };
  }
  renderSettings();
}

function bound(key, attrs = {}, owner = draft) {
  const tag = attrs.rows ? "textarea" : "input";
  return el(tag, {
    name: key, autocomplete: "off", ...attrs, value: tag === "input" ? owner[key] : null, text: tag === "textarea" ? owner[key] : null,
    oninput: (event) => { owner[key] = event.target.value; },
  });
}

// Which of the "Mail sorted without the AI" choices name a topic or a sender.
const NAME_REFS = { topics: ["notification_topic", "newsletter_topic"], senders: ["automatic_sender"] };

// A renamed topic or sender stays chosen where it was chosen, and the choices list the new name.
function renamed(kind, item, value) {
  for (const key of NAME_REFS[kind]) if (draft[key] === item.name) draft[key] = value;
  item.name = value;
  for (const key of NAME_REFS[kind]) $("settings").querySelector(`select[name="${key}"]`)?.replaceWith(nameSelect(key, kind));
}

function labelRows(kind, rulePlaceholder) {
  const list = draft[kind];
  const move = (i, by) => { [list[i], list[i + by]] = [list[i + by], list[i]]; renderSettings(); };
  return el("ol", { class: "label-list", "aria-label": kind === "topics" ? "Topics" : "Senders" }, list.map((item, i) =>
    el("li", { class: "label-row" },
      el("input", { name: "name", "aria-label": "Name", maxlength: "40", required: true, autocomplete: "off", value: item.name,
        oninput: (event) => renamed(kind, item, event.target.value) }),
      bound("rule", { "aria-label": "When to choose it", placeholder: rulePlaceholder, maxlength: "300" }, item),
      el("span", { class: "label-actions" },
        el("button", { type: "button", class: "icon-btn", "aria-label": "Move up", disabled: i === 0, onclick: () => move(i, -1) }, icon("chevronUp")),
        el("button", { type: "button", class: "icon-btn", "aria-label": "Move down", disabled: i === list.length - 1, onclick: () => move(i, 1) }, icon("chevronDown")),
        el("button", { type: "button", class: "icon-btn", "aria-label": `Remove ${item.name || "this one"}`, onclick: () => { list.splice(i, 1); renderSettings(); } }, icon("x"))))));
}

function addLabel(kind) {
  draft[kind].splice(Math.max(draft[kind].length - 1, 0), 0, { name: "", rule: "" }); // before Other, which stays last
  renderSettings();
  const rows = $("settings").querySelectorAll(`.label-list[aria-label="${kind === "topics" ? "Topics" : "Senders"}"] input[name="name"]`);
  rows[rows.length - 2]?.focus();
}

function nameSelect(key, kind) {
  const names = draft[kind].map((item) => item.name).filter(Boolean);
  const box = select(key, names.map((name) => [name, name]), draft[key]);
  box.addEventListener("change", () => { draft[key] = box.value; });
  if (!names.includes(draft[key])) box.prepend(el("option", { value: draft[key], text: `${draft[key]} (not in the list)`, selected: true }));
  return box;
}

function labelsSection() {
  const head = sectionHead("Labels", "What the AI may call each email, and when it is High, Medium or Low. New emails are sorted with these; emails already sorted keep their labels.");
  if (!labels) {
    loadLabels();
    return [head, el("div", { class: "set-loading" }, el("span", { class: "spinner" }), "Loading labels…")];
  }
  if (!labels.profile) return [head];
  const presets = Object.entries(labels.presets);
  const preset = select("preset", presets.map(([key, p]) => [key, p.name]), presetChoice ?? presets[0]?.[0]);
  preset.addEventListener("change", () => { presetChoice = preset.value; });
  const use = el("button", { type: "button", class: "btn" }, "Use this set");
  use.addEventListener("click", () => {
    const chosen = labels.presets[preset.value];
    if (chosen && confirm(`Replace the labels below with “${chosen.name}”? Nothing changes until you press Save.`)) {
      draft = structuredClone(chosen.profile);
      renderSettings();
    }
  });
  const save = el("button", { type: "submit", class: "btn primary" }, "Save labels");
  const undo = el("button", { type: "button", class: "btn ghost", onclick: () => { draft = structuredClone(labels.profile); renderSettings(); } }, "Undo changes");
  const form = el("form", { class: "set-form labels-form", novalidate: true },
    panelLess("Who the mail is for",
      el("div", { class: "grid three" },
        field("The mail arrives at", bound("who", { maxlength: "80" }), "“You sort emails that arrive at …”"),
        field("Someone who answers", bound("person", { maxlength: "80" }), "“needs a reply when … must answer”"),
        field("The team", bound("team", { maxlength: "80" }), "“what … should do next”"))),
    panelLess("Topics",
      el("p", { class: "muted small", text: "The AI picks exactly one. A short rule says when; keep Other last." }),
      labelRows("topics", "When to choose it"),
      el("button", { type: "button", class: "btn small", onclick: () => addLabel("topics") }, icon("plus"), "Add a topic"),
      field("Extra rule for the AI (optional)", bound("topic_note", { rows: 2, maxlength: "300" }), "Say what is often mixed up, like “Most emails are NOT Registration.”")),
    panelLess("Senders",
      labelRows("senders", "Optional hint, like “not a customer yet”"),
      el("button", { type: "button", class: "btn small", onclick: () => addLabel("senders") }, icon("plus"), "Add a sender")),
    panelLess("Priority",
      field("High: answer today, when…", bound("high", { rows: 2, maxlength: "300" })),
      field("Medium: answer within a day, when…", bound("medium", { rows: 2, maxlength: "300" })),
      field("Low: no rush, or no answer needed, when…", bound("low", { rows: 2, maxlength: "300" }))),
    panelLess("Mail sorted without the AI",
      el("p", { class: "muted small", text: "Newsletters, no-reply senders and the platforms below get these labels and Low, without asking the AI." }),
      el("div", { class: "grid three" },
        field("Notifications", nameSelect("notification_topic", "topics"), "From no-reply addresses and the platforms"),
        field("Newsletters", nameSelect("newsletter_topic", "topics"), "Anything else with “unsubscribe”"),
        field("Sender", nameSelect("automatic_sender", "senders"))),
      field("Platforms", el("input", {
        name: "platforms", autocomplete: "off", value: draft.platforms.join(", "), placeholder: "devpost.com, eventbrite.",
        oninput: (event) => { draft.platforms = event.target.value.split(",").map((p) => p.trim()).filter(Boolean); },
      }), "Parts of an address, separated by commas")),
    errorLine(),
    el("div", { class: "row-buttons" }, save, undo));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    attempt(form, save, "Saving…",
      () => api("/api/integrations/labels", { method: "PUT", body: draft }),
      (result) => {
        labels.profile = result.profile;
        draft = structuredClone(result.profile);
        renderSettings();
        toast("Labels saved. New emails are sorted with them; Process email was backed up first.");
        backgroundRefresh(); // the queue's topic list follows; a failure shows on its sync line
      });
  });
  return [
    head,
    panelLess("Start from a set", el("div", { class: "set-form preset-row" }, preset, use)),
    form,
  ];
}

// --- team ---------------------------------------------------------------------------

let team = null; // the people, loaded when Team is shown
let teamMailboxes = []; // the mailboxes a staff member can be given (/api/users/mailboxes)
let accessOf = null; // the id of the person whose Mailboxes form is open
let accountMail = { mailbox: null, choices: [] }; // the mailbox that sends password reset links (/api/account-mail)

function badge(text, cls = "") {
  return el("span", { class: `chip ${cls}`.trim(), text });
}

function teamSection() {
  if (!team) {
    loadTeam();
    return [sectionHead("Team", "Who can sign in."), el("div", { class: "set-loading" }, el("span", { class: "spinner" }), "Loading people…")];
  }
  const add = el("button", { type: "submit", class: "btn primary" }, "Add person");
  const password = el("input", { name: "password", type: "password", autocomplete: "new-password", minlength: googleSignIn ? null : "12", required: !googleSignIn });
  const form = el("form", { class: "set-form", novalidate: true, "aria-label": "Add a person" },
    el("div", { class: "grid" },
      field("Name", el("input", { name: "name", required: true })),
      field("Email", el("input", { name: "email", type: "email", required: true })),
      field(googleSignIn ? "First password (leave empty: Google sign-in only)" : "First password (12+ characters)", password),
      field("Role", select("role", [["staff", "Staff: works the queue"], ["admin", "Admin: also Settings and the team"]], "staff"))),
    errorLine(),
    el("div", { class: "row-buttons" }, add));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    attempt(form, add, "Adding…",
      () => api("/api/users", {
        method: "POST",
        body: { name: form.name.value, email: form.email.value, password: form.password.value, is_admin: form.role.value === "admin" },
      }),
      async () => {
        const googleOnly = !form.password.value;
        team = null;
        renderSettings();
        toast(googleOnly
          ? "Added. They sign in with Continue with Google, using that email address."
          : "Added. Give them their first password; they can change it after signing in.");
      });
  });
  return [
    sectionHead("Team", "Who can sign in. Staff work the queue; admins also manage Settings and the team."),
    el("ul", { class: "set-list" }, team.flatMap((user) => [personRow(user), user.id === accessOf ? accessForm(user) : null])),
    panelLess("Add a person", form),
    accountMailPanel(),
  ];
}

// "Forgot password?" on the sign-in page: on only with a mailbox picked here to send the links.
function accountMailPanel() {
  const save = el("button", { type: "submit", class: "btn primary" }, "Save");
  const choices = [["", "Nobody: no “Forgot password?” (an admin resets passwords)"], ...accountMail.choices.map((label) => [label, label])];
  const form = el("form", { class: "set-form", novalidate: true, "aria-label": "Send account emails from" },
    field("Send account emails from", select("mailbox", choices, accountMail.mailbox || ""),
      accountMail.choices.length ? "Password reset links leave over this mailbox's SMTP; people then find “Forgot password?” on the sign-in page."
        : "Set up replies over SMTP for a mailbox first (Mailboxes); then it can send password reset links."),
    errorLine(),
    el("div", { class: "row-buttons" }, save));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const mailbox = form.mailbox.value || null;
    attempt(form, save, "Saving…",
      () => api("/api/account-mail", { method: "PUT", body: { mailbox } }),
      async (result, box) => {
        accountMail = result;
        said(box, mailbox ? `Reset links now come from ${mailbox}.` : "“Forgot password?” is off.");
      });
  });
  return panelLess("Password reset by email", form);
}

async function loadTeam() {
  try {
    [team, teamMailboxes, accountMail] = await Promise.all([api("/api/users"), api("/api/users/mailboxes"), api("/api/account-mail")]);
  } catch (error) {
    team = [];
    toast(error.message, true);
  }
  renderSettings();
}

function accessText(user) {
  if (!user.mailboxes) return "All mailboxes";
  return user.mailboxes.length === 1 ? `${user.mailboxes[0]} only` : `${user.mailboxes.length} mailboxes`;
}

// Which mailboxes a staff member sees: all (the default), or only those ticked. Admins see all.
function accessForm(user) {
  const names = [...new Set([...teamMailboxes, ...(user.mailboxes || [])])].sort();
  const scope = (value, text) => el("label", { class: "check" },
    el("input", { type: "radio", name: "scope", value, checked: (value === "all") === !user.mailboxes }), text);
  const save = el("button", { type: "submit", class: "btn primary" }, "Save");
  const choices = el("fieldset", { class: "access-choices", disabled: !user.mailboxes },
    el("legend", { class: "sr-only", text: "Mailboxes" }),
    names.length ? names.map((name) => el("label", { class: "check" },
      el("input", { type: "checkbox", name: "mailbox", value: name, checked: !!user.mailboxes?.includes(name) }),
      el("span", { class: `dot ${colourOf(name)}`, "aria-hidden": "true" }), name))
      : el("p", { class: "muted small", text: "No mailboxes yet." }));
  const form = el("form", { class: "set-form", novalidate: true, "aria-label": `Mailboxes ${user.name} sees` },
    scope("all", "All mailboxes, also ones added later"),
    scope("some", "Only these mailboxes:"),
    choices,
    errorLine(),
    el("div", { class: "row-buttons" }, save,
      el("button", { type: "button", class: "btn", onclick: () => { accessOf = null; renderSettings(); } }, "Cancel")));
  form.addEventListener("change", () => { choices.disabled = form.scope.value === "all"; });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const mailboxes = form.scope.value === "all" ? null : [...form.querySelectorAll("input[name=mailbox]:checked")].map((box) => box.value);
    attempt(form, save, "Saving…",
      () => api(`/api/users/${user.id}/mailboxes`, { method: "PUT", body: { mailboxes } }),
      async () => {
        accessOf = null;
        team = null;
        renderSettings();
        toast(mailboxes ? `${user.name} now sees only ${mailboxes.join(", ")}.` : `${user.name} sees every mailbox.`);
      });
  });
  return el("li", { class: "access-panel" }, form);
}

function personRow(user) {
  const self = user.id === me.id;
  const ways = [
    user.google_only ? null : badge("Password"),
    user.google_linked ? badge("Google", "google") : user.google_only ? badge("Google, not yet used", "google") : null,
  ];
  return el("li", { class: user.active ? "set-row" : "set-row disabled" },
    avatar(user.name, "sm"),
    el("span", { class: "set-row-main" }, el("b", { text: user.name }), el("span", { class: "muted", text: user.email })),
    el("span", { class: "chips" }, badge(user.is_admin ? "Admin" : "Staff", user.is_admin ? "role" : ""), user.active ? null : badge("Disabled", "off"),
      user.two_step ? badge("Two-step") : null),
    el("span", { class: "chips set-row-meta" }, ways),
    el("span", { class: "row-actions" }, self ? el("span", { class: "muted small", text: "That's you" }) : [
      user.is_admin ? null : el("button", {
        type: "button", class: "btn small", title: user.mailboxes ? `Sees ${user.mailboxes.join(", ")}` : "Sees every mailbox",
        "aria-expanded": String(accessOf === user.id), onclick: () => { accessOf = accessOf === user.id ? null : user.id; renderSettings(); },
      }, icon("mail"), accessText(user)),
      el("button", { type: "button", class: "btn small", onclick: () => openReset(user) }, user.google_only ? "Set a password" : "Reset password"),
      el("button", {
        type: "button", class: user.active ? "btn small danger" : "btn small",
        onclick: () => personAction(`/api/users/${user.id}/${user.active ? "disable" : "enable"}`, user.active ? `${user.name} can no longer sign in.` : `${user.name} can sign in again.`),
      }, user.active ? "Disable" : "Enable"),
      user.two_step ? el("button", {
        type: "button", class: "btn small", title: "For someone who lost their phone and recovery codes",
        onclick: () => personAction(`/api/users/${user.id}/two-step/clear`, `${user.name} signs in with the password alone until they set two-step sign-in up again.`),
      }, "Reset two-step") : null,
      el("button", { type: "button", class: "btn small danger", onclick: () => openDelete(user) }, "Delete"),
    ]));
}

async function personAction(path, message) {
  try {
    await api(path, { method: "POST", body: {} });
    team = null;
    renderSettings();
    toast(message);
  } catch (error) {
    toast(error.message, true);
  }
}

let resetting = null;
function openReset(user) {
  resetting = user;
  $("reset-who").textContent = `${user.name} · ${user.email}`;
  $("reset-form").reset();
  openDialog($("reset-dialog"));
}
$("reset-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api(`/api/users/${resetting.id}/reset`, { method: "POST", body: { password: event.target.password.value } });
    $("reset-dialog").close();
    toast(`New password set for ${resetting.name}.`);
    team = null;
    renderSettings();
  } catch (error) {
    formError(event.target, error.message);
  }
});

// Delete an account: the name typed in full first.
let deleting = null;
function openDelete(user) {
  deleting = user;
  $("delete-who").textContent = `${user.name} · ${user.email}`;
  $("delete-form").reset();
  $("delete-form").querySelector("button[type=submit]").disabled = true;
  openDialog($("delete-dialog"));
}
$("delete-form").addEventListener("input", (event) => {
  event.currentTarget.querySelector("button[type=submit]").disabled = event.currentTarget.name.value.trim() !== deleting?.name;
});
$("delete-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    const done = await api(`/api/users/${deleting.id}`, { method: "DELETE", body: { name: event.target.name.value } });
    $("delete-dialog").close();
    toast(`${deleting.name}'s account is deleted.${done.freed ? ` ${done.freed} of their emails went back to the queue.` : ""}`);
    team = null;
    renderSettings();
  } catch (error) {
    formError(event.target, error.message);
  }
});

// --- requests from the welcome page's contact form -------------------------------------

function requestsSection() {
  const list = contactRequests?.requests || [];
  const waiting = list.filter((r) => !r.handled_at).length;
  return [
    sectionHead("Requests", "Sent with the contact form on the welcome page. Answer them by email; each is deleted 180 days after it came in.",
      el("button", { type: "button", class: "btn", onclick: () => reload() }, icon("refresh"), "Refresh")),
    contactRequests ? null : el("p", { class: "note warn" }, icon("warning"), el("span", { text: "The requests could not be read just now." })),
    list.length ? el("p", { class: "muted", text: waiting ? `${waiting} not handled yet.` : "All handled." }) : null,
    list.length ? el("ul", { class: "set-list requests" }, list.map(requestRow))
      : el("div", { class: "set-empty" }, el("b", { text: "No requests yet" }), el("p", { class: "muted", text: "What people send with the form shows here." })),
  ];
}

function requestRow(r) {
  return el("li", { class: r.handled_at ? "request handled" : "request" },
    el("div", { class: "request-head" },
      el("span", { class: "set-row-main" },
        el("b", { text: r.name }),
        el("span", { class: "muted" },
          el("a", { href: `mailto:${encodeURIComponent(r.email)}`, text: r.email }), ` · ${r.team_size} people · ${showTime(r.at * 1000, fullTime)}`)),
      r.handled_at ? el("span", { class: "chip on", text: "Handled" })
        : el("button", { type: "button", class: "btn small", onclick: () => markHandled(r) }, "Mark handled")),
    el("p", { class: "request-message", text: r.message }));
}

async function markHandled(r) {
  try {
    await api(`/api/contact/requests/${r.id}/handled`, { method: "POST" });
    await reload(`${r.name}'s request is marked handled.`);
  } catch (error) {
    toast(error.message, true);
  }
}

// --- wiring -------------------------------------------------------------------------

$("open-settings").addEventListener("click", () => openSettings("mailboxes"));
addEventListener("hashchange", showSettings);
showSettings(); // the address may already ask for #settings (app.js has read the account by now)
