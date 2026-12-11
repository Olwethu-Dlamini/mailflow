"use strict";
// MailFlow page, laid out after Front: the sidebar (Open, Later, Done…), one card with the list and
// the open email (its thread, comments and reply), an app panel and the app icons on the right.
// Every piece of email data goes into the page as text (textContent), never as HTML, so an email
// or a comment cannot inject markup or script.

const VIEW_NAMES = {
  open: "Open", later: "Later", done: "Done", high: "High priority", reply: "Needs reply",
  mentioned: "Mentioned", all: "Everything", drafts: "Drafts",
};
// The buttons above the list, per view (queue.py: the pills a view allows).
const MINE_PILLS = [["all", "All"], ["mine", "Mine"], ["unassigned", "Unassigned"]];
const PILLS = { open: MINE_PILLS, high: MINE_PILLS, reply: MINE_PILLS, later: [["all", "All"], ["snoozed", "Snoozed"], ["waiting", "Waiting"]] };
// Old addresses (before 1.4) still open the list they meant.
const LEGACY_VIEWS = { mine: ["open", "mine"], waiting: ["later", "waiting"] };
// 1–5 on the keyboard
const KEY_VIEWS = ["open", "later", "done", "high", "reply"];
const STATUS_TEXT = { open: "Open", waiting: "Waiting on customer", done: "Done" };
// Where each status may go (E, W, U and the status menu)
const NEXT_STATUS = { open: ["waiting", "done"], waiting: ["done", "open"], done: ["open"] };
// Topics that must stand out wherever they appear.
const TOPIC_CLASS = { "Code of conduct": "alert" };
const SORTED_BY = {
  ai: "Sorted by AI",
  rule: "Sorted by a rule",
  unsorted: "Not sorted: the AI's answer was unusable, so the labels are placeholders",
  person: "Sorted by AI, corrected by a person",
};
const PANELS = [
  ["contact", "Contact", "user"],
  ["ai", "AI", "sparkle"],
  ["activity", "Activity", "history"],
  ["boxes", "Mailboxes", "inbox"],
];
const REFRESH_MS = 60_000;
// The server sends a list PAGE emails at a time (queue.py); a refresh asks for as many as are
// loaded, up to MAX_PAGE, so it keeps the reader's place.
const PAGE = 100;
const MAX_PAGE = 1000;
const MAX_COMMENT = 5000;
// The zone set on the server (MAILFLOW_TIME_ZONE, in the boot data; the script is deferred, so the
// element is already there). Missing, or unknown to this browser: the browser's own zone.
const TIME_ZONE = (() => {
  try {
    const zone = JSON.parse(document.getElementById("boot")?.textContent || "{}").timeZone;
    if (zone) {
      new Intl.DateTimeFormat("en-GB", { timeZone: zone });
      return zone;
    }
  } catch {
    // unreadable boot data, or a zone this browser does not know
  }
  return undefined;
})();
const listTime = new Intl.DateTimeFormat("en-GB", { timeZone: TIME_ZONE, day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
const fullTime = new Intl.DateTimeFormat("en-GB", { timeZone: TIME_ZONE, weekday: "short", day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
const clockTime = new Intl.DateTimeFormat("en-GB", { timeZone: TIME_ZONE, hour: "2-digit", minute: "2-digit" });
const dayKey = new Intl.DateTimeFormat("en-GB", { timeZone: TIME_ZONE, year: "numeric", month: "2-digit", day: "2-digit" });
const shortDay = new Intl.DateTimeFormat("en-GB", { timeZone: TIME_ZONE, day: "numeric", month: "short" });
// Snooze times are picked in the reader's own day (their "tomorrow 9:00"), so they show in it too.
const wakeTime = new Intl.DateTimeFormat("en-GB", { weekday: "short", hour: "2-digit", minute: "2-digit" });
const wakeDay = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

// Line icons, 24×24, drawn with the current text colour (shapes after Lucide, ISC licence).
const ICONS = {
  reply: ["M9 14 4 9l5-5", "M4 9h10.5a5.5 5.5 0 0 1 0 11H11"],
  clock: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M12 7v5l3 2"],
  alarm: ["M12 21a8 8 0 1 0 0-16 8 8 0 0 0 0 16z", "M12 9v4l2 2", "M5 3 2 6", "m22 6-3-3"],
  check: ["M21 11.08V12a9 9 0 1 1-5.34-8.23", "M21 4 12 13.01l-3-3"],
  inbox: ["M22 12h-6l-2 3h-4l-2-3H2", "M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"],
  search: ["M11 3a8 8 0 1 0 0 16 8 8 0 0 0 0-16z", "m21 21-4.3-4.3"],
  sidebar: ["M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z", "M9 3v18"],
  chevronDown: ["m6 9 6 6 6-6"],
  chevronUp: ["m18 15-6-6-6 6"],
  x: ["M18 6 6 18", "m6 6 12 12"],
  users: ["M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2", "M9 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8z", "M22 21v-2a4 4 0 0 0-3-3.87", "M16 3.13a4 4 0 0 1 0 7.75"],
  key: ["M7.5 13a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9z", "m10.7 14.3 9.8-9.8", "m15.5 7.5 3 3", "m18 5 2.5 2.5"],
  shield: ["M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z", "m9 12 2 2 4-4"],
  logout: ["M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4", "m16 17 5-5-5-5", "M21 12H9"],
  refresh: ["M3 12a9 9 0 0 1 15-6.7L21 8", "M21 3v5h-5", "M21 12a9 9 0 0 1-15 6.7L3 16", "M8 16H3v5"],
  warning: ["m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3z", "M12 9v4", "M12 17h.01"],
  filter: ["M3 6h18", "M7 12h10", "M10 18h4"],
  arrowLeft: ["m12 19-7-7 7-7", "M19 12H5"],
  info: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M12 16v-4", "M12 8h.01"],
  help: ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3", "M12 17h.01"],
  keyboard: ["M4 5h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z", "M6 9h.01", "M10 9h.01", "M14 9h.01", "M18 9h.01", "M8 15h8"],
  user: ["M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2", "M12 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8z"],
  userPlus: ["M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2", "M9 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8z", "M19 8v6", "M22 11h-6"],
  pencil: ["M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"],
  settings: ["M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z", "M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"],
  mail: ["M4 5h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z", "m22 7-10 6L2 7"],
  cpu: ["M7 4h10a3 3 0 0 1 3 3v10a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3z", "M9 9h6v6H9z", "M9 1v3", "M15 1v3", "M9 20v3", "M15 20v3", "M20 9h3", "M20 14h3", "M1 9h3", "M1 14h3"],
  bell: ["M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9", "M10.3 21a1.94 1.94 0 0 0 3.4 0"],
  plus: ["M12 5v14", "M5 12h14"],
  tag: ["M12.59 2.59A2 2 0 0 0 11.17 2H4a2 2 0 0 0-2 2v7.17a2 2 0 0 0 .59 1.42l8.7 8.7a2.43 2.43 0 0 0 3.42 0l6.58-6.58a2.43 2.43 0 0 0 0-3.42z", "M7.5 7.5h.01"],
  externalLink: ["M15 3h6v6", "M10 14 21 3", "M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"],
  paperclip: ["m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48"],
  vdots: ["M12 4.5a1 1 0 1 0 0 2 1 1 0 0 0 0-2z", "M12 11a1 1 0 1 0 0 2 1 1 0 0 0 0-2z", "M12 17.5a1 1 0 1 0 0 2 1 1 0 0 0 0-2z"],
  dots: ["M4.5 12a1 1 0 1 0 2 0 1 1 0 0 0-2 0z", "M11 12a1 1 0 1 0 2 0 1 1 0 0 0-2 0z", "M17.5 12a1 1 0 1 0 2 0 1 1 0 0 0-2 0z"],
  star: ["m12 2 3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01z"],
  pin: ["M12 17v5", "M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V17h14v-1.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"],
  layers: ["m12 2 10 5-10 5L2 7z", "m2 17 10 5 10-5", "m2 12 10 5 10-5"],
  sparkle: ["M12 3c.5 4.5 2.5 6.5 7 7-4.5.5-6.5 2.5-7 7-.5-4.5-2.5-6.5-7-7 4.5-.5 6.5-2.5 7-7z"],
  history: ["M3 12a9 9 0 1 0 3-6.7L3 8", "M3 3v5h5", "M12 7v5l4 2"],
  at: ["M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z", "M16 8v5a3 3 0 0 0 6 0v-1a10 10 0 1 0-4 8"],
  message: ["M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"],
  doc: ["M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7z", "M14 2v5h5", "M9 13h6", "M9 17h6"],
  expand: ["M15 3h6v6", "M9 21H3v-6", "M21 3l-7 7", "M3 21l7-7"],
  shrink: ["M4 14h6v6", "M20 10h-6V4", "M14 10l7-7", "M3 21l7-7"],
};
const SVG = "http://www.w3.org/2000/svg";

const $ = (id) => document.getElementById(id);
let me = null;
let inbox = null;

// --- helpers ---------------------------------------------------------------

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  return fill(node, children);
}
// Append `children` as el() does: nested lists flattened; null, undefined and false left out (the
// DOM's own append would write them as the text "null" or "[object HTMLElement]").
function fill(node, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

// Run a page change as a short cross-fade where rows slide into place (View Transitions); as is
// where the browser has none or the reader asked for less motion.
const calm = matchMedia("(prefers-reduced-motion: reduce)");
function smoothly(update) {
  if (!document.startViewTransition || calm.matches || document.hidden) return update();
  document.startViewTransition(update);
}

function icon(name, cls = "icon") {
  const svg = document.createElementNS(SVG, "svg");
  for (const [key, value] of Object.entries({
    class: cls, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": "2",
    "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true",
  })) svg.setAttribute(key, value);
  for (const d of ICONS[name] || []) {
    const path = document.createElementNS(SVG, "path");
    path.setAttribute("d", d);
    svg.append(path);
  }
  return svg;
}

function showTime(value, format) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : format.format(date);
}

// One of six colours, always the same for the same text (a person, a mailbox).
function colourOf(text) {
  let hash = 0;
  for (const c of String(text || "")) hash = (hash * 31 + c.charCodeAt(0)) >>> 0;
  return `c${hash % 6}`;
}

function initials(name) {
  const words = String(name || "?").replace(/[<>"@].*$/, "").split(/[^\p{L}\p{N}]+/u).filter(Boolean);
  return (words.length > 1 ? words[0][0] + words[1][0] : (words[0] || "?").slice(0, 2)).toUpperCase();
}

function avatar(name, size = "") {
  return el("span", { class: `avatar ${colourOf(name)} ${size}`.trim(), "aria-hidden": "true", text: initials(name) });
}

// A sender (or our own reply) in the thread: initials on a square, as Front shows them.
function square(name, ours = false) {
  return el("span", { class: ours ? "square ours" : "square", "aria-hidden": "true", text: initials(name) });
}

class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

async function api(path, { method = "GET", body } = {}) {
  const options = { method, headers: { "X-MailFlow": "1" }, credentials: "same-origin" };
  // Every change carries a body, so it always has a Content-Length: without one, the Cloudflare
  // tunnel forwards the request chunked, and the server refuses chunked requests (411).
  if (body === undefined && method !== "GET") body = {};
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new ApiError(0, "MailFlow could not be reached. Check your connection.");
  }
  if (response.status === 401 && path !== "/api/me/password") {
    location.href = "/login";
    throw new ApiError(401, "Please log in.");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(response.status, data.error || `Error ${response.status}`);
  return data;
}

let toastTimer = null;
// A short message at the bottom; with an action (Undo) it stays a little longer. Undo lives exactly
// as long as its toast: any other toast replaces the offer, and Z then does nothing.
function toast(message, isError = false, action = null) {
  const box = $("toast");
  if (!action) undo = null;
  box.replaceChildren(el("span", { text: message }));
  if (action) {
    box.append(el("button", { type: "button", class: "toast-action", onclick: action[1] }, action[0], el("kbd", { text: "Z" })));
  }
  box.classList.toggle("error", isError);
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidden = true; undo = null; }, isError ? 8000 : action ? 6000 : 3500);
}

// A small menu that opens under its button (Later, ⋮, the filters). One at a time; a click outside
// it or Esc closes it, and focus goes back to the button.
let openPopover = null;
function closePop() {
  if (!openPopover) return;
  const { node, anchor } = openPopover;
  openPopover = null;
  const hadFocus = node.contains(document.activeElement); // before removing it, which drops the focus
  node.remove();
  anchor?.setAttribute("aria-expanded", "false");
  if (hadFocus && anchor?.isConnected) anchor.focus();
}
function popover(anchor, children, cls = "") {
  closePop();
  const node = el("div", { class: `pop ${cls}`.trim(), role: "menu" }, children);
  document.body.append(node);
  const box = anchor.getBoundingClientRect();
  const width = node.offsetWidth;
  node.style.top = `${Math.min(box.bottom + 4, innerHeight - node.offsetHeight - 8)}px`;
  node.style.left = `${Math.max(8, Math.min(box.right - width, innerWidth - width - 8))}px`;
  anchor.setAttribute("aria-expanded", "true");
  openPopover = { node, anchor };
  queueMicrotask(() => node.querySelector("button, input, select")?.focus());
  return node;
}
function popItem(label, hint, onclick) {
  return el("button", { type: "button", class: "pop-item", role: "menuitem", onclick: () => { closePop(); onclick(); } },
    el("span", { text: label }), hint ? el("small", { text: hint }) : null);
}
document.addEventListener("pointerdown", (event) => {
  if (openPopover && !openPopover.node.contains(event.target) && !openPopover.anchor.contains(event.target)) closePop();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && openPopover) {
    event.stopPropagation();
    closePop();
  }
}, true);

// What this browser keeps for the reader: emails opened (unread dots), pinned topics, drafts, and
// the app panel left open. Kept per browser, not per account.
const OPENED_KEPT = 2000;
function stored(key, fallback) {
  try {
    return JSON.parse(localStorage.getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
}
function store(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // full or blocked: the page still works, it just forgets
  }
}
const opened = new Set(stored("mf-opened", []));
function markOpened(id) {
  if (opened.has(id)) return;
  opened.add(id);
  const kept = [...opened].slice(-OPENED_KEPT);
  store("mf-opened", kept);
  $("list").querySelector(`.item[data-id="${CSS.escape(id)}"]`)?.classList.remove("unread");
}
let pins = stored("mf-pins", []);
function togglePin(topic) {
  pins = pins.includes(topic) ? pins.filter((t) => t !== topic) : [...pins, topic];
  store("mf-pins", pins);
  renderSidebar();
}

// Drafts: unsent replies (by email id) and one new message, kept as they are typed.
let drafts = stored("mf-drafts", { replies: {}, message: null });
function saveDrafts() {
  store("mf-drafts", drafts);
  if (inbox) renderSidebar();
  if (state().view === "drafts" && inbox) renderList();
}
function draftCount() {
  return Object.keys(drafts.replies).length + (drafts.message ? 1 : 0);
}
// Each kind of draft has its own timer, so typing in one never cancels the other's save.
let replyDraftTimer = null;
let messageDraftTimer = null;
function keepReplyDraft(email, fields) {
  clearTimeout(replyDraftTimer);
  replyDraftTimer = setTimeout(() => {
    const id = String(email.id);
    if (Object.values(fields).some((value) => value.trim())) {
      drafts.replies[id] = { ...fields, subject: email.subject || "", from: email.from_name || email.from_address || "", at: Date.now() };
    } else delete drafts.replies[id];
    saveDrafts();
  }, 400);
}
function dropReplyDraft(id) {
  clearTimeout(replyDraftTimer);
  delete drafts.replies[String(id)];
  saveDrafts();
}

// --- state in the address bar ----------------------------------------------

function state() {
  const q = new URLSearchParams(location.search);
  let view = q.get("view") || "open";
  let pill = q.get("pill") || "all";
  if (LEGACY_VIEWS[view]) [view, pill] = LEGACY_VIEWS[view];
  if (!VIEW_NAMES[view]) view = "open";
  if (!(PILLS[view] || []).some(([key]) => key === pill)) pill = "all";
  return {
    view,
    pill,
    who: q.get("who") || "",
    mailbox: q.get("mailbox") || "",
    topic: q.get("topic") || "",
    sender: q.get("sender") || "",
    q: q.get("q") || "",
    id: q.get("id") || "",
  };
}

function urlFor(changes) {
  const next = { ...state(), ...changes };
  const q = new URLSearchParams();
  for (const [key, value] of Object.entries(next)) {
    if (value && !(key === "view" && value === "open") && !(key === "pill" && value === "all")) q.set(key, value);
  }
  const query = q.toString();
  return query ? `/?${query}` : "/";
}

// What the page shows now; go() compares against it to do as little as the change needs.
const LIST_KEYS = ["view", "pill", "who", "mailbox", "topic", "sender"];
let shown = null;

// The lists already loaded, by view and filters: switching back to one shows it at once while a
// fresh copy loads. Any status change empties it (it moves emails between views).
const lists = new Map();
const listKey = (s) => LIST_KEYS.map((key) => s[key]).join("\u0000");
// The address of a list: its view and filters, and `extra` (q, after, limit). Drafts live in this
// browser: the page asks for Open then, for the counts and the people.
const listQuery = (s, extra = {}) => {
  const drafting = s.view === "drafts";
  const query = new URLSearchParams({
    view: drafting ? "open" : s.view, pill: drafting ? "all" : s.pill, mailbox: s.mailbox, topic: s.topic, sender: s.sender, ...extra,
  });
  // A person's id, sent only when one is chosen (the server reads "" as a number that is not one).
  if (s.who && !drafting) query.set("who", s.who);
  return query;
};

// Bring the page in line with the address bar. Only a new view or filter asks the server for the
// list again; opening another email or searching works on the list already loaded.
function show() {
  const s = state();
  const before = shown;
  shown = s;
  if (!inbox || !before || LIST_KEYS.some((key) => s[key] !== before[key])) {
    const known = lists.get(listKey(s));
    if (!known) {
      // Not the old view's rows under the new view's name while it loads.
      if (inbox) $("list").replaceChildren(...listSkeleton());
      return render();
    }
    showInbox(known, { remembered: true });
    backgroundRefresh();
    return renderDetail();
  }
  if (s.q !== before.q) {
    renderList();
    searchSoon();
  } else markSelected();
  return renderDetail();
}

// Load the working views for the same filters in the background, so switching to them is instant
// (Done and Everything can be long, so they load when asked for).
function loadOtherViews() {
  const s = state();
  for (const view of ["open", "later", "high", "reply"]) {
    const next = { ...s, view, pill: "all", who: "" };
    const key = listKey(next);
    if (lists.has(key)) continue;
    const seen = statusChanges;
    api(`/api/inbox?${listQuery(next)}`).then((data) => {
      // Changes made since it was asked for may be missing from it: make them again (moving rows
      // is safe to repeat; the counts, the same for every list, come from the list on screen).
      // Its number of matches is left as the server gave it: the server may already have counted
      // the change, and counting it again would be one off.
      if (seen !== statusChanges) {
        for (const change of recentChanges.filter((c) => c.n > seen)) placeRow(key, data, change.now);
        data.counts = { ...inbox.counts };
      }
      if (!lists.has(key)) lists.set(key, data);
    }, () => {});
  }
}

function go(changes) {
  history.pushState(null, "", urlFor(changes));
  closeDrawer();
  closePop();
  return show();
}

window.addEventListener("popstate", () => {
  $("search").value = state().q;
  show();
});

// --- left: views, mailboxes, people, account --------------------------------

function navItem({ label, count, active, hot, lead, onclick, cls = "" }) {
  return el("button", {
    type: "button", class: `nav-item ${cls}${active ? " active" : ""}`.trim(), "aria-current": active ? "page" : null, title: label, onclick,
  },
    lead,
    el("span", { class: "label", text: label }),
    count === undefined || count === null ? null : el("span", { class: hot && count ? "n hot" : "n", text: String(count) }));
}

// The sidebar, as in Front: your work (Open, Mentioned, Later, Done, Drafts, More), Pinned, Views,
// the shared mailboxes, and who holds what.
let moreOpen = false;
function renderSidebar() {
  const s = state();
  const counts = inbox.counts;
  const at = (view, pill = "all", extra = {}) => s.view === view && s.pill === pill && s.who === (extra.who || "")
    && s.topic === (extra.topic || "") && !s.sender;
  const to = (view, pill = "all", extra = {}) => () => go({ view, pill, who: "", topic: "", sender: "", id: "", ...extra });
  const people = (inbox.people || []).map((person) => [person, (inbox.held || {})[String(person.id)] || 0]).filter(([, n]) => n > 0);
  people.sort((a, b) => b[1] - a[1] || a[0].name.localeCompare(b[0].name));
  $("nav").replaceChildren();
  fill($("nav"), [
    el("div", { class: "nav-group" },
      navItem({ label: "Open", count: counts.open, active: at("open") || (s.view === "open" && s.pill === "mine" && !s.topic), lead: icon("inbox"), onclick: to("open") }),
      navItem({ label: "Mentioned", count: counts.mentioned || null, hot: true, active: at("mentioned"), lead: icon("at"), onclick: to("mentioned") }),
      navItem({ label: "Later", count: counts.later, active: s.view === "later", lead: icon("clock"), onclick: to("later") }),
      navItem({ label: "Done", active: s.view === "done", lead: icon("check"), onclick: to("done") }),
      navItem({ label: "Drafts", count: draftCount() || null, active: s.view === "drafts", lead: icon("doc"), onclick: to("drafts") }),
      navItem({ label: moreOpen || s.view === "all" ? "Less" : "More", lead: icon("dots"), cls: "more", onclick: () => { moreOpen = !moreOpen; renderSidebar(); } }),
      moreOpen || s.view === "all" ? navItem({ label: "Everything", count: inbox.total, active: s.view === "all", lead: icon("mail"), onclick: to("all"), cls: "sub" }) : null),
    el("div", { class: "nav-title", text: "Pinned" }),
    el("div", { class: "nav-group" },
      navItem({ label: "High priority", count: counts.high, hot: true, active: s.view === "high", lead: icon("star"), onclick: to("high") }),
      pins.map((topic) => navItem({ label: topic, active: at("open", "all", { topic }), lead: icon("tag"), onclick: to("open", "all", { topic }) }))),
    el("div", { class: "nav-title", text: "Views" }),
    el("div", { class: "nav-group" },
      navItem({ label: "Needs reply", count: counts.reply, active: s.view === "reply", lead: icon("reply"), onclick: to("reply") }),
      navItem({ label: "Unassigned", count: counts.unassigned, active: at("open", "unassigned"), lead: icon("users"), onclick: to("open", "unassigned") })),
    inbox.mailboxes.length ? el("div", { class: "nav-title", text: "Shared" }) : null,
    inbox.mailboxes.length ? el("div", { class: "nav-group" },
      navItem({ label: "All mailboxes", count: inbox.total, active: !s.mailbox, lead: el("span", { class: "team-mark", "aria-hidden": "true", text: "M" }), onclick: () => go({ mailbox: "", id: "" }) }),
      inbox.mailboxes.map(([name, count]) => navItem({
        label: name, count, active: s.mailbox === name, cls: "sub", lead: icon("inbox", `icon box-icon ${colourOf(name)}`),
        // A second click on the chosen mailbox shows every mailbox again.
        onclick: () => go({ mailbox: s.mailbox === name ? "" : name, id: "" }),
      }))) : null,
    people.length ? el("div", { class: "nav-title", text: "Assigned conversations" }) : null,
    people.length ? el("div", { class: "nav-group" },
      people.map(([person, n]) => navItem({
        label: person.id === me.id ? `${person.name} (you)` : person.name, count: n, active: s.view === "open" && s.who === String(person.id),
        lead: avatar(person.name, "xs"), onclick: to("open", "all", { who: String(person.id) }),
      }))) : null,
  ]);
}

let loadedAt = null;
let syncError = "";
function renderSync() {
  const sync = $("sync");
  sync.classList.toggle("stale", Boolean(syncError));
  sync.title = syncError ? `Not refreshed: ${syncError}. Click to try again.` : "Refresh now";
  sync.replaceChildren(
    icon(syncError ? "warning" : "refresh"),
    el("span", { class: "sync-text", text: syncError
      ? `Not refreshed since ${loadedAt ? showTime(loadedAt, clockTime) : "opening"}`
      : inbox?.stale ? "Updating from n8n…" : `Updated ${loadedAt ? showTime(loadedAt, clockTime) : "…"} · last 30 days` }));
}

function renderUser() {
  $("user-btn").replaceChildren(avatar(me.name, "sm"));
  $("user-btn").title = `${me.name} · ${me.email}`;
  $("user-btn").setAttribute("aria-label", `${me.name}: account menu`);
  $("menu-who").replaceChildren(el("b", { text: me.name }), el("span", { text: me.email }));
  $("open-settings").hidden = !me.is_admin;
  $("settings-btn").hidden = !me.is_admin;
  // A Google-only account has no password to change, nor a password sign-in to add a second step to.
  $("open-password").hidden = Boolean(me.google_only);
  $("open-two-step").hidden = Boolean(me.google_only);
  for (const item of document.querySelectorAll("[data-icon]")) item.prepend(icon(item.dataset.icon));
}

function toggleMenu(open = $("user-menu").hidden) {
  $("user-menu").hidden = !open;
  $("user-btn").setAttribute("aria-expanded", String(open));
  if (open) $("user-menu").querySelector("button:not([hidden])").focus();
}
$("user-btn").addEventListener("click", () => toggleMenu());
document.addEventListener("click", (event) => {
  if (!$("user-menu").hidden && !event.target.closest(".side-foot")) toggleMenu(false);
});
$("user-menu").addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    toggleMenu(false);
    $("user-btn").focus();
  }
});
$("help-btn").append(icon("help"));
$("help-btn").addEventListener("click", () => openDialog($("shortcuts-dialog")));
$("settings-btn").append(icon("settings"));
$("settings-btn").addEventListener("click", () => openSettings());

// Collapsed, the sidebar is a column of icons; the choice is remembered on this device. The
// button sits at the top of the list, as in Front.
function setCollapsed(collapsed) {
  document.body.classList.toggle("side-collapsed", collapsed);
  localStorage.setItem("mailflow.sidebar", collapsed ? "collapsed" : "open");
  $("list").querySelector(".collapse-btn")?.replaceWith(collapseButton());
}
function collapseButton() {
  const phone = matchMedia("(max-width: 900px)").matches;
  const collapsed = document.body.classList.contains("side-collapsed");
  const label = phone ? "Views and mailboxes" : collapsed ? "Expand the sidebar" : "Collapse the sidebar";
  return el("button", {
    type: "button", class: "icon-btn collapse-btn", "aria-label": label, title: phone ? label : `${label}  [`,
    onclick: () => (matchMedia("(max-width: 900px)").matches ? openDrawer() : setCollapsed(!document.body.classList.contains("side-collapsed"))),
  }, icon("sidebar"));
}
setCollapsed(localStorage.getItem("mailflow.sidebar") === "collapsed");

// On a phone the sidebar is a drawer.
function openDrawer() {
  document.body.classList.add("drawer-open");
  $("scrim").hidden = false;
}
function closeDrawer() {
  document.body.classList.remove("drawer-open");
  $("scrim").hidden = true;
}
$("scrim").addEventListener("click", closeDrawer);

// --- search ------------------------------------------------------------------

// Searches sender, subject, AI summary and labels. A list loaded whole is searched on the page as
// the reader types; in a longer one the server searches every email of the view (what is loaded
// is searched meanwhile). Typing does not add a history entry for every letter. The box opens from
// the magnifier at the top of the sidebar (or /), as in Front.
$("search-btn").append(icon("search"));
$("search").parentElement.querySelector(".search-icon").replaceWith(icon("search"));
function openSearch() {
  $("search-box").hidden = false;
  $("search").focus();
}
$("search-btn").addEventListener("click", () => {
  if ($("search-box").hidden) openSearch();
  else if (!$("search").value) $("search-box").hidden = true;
  else $("search").focus();
});
$("search").addEventListener("input", () => {
  history.replaceState(null, "", urlFor({ q: $("search").value.trim() }));
  shown = state();
  if (inbox) {
    renderList();
    searchSoon();
  }
});
$("search").addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    $("search").value = "";
    $("search").dispatchEvent(new Event("input"));
    $("search").blur();
    $("search-box").hidden = true;
  }
});

const wordsOf = (q) => q.toLowerCase().split(/\s+/).filter(Boolean);
function matches(item, words) {
  const text = [item.from_name, item.from_address, item.subject, item.summary, item.next_step, item.type, item.sender, item.mailbox]
    .join(" ").toLowerCase();
  return words.every((word) => text.includes(word));
}

// The server's answer to the search on screen ({key, q} say which), for a list not loaded whole.
let found = null;
let searchTimer = null;
function searchSoon() {
  clearTimeout(searchTimer);
  const s = state();
  if (!s.q || !inbox?.next || s.view === "drafts") return;
  searchTimer = setTimeout(async () => {
    const key = listKey(s);
    const data = await api(`/api/inbox?${listQuery(s, { q: s.q })}`).catch(() => null);
    if (!data || listKey(state()) !== key || state().q !== s.q) return;
    found = { ...data, key, q: s.q };
    renderList();
  }, 250);
}

// The list as shown: the loaded list, or the emails in it that match the search.
function shownList() {
  const s = state();
  if (!s.q) return inbox;
  if (found && found.key === listKey(s) && found.q === s.q) return found;
  const items = inbox.items.filter((item) => matches(item, wordsOf(s.q)));
  return { ...inbox, items, matched: items.length, next: null, searching: Boolean(inbox.next) };
}

function visibleItems() {
  return state().view === "drafts" ? [] : shownList().items;
}

// The email with this id in the list on screen or the search's answer; null when neither has it.
function listedItem(id) {
  const key = String(id);
  const find = (list) => list?.items.find((item) => String(item.id) === key);
  return find(inbox) || find(found) || null;
}

// --- middle: the list -------------------------------------------------------

function pill(text, onclear) {
  return el("span", { class: "pill" }, el("span", { text }),
    el("button", { type: "button", class: "pill-x", "aria-label": `Remove ${text}`, onclick: onclear }, icon("x")));
}

// The filter menu: topic, sender and mailbox; a chosen topic can be pinned to the sidebar.
function filterMenu(anchor) {
  const s = state();
  const choice = (title, name, pairs) => el("label", {}, title,
    // The list changes under the menu, so the menu closes (go does it); the chips show the choice.
    el("select", { "aria-label": title, onchange: (event) => go({ [name]: event.target.value, id: "" }) },
      el("option", { value: "", text: `Any ${title.toLowerCase()}` }),
      pairs.map(([value, count]) => el("option", { value, selected: value === s[name], text: `${value} (${count})` }))));
  popover(anchor, el("div", { class: "filter-menu" },
    choice("Topic", "topic", inbox.topics),
    choice("Sender", "sender", inbox.senders),
    choice("Mailbox", "mailbox", inbox.mailboxes),
    el("div", { class: "row-buttons" },
      s.topic ? el("button", { type: "button", class: "btn small", onclick: () => { togglePin(s.topic); closePop(); } },
        icon("pin"), pins.includes(s.topic) ? "Unpin topic" : "Pin topic to the sidebar") : null,
      s.topic || s.sender || s.mailbox ? el("button", { type: "button", class: "btn small ghost", onclick: () => { closePop(); go({ topic: "", sender: "", mailbox: "", id: "" }); } }, "Clear") : null)));
}

function listHead(count) {
  const s = state();
  const person = s.who ? personName(Number(s.who)) : "";
  const title = s.who ? (Number(s.who) === me.id ? "Assigned to you" : `Assigned to ${person}`) : s.view === "open" && s.topic ? s.topic : VIEW_NAMES[s.view];
  const filtered = Boolean(s.topic || s.sender || s.mailbox);
  return el("div", { class: "list-head" },
    el("div", { class: "list-title-row" },
      collapseButton(),
      el("h1", { class: "list-title", text: title }),
      el("span", { class: "count", text: s.q ? `${count} of ${s.view === "drafts" ? count : inbox.matched}` : String(count) }),
      s.view === "drafts" ? null : el("button", {
        type: "button", class: filtered ? "icon-btn on" : "icon-btn", title: "Filter", "aria-label": "Filter", "aria-haspopup": "menu",
        onclick: (event) => filterMenu(event.currentTarget),
      }, icon("filter"))),
    PILLS[s.view] ? el("div", { class: "pills", role: "group", "aria-label": "Show" },
      PILLS[s.view].map(([key, label]) => el("button", {
        type: "button", class: s.pill === key ? "pill-btn on" : "pill-btn", "aria-pressed": String(s.pill === key),
        onclick: () => go({ pill: key, id: "" }),
      }, label))) : null,
    el("div", { class: "filter-chips" },
      s.mailbox ? pill(s.mailbox, () => go({ mailbox: "", id: "" })) : null,
      s.topic && !(s.view === "open" && pins.includes(s.topic)) ? pill(s.topic, () => go({ topic: "", id: "" })) : null,
      s.sender ? pill(s.sender, () => go({ sender: "", id: "" })) : null,
      s.who ? pill(person, () => go({ who: "", id: "" })) : null,
      s.q ? pill(`“${s.q}”`, () => { $("search").value = ""; go({ q: "" }); }) : null));
}

// "14:20" today, "Yesterday", else "20 Nov": the full time is in the tooltip.
function shortTime(value, today, yesterday) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const day = dayKey.format(date);
  if (day === today) return clockTime.format(date);
  if (day === yesterday) return "Yesterday";
  return shortDay.format(date);
}

const EMPTY = {
  open: ["All caught up", "Nothing is open right now."],
  later: ["Nothing for later", "Snoozed emails, and those waiting on the customer, show here."],
  done: ["Nothing done yet", "Emails marked Done in the last 30 days show here."],
  high: ["Nothing urgent", "No High-priority email is waiting."],
  reply: ["All caught up", "Nothing needs a reply right now."],
  mentioned: ["No mentions", "When someone @mentions you in a comment, the email shows here."],
  all: ["No email yet", "Nothing arrived in the last 30 days."],
  drafts: ["No drafts", "Replies and new messages you start and don't send are kept here, in this browser."],
};

function emptyState({ kind = "", iconName, title, text, action }) {
  return el("div", { class: `empty ${kind}`.trim() },
    el("span", { class: "empty-icon" }, icon(iconName)),
    el("b", { text: title }),
    el("p", { text }),
    action ? el("button", { type: "button", class: "btn", onclick: action[1] }, action[0]) : null);
}

// Grey bars where the rows will be, while the first list loads.
function listSkeleton() {
  return Array.from({ length: 6 }, () => el("div", { class: "skeleton", "aria-hidden": "true" },
    el("span", { class: "lines" }, el("i", { class: "w40" }), el("i", { class: "w85" }), el("i", { class: "w65" }))));
}

const snoozed = (item) => Boolean(item.snoozed_until && item.snoozed_until * 1000 > Date.now());

// The labels on a row, as few as Front shows: a snooze, High, the topic, and the status where a
// view mixes them; two at most, then "+N" (the rest in its tooltip).
const SHORT_STATUS = { waiting: "Waiting", done: "Done" };
function rowTags(item, mixed) {
  const tags = [];
  if (item.woke) tags.push(["Snooze ended", "later"]);
  else if (snoozed(item)) tags.push([`Until ${showTime(item.snoozed_until * 1000, wakeTime)}`, "later"]);
  if (mixed && item.status !== "open") tags.push([SHORT_STATUS[item.status], item.status]);
  if (item.priority === "High") tags.push(["High", "High"]);
  if (item.type) tags.push([item.type, `topic ${TOPIC_CLASS[item.type] || ""}`.trim()]);
  const shown = tags.slice(0, 2);
  const rest = tags.slice(2);
  return [
    ...shown.map(([text, cls]) => el("span", { class: `tag ${cls}`, text })),
    rest.length ? el("span", { class: "tag more-tags", title: rest.map(([text]) => text).join(", "), text: `+${rest.length}` }) : null,
  ];
}

function row(item, ctx) {
  const name = item.from_name || item.from_address || "(unknown sender)";
  const id = String(item.id);
  const selected = id === ctx.selected;
  const unread = item.status !== "done" && !opened.has(id);
  return el("button", {
    type: "button",
    class: `item ${item.status}${unread ? " unread" : ""}${selected ? " selected" : ""}`,
    "aria-current": selected ? "true" : null,
    "data-id": id,
    onclick: () => go({ id }),
    // A pointer resting on a row fetches that email, so the click opens it at once.
    onpointerenter: () => prefetch(id),
  },
    el("span", { class: "item-top" },
      el("span", { class: "from", text: name }),
      // Late: a red pill in place of the time (a snoozed email is not late until it wakes).
      item.late && !snoozed(item)
        ? el("span", { class: "age late", title: `Waiting ${item.waiting}: longer than its priority allows` }, icon("clock"), item.waiting)
        : el("span", { class: "time", title: showTime(item.received_at, fullTime), text: shortTime(item.received_at, ctx.today, ctx.yesterday) })),
    el("span", { class: "subject", text: item.subject || "(no subject)" }),
    el("span", { class: "preview-line" },
      item.assignee ? holder(item.assignee) : null,
      el("span", { class: "preview", text: item.needs_reply && item.status === "open" && item.next_step ? `→ ${item.next_step}` : item.summary || "" }),
      item.comments ? el("span", { class: "comment-count", title: item.comments === 1 ? "1 comment" : `${item.comments} comments` }, icon("message"), String(item.comments)) : null,
      el("span", { class: "tags" }, rowTags(item, ctx.mixed))));
}

// A small avatar for whoever has the email.
function holder(userId) {
  const name = personName(userId);
  const face = avatar(name, "xs holder");
  face.title = userId === me?.id ? "You have it" : `${name} has it`;
  face.removeAttribute("aria-hidden");
  face.setAttribute("aria-label", face.title);
  return face;
}

// Drafts: kept in this browser. A reply draft opens its email with the reply box; the new message
// opens its window.
function draftRows() {
  const replies = Object.entries(drafts.replies).sort((a, b) => b[1].at - a[1].at);
  const today = dayKey.format(new Date());
  const yesterday = dayKey.format(new Date(Date.now() - 86_400_000));
  const node = (key, who, subject, text, at, onclick) => el("button", { type: "button", class: `item open${key === state().id ? " selected" : ""}`, "data-id": key, onclick },
    el("span", { class: "item-top" }, el("span", { class: "from", text: who }), el("span", { class: "time", text: shortTime(at, today, yesterday) })),
    el("span", { class: "subject", text: subject || "(no subject)" }),
    el("span", { class: "preview-line" }, el("span", { class: "tag later", text: "Draft" }), el("span", { class: "preview", text })));
  return [
    drafts.message ? node("new", `To ${drafts.message.to || "…"}`, drafts.message.subject, drafts.message.text, drafts.message.at, () => openCompose()) : null,
    ...replies.map(([id, draft]) => node(id, `To ${draft.from}`, draft.subject, draft.text, draft.at, () => { replying = id; go({ id }); })),
  ].filter(Boolean);
}

// Long lists render a page of rows at a time: the next page is added when the reader scrolls near
// the end (or J moves past it), so a long view costs no more than a short one. Past the rows
// loaded, the next page of the list comes from the server (loadMore).
const PAGE_ROWS = 80;
let scrolledTo = "";
let rowsToShow = [];
let rowsShown = 0;
let rowContext = null;
const more = el("div", { class: "more" },
  el("button", { type: "button", class: "btn more-btn", onclick: () => showMore() }, "Show more"));
const moreWatcher = new IntersectionObserver((entries) => {
  if (entries.some((entry) => entry.isIntersecting)) showMore();
}, { root: $("list"), rootMargin: "800px 0px" });
moreWatcher.observe(more);

function showMoreRows(upTo) {
  const until = Math.min(rowsToShow.length, upTo);
  if (until > rowsShown) {
    more.before(...rowsToShow.slice(rowsShown, until).map((item, k) => {
      const node = row(item, rowContext);
      // The first rows get a name so a view transition can slide each into its new place.
      if (rowsShown + k < 40) node.style.viewTransitionName = `row-${item.id}`;
      return node;
    }));
    rowsShown = until;
  }
  more.hidden = rowsShown >= rowsToShow.length && !(inbox && shownList().next);
}

async function showMore() {
  if (rowsShown < rowsToShow.length) return showMoreRows(rowsShown + PAGE_ROWS);
  if (await loadMore()) showMoreRows(rowsShown + PAGE_ROWS);
}

// The next page of the list on screen (or of the search's answer), added to its items. False when
// there is none, or the list was loaded again or changed here meanwhile (the page may not follow on).
let loadingMore = null;
function loadMore() {
  const list = inbox && state().view !== "drafts" && shownList();
  if (!list?.next) return Promise.resolve(false);
  if (!loadingMore) {
    const changes = statusChanges;
    loadingMore = api(`/api/inbox?${listQuery(state(), { q: list.q || "", after: list.next })}`).then((data) => {
      if (changes !== statusChanges || shownList() !== list) return false;
      const have = new Set(list.items.map((item) => item.id));
      list.items.push(...data.items.filter((item) => !have.has(item.id)));
      list.next = data.next;
      list.matched = data.matched;
      return true;
    }, () => false).finally(() => { loadingMore = null; });
  }
  return loadingMore;
}

function renderList() {
  const s = state();
  const list = $("list");
  if (s.view === "drafts") {
    const rows = draftRows().filter((node) => !s.q || node.textContent.toLowerCase().includes(s.q.toLowerCase()));
    rowsToShow = [];
    rowsShown = 0;
    list.replaceChildren(listHead(rows.length), ...(rows.length ? rows : [emptyState({ iconName: "doc", title: EMPTY.drafts[0], text: EMPTY.drafts[1] })]));
    return;
  }
  const showing = shownList();
  const items = showing.items;
  const header = listHead(showing.matched);
  if (!items.length) {
    const filtered = s.mailbox || s.topic || s.sender || s.q || s.who || s.pill !== "all";
    const [title, text] = EMPTY[s.view] || EMPTY.all;
    const good = ["open", "reply", "high"].includes(s.view);
    list.replaceChildren(header, showing.searching
      ? emptyState({ iconName: "search", title: "Searching…", text: "Looking through every email in this view." })
      : filtered
      ? emptyState({ iconName: "search", title: "No emails match", text: "Nothing in this view matches the filters.", action: ["Clear filters", () => {
        $("search").value = "";
        go({ pill: "all", who: "", mailbox: "", topic: "", sender: "", q: "", id: "" });
      }] })
      : emptyState({ kind: good ? "good" : "", iconName: good ? "check" : "inbox", title, text }));
    return;
  }
  // Worked out once per list, not once per row.
  rowContext = {
    selected: s.id,
    mixed: ["all", "high", "later", "mentioned"].includes(s.view),
    today: dayKey.format(new Date()),
    yesterday: dayKey.format(new Date(Date.now() - 86_400_000)),
  };
  rowsToShow = items;
  rowsShown = 0;
  list.replaceChildren(header, more);
  const at = s.id ? items.findIndex((item) => String(item.id) === s.id) : -1;
  showMoreRows(Math.max(PAGE_ROWS, at + 1 + PAGE_ROWS / 2));
  keepSelectedInSight();
}

// Move the highlight without rebuilding the list.
function markSelected() {
  const id = state().id;
  if (rowContext) rowContext.selected = id;
  for (const node of $("list").querySelectorAll(".item.selected, .item[aria-current]")) {
    node.classList.remove("selected");
    node.removeAttribute("aria-current");
  }
  const at = id ? rowsToShow.findIndex((item) => String(item.id) === id) : -1;
  if (at >= rowsShown) showMoreRows(at + 1 + PAGE_ROWS / 2);
  const node = id && $("list").querySelector(`.item[data-id="${CSS.escape(id)}"]`);
  if (node) {
    node.classList.add("selected");
    node.setAttribute("aria-current", "true");
  }
  keepSelectedInSight();
}

// Keep the open email in sight when J/K move past the edge of the list (only when it changes,
// so a background refresh never scrolls the list away from where the reader left it).
function keepSelectedInSight() {
  const id = state().id;
  if (id && id !== scrolledTo) $("list").querySelector(".item.selected")?.scrollIntoView({ block: "nearest" });
  scrolledTo = id;
}

// --- right: one email -------------------------------------------------------

let detailToken = 0;
let openEmail = null; // the email on the right, for the keys and the panels
let replying = ""; // the id of the email whose reply box is open (else the comment bar shows)

function placeholder(iconName, title, text) {
  return el("div", { class: "placeholder" },
    el("span", { class: "empty-icon" }, icon(iconName)), el("b", { text: title }), text ? el("p", { text }) : null);
}

// The email above or below the open one in the list as shown (search included).
function neighbour(step) {
  if (!inbox) return null;
  const items = visibleItems();
  const at = items.findIndex((item) => String(item.id) === state().id);
  const next = at === -1 ? items[0] : items[at + step];
  return next ? String(next.id) : null;
}

// The status button: Open, Waiting or Done, with a menu over it to change it.
function statusControl(email) {
  const choices = [email.status, ...(NEXT_STATUS[email.status] || [])];
  const select = el("select", { "aria-label": "Status", onchange: (event) => setStatus(email.id, event.target.value) },
    choices.map((status) => el("option", { value: status, selected: status === email.status, text: STATUS_TEXT[status] })));
  return el("span", { class: "head-btn editable", title: "Status  E done · W waiting · U reopen" },
    el("span", { class: `state-mark ${email.status}`, "aria-hidden": "true" }),
    el("span", { class: "btn-label", text: email.status === "waiting" ? "Waiting" : STATUS_TEXT[email.status] || email.status }), select);
}

// Who has it: staff Take an email or Let go of theirs (key A); an admin picks anyone, or nobody.
function assignControl(email) {
  const current = assigneeOf(email);
  if (me.is_admin) {
    // Only people who see this email's mailbox (mailboxes null: all of them); empty until the list has loaded.
    const people = (inbox?.people || []).filter((person) => !person.mailboxes || person.mailboxes.includes(email.mailbox));
    const select = el("select", {
      "aria-label": "Who has it", onchange: (event) => assign(email.id, event.target.value ? Number(event.target.value) : null),
    },
      // A holder no longer on the team (or no longer seeing this mailbox) still shows, so "Nobody" can be picked to free the email.
      current !== null && !people.some((person) => person.id === current)
        ? el("option", { value: String(current), text: personName(current), selected: true, disabled: true }) : null,
      el("option", { value: "", text: "Nobody", selected: current === null }),
      people.map((person) => el("option", { value: String(person.id), selected: person.id === current, text: person.id === me.id ? `${person.name} (you)` : person.name })));
    return el("span", { class: "head-btn editable", title: "Who has it  A" },
      current ? avatar(personName(current), "xs") : icon("userPlus"),
      el("span", { class: "btn-label", text: current ? personName(current) : "Assign" }), select);
  }
  if (current === null) {
    return el("button", { type: "button", class: "head-btn", title: "Take it: it shows under Mine", onclick: () => assign(email.id, me.id) },
      icon("userPlus"), el("span", { class: "btn-label", text: "Take" }), el("kbd", { text: "A" }));
  }
  if (current === me.id) {
    return el("button", { type: "button", class: "head-btn", title: "Yours: click to let it go (A)", onclick: () => assign(email.id, null) },
      avatar(me.name, "xs"), el("span", { class: "btn-label", text: me.name }));
  }
  return el("span", { class: "head-btn", title: `${personName(current)} has it; an admin can give it to someone else` },
    avatar(personName(current), "xs"), el("span", { class: "btn-label", text: personName(current) }));
}

// ⋮: what has no button of its own, and the app panels (the only way to them on a phone).
function moreMenu(anchor, email) {
  popover(anchor, [
    popItem(email.needs_reply ? "Mark as needing no reply" : "Mark as needing a reply", "", () => relabel(email.id, { needs_reply: !email.needs_reply })),
    popItem("Write a reply", "R", () => openReply(email)),
    popItem("Comment for the team", "M", focusComment),
    el("hr"),
    PANELS.map(([key, label]) => popItem(label, "", () => openPanel(key))),
  ]);
}

function headView(email) {
  const arrow = (by, iconName, label, key) => {
    const id = neighbour(by);
    // Past the last email loaded, Next still works when the list has more (step loads them).
    return el("button", {
      type: "button", class: "icon-btn", title: `${label}  ${key}`, "aria-label": label, disabled: !id && !(by > 0 && inbox && shownList().next),
      onclick: () => step(by),
    }, icon(iconName));
  };
  const names = (email.attachments || "").split("\n").filter((name) => name.trim());
  const thread = threads.get(String(email.id));
  const people = threadPeople(email, thread);
  const events = thread ? thread.items.filter((item) => item.kind === "event").length : (activityCache.get(String(email.id)) || []).length;
  const unsorted = email.sorted_by === "unsorted";
  return el("header", { class: "detail-head" },
    el("div", { class: "head-row" },
      el("button", { type: "button", class: "icon-btn back", "aria-label": "Back to the list", onclick: () => go({ id: "" }) }, icon("arrowLeft")),
      el("h1", { text: email.subject || "(no subject)" }),
      el("span", { class: "nav-arrows" }, arrow(-1, "chevronUp", "Previous email", "K"), arrow(1, "chevronDown", "Next email", "J")),
      el("button", { type: "button", class: "icon-btn", title: "More", "aria-label": "More", "aria-haspopup": "menu", onclick: (event) => moreMenu(event.currentTarget, email) }, icon("vdots")),
      el("button", {
        type: "button", class: snoozed(listedItem(email.id) || email) ? "icon-btn on" : "icon-btn", id: "snooze-btn", title: "Later: snooze until…  H",
        "aria-label": "Later", "aria-haspopup": "menu", onclick: (event) => snoozeMenu(event.currentTarget, email),
      }, icon("alarm")),
      assignControl(email),
      statusControl(email)),
    el("div", { class: "head-meta" },
      el("span", { title: "Mailbox" }, icon("inbox", `icon box-icon ${colourOf(email.mailbox)}`), email.mailbox || ""),
      people.length ? el("span", { title: people.map(personName).join(", ") },
        el("span", { class: "stack" }, people.slice(0, 3).map((id) => avatar(personName(id), "xs"))), String(people.length)) : null,
      names.length ? el("span", { title: names.join(", ") }, icon("paperclip"), String(names.length)) : null,
      el("button", { type: "button", class: "meta-btn", title: "Activity", onclick: () => openPanel("activity") },
        icon("history"), String(events)),
      el("span", { class: "tags" },
        email.priority ? el("span", { class: `tag ${email.priority}`, text: email.priority }) : null,
        email.type ? el("span", { class: `tag topic ${TOPIC_CLASS[email.type] || ""}`.trim(), text: email.type }) : null,
        email.sender ? el("span", { class: "tag", text: email.sender }) : null),
      el("button", { type: "button", class: "icon-btn", title: "Change the labels", "aria-label": "Change the labels", onclick: () => openPanel("ai") }, icon("plus"))),
    el("div", { class: unsorted ? "head-ai unsorted" : "head-ai", title: SORTED_BY[email.sorted_by] || SORTED_BY.ai },
      icon(unsorted ? "warning" : "sparkle"),
      el("span", {}, unsorted ? SORTED_BY.unsorted : email.summary || "",
        !unsorted && email.needs_reply && email.next_step ? el("span", { class: "next", text: ` Next step: ${email.next_step}` }) : null)));
}

// Everyone on the team in this conversation: who has it, who commented or replied.
function threadPeople(email, thread) {
  const ids = [];
  const add = (id) => { if (id && id > 0 && !ids.includes(id)) ids.push(id); };
  add(assigneeOf(email));
  for (const item of thread?.items || []) if (item.kind === "comment" || item.kind === "sent") add(item.user_id);
  return ids;
}

// Emails already fetched (or on their way), by id. The text of an email never changes; its status
// is taken from the list, which is kept current.
const emails = new Map();
const fetched = new Set(); // ids whose fetch has finished: those render with no wait at all
function fetchEmail(id) {
  if (!emails.has(id)) {
    emails.set(id, api(`/api/emails/${encodeURIComponent(id)}`).then((email) => {
      fetched.add(id);
      return email;
    }, (error) => {
      emails.delete(id);
      throw error;
    }));
  }
  return emails.get(id);
}
function prefetch(id) {
  if (id && id !== "new") fetchEmail(id).catch(() => {});
}
function setCachedStatus(id, to) {
  emails.get(String(id))?.then((email) => { email.status = to; }, () => {});
}

async function renderDetail() {
  const s = state();
  const detail = $("detail");
  document.body.classList.toggle("has-detail", Boolean(s.id) && s.id !== "new");
  if (!s.id || s.id === "new") {
    openEmail = null;
    detail.dataset.id = "";
    detail.replaceChildren(placeholder("inbox", "No email open", "Pick one from the list, or press J to start at the top."));
    renderPanel();
    return;
  }
  const token = ++detailToken;
  const listed = listedItem(s.id);
  const fresh = detail.dataset.id !== s.id; // another email: it eases in; the same one is redrawn still
  if (fresh && replying !== s.id) replying = drafts.replies[s.id] ? s.id : "";
  // Not fetched yet: show what the list already knows (all but the text) straight away, and
  // let E/W/U act on it; the text follows.
  const preview = !fetched.has(s.id) && fresh;
  if (preview) {
    openEmail = listed ? { ...listed, can_reply: inbox.reply_mailboxes.includes(listed.mailbox) } : null;
    detail.dataset.id = listed ? s.id : "";
    detail.replaceChildren(...(listed ? emailView(listed, { loading: true, enter: true }) : [placeholder("inbox", "Opening…")]));
  }
  let email;
  try {
    email = await fetchEmail(s.id);
  } catch (error) {
    if (token !== detailToken) return;
    openEmail = null;
    detail.dataset.id = "";
    detail.replaceChildren(placeholder("warning", "This email could not open", error.message));
    renderPanel();
    return;
  }
  if (token !== detailToken) return;
  if (listed) email.status = listed.status;
  detail.dataset.id = s.id;
  openEmail = email;
  // Redrawn in place: what was typed stays, but only in the same kind of box (a comment never
  // turns into a reply).
  const dock = detail.querySelector(".dock");
  const kept = !fresh && dock?.querySelector("textarea") ? { kind: dock.dataset.kind, text: dock.querySelector("textarea").value } : null;
  detail.replaceChildren(...emailView(email, { enter: fresh && !(preview && listed) }));
  const redrawn = detail.querySelector(".dock");
  if (kept && redrawn?.dataset.kind === kept.kind) redrawn.querySelector("textarea").value = kept.text;
  if (fresh) {
    markOpened(s.id);
    seenNow(listed);
    // Opening it (not fetching it ahead) ends its "Snooze ended" mark and the reader's mentions on it.
    api(`/api/emails/${encodeURIComponent(s.id)}/opened`, { method: "POST" }).catch(() => {});
    loadThread(s.id);
    loadActivity(s.id);
  }
  renderPanel();
  // J and K (and E, which opens the next one) will want these.
  prefetch(neighbour(1));
  prefetch(neighbour(-1));
}

// Opening an email ends its "Snooze ended" mark and the reader's mentions on it (the server does
// the same when it sends the email); the row stays where it is until the next refresh.
function seenNow(listed) {
  if (!listed || !(listed.woke || listed.mentioned)) return;
  const mentioned = listed.mentioned;
  for (const list of [...lists.values(), found].filter(Boolean)) {
    const item = list.items.find((other) => other.id === listed.id);
    if (item) Object.assign(item, { woke: false, mentioned: false });
    if (mentioned && list.counts.mentioned) list.counts.mentioned -= 1;
  }
  Object.assign(listed, { woke: false, mentioned: false });
  renderSidebar();
}

// The open email: its header, the thread (earlier emails folded, our replies, comments and what
// happened), and at the bottom the comment bar or the reply. `loading`: the text is on its way.
function emailView(email, { loading = false, enter = false } = {}) {
  return [
    headView(email),
    threadView(email, { loading, enter }),
    loading ? el("div", { class: "dock" }) : dockView(email),
  ];
}

// --- the thread -------------------------------------------------------------

const threads = new Map(); // email id → {items}, from /thread
const unfolded = new Set(); // keys of folded cards the reader opened ("email:12", "sent:3")

async function loadThread(id) {
  const data = await api(`/api/emails/${encodeURIComponent(id)}/thread`).catch(() => null);
  if (!data) return;
  threads.set(id, data);
  if (state().id === id && openEmail) {
    $("thread")?.replaceWith(threadView(openEmail, {}));
    $("detail").querySelector(".detail-head")?.replaceWith(headView(openEmail));
    scrollThreadDown();
  }
}
function scrollThreadDown() {
  const thread = $("thread");
  if (thread) thread.scrollTop = thread.scrollHeight;
}

function messageBody(text) {
  return (text || "").trim() ? el("div", { class: "body", text }) : el("div", { class: "body none", text: "This email has no text." });
}

// The names of the email's attachments: names only, as text (MailFlow keeps no file).
function attachmentList(email) {
  const names = (email.attachments || "").split("\n").filter((name) => name.trim());
  if (!names.length) return null;
  return el("ul", { class: "attachments", "aria-label": names.length === 1 ? "1 attachment" : `${names.length} attachments` },
    names.map((name) => el("li", { title: name }, icon("paperclip"), el("span", { text: name }))));
}

// The open email itself, unfolded.
function currentCard(email, loading) {
  const name = email.from_name || email.from_address || "";
  return el("article", { class: "msg", "aria-label": "The email" },
    el("div", { class: "msg-head" },
      square(name),
      el("div", { class: "msg-who" },
        el("b", { text: name }), email.from_name ? el("small", { text: `<${email.from_address || ""}>` }) : null,
        el("div", { class: "line", text: `To: ${email.mailbox || ""}` })),
      el("span", { class: "msg-when", title: showTime(email.received_at, fullTime) },
        shortTime(email.received_at, dayKey.format(new Date()), dayKey.format(new Date(Date.now() - 86_400_000))),
        el("button", { type: "button", class: "icon-btn", title: "Reply  R", "aria-label": "Reply", onclick: () => openReply(email) }, icon("reply")))),
    loading
      ? el("div", { class: "body loading", "aria-busy": "true" }, el("i", { class: "w85" }), el("i", { class: "w65" }), el("i", { class: "w40" }))
      : messageBody(email.body),
    loading ? null : attachmentList(email));
}

// An earlier email, or a reply we sent: one line until it is opened.
function foldedCard(key, { who, address, line, at, ours, text, load }) {
  const open = unfolded.has(key);
  const body = el("div", { class: "folded-body" });
  const card = el("article", { class: "msg" },
    el("button", { type: "button", class: "msg-head", "aria-expanded": String(open), onclick: () => {
      if (unfolded.has(key)) unfolded.delete(key);
      else unfolded.add(key);
      card.replaceWith(foldedCard(key, { who, address, line, at, ours, text, load }));
    } },
      square(who, ours),
      el("div", { class: "msg-who" }, el("b", { text: who }), address ? el("small", { text: address }) : null,
        el("div", { class: "line", text: line })),
      el("span", { class: "msg-when", title: showTime(at, fullTime), text: shortTime(at, dayKey.format(new Date()), dayKey.format(new Date(Date.now() - 86_400_000))) })),
    open ? body : null);
  if (open) {
    if (text !== undefined) body.append(messageBody(text));
    else {
      body.append(el("div", { class: "body loading", "aria-busy": "true" }, el("i", { class: "w85" }), el("i", { class: "w65" })));
      load().then((email) => body.replaceChildren(messageBody(email.body), attachmentList(email) || ""), (error) => body.replaceChildren(el("div", { class: "body none", text: error.message })));
    }
  }
  return card;
}

// A comment: the writer's name and time over a grey bubble; @names in blue.
function commentView(item) {
  const names = (item.mentions || []).map(personName).filter((name) => name !== "someone");
  const parts = [];
  let rest = item.text;
  // Split the text on "@Name" for each person mentioned, longest names first.
  const pattern = names.length ? new RegExp(`@(${names.sort((a, b) => b.length - a.length).map((n) => n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "g") : null;
  if (pattern) {
    let last = 0;
    for (const match of rest.matchAll(pattern)) {
      parts.push(rest.slice(last, match.index), el("span", { class: "at", text: match[0] }));
      last = match.index + match[0].length;
    }
    rest = rest.slice(last);
  }
  parts.push(rest);
  const mine = item.user_id === me.id;
  return el("div", { class: "comment" },
    item.name === null ? el("span", { class: "avatar sm" }) : avatar(item.name, "sm"),
    el("div", {},
      el("div", { class: "comment-who" }, item.name ?? "Former team member",
        el("time", { title: showTime(item.at * 1000, fullTime), text: showTime(item.at * 1000, listTime) }),
        mine || me.is_admin ? el("button", { type: "button", class: "link-btn", onclick: () => deleteComment(item) }, "Delete") : null),
      el("div", { class: "bubble" }, parts)));
}

// What happened, as one quiet line per run of events: the first, then "+ N more" (click: all).
function eventsView(run) {
  const says = (item) => (item.name === null ? item.text : `${item.user_id === me.id ? "You" : item.name} ${item.text}`);
  if (run.length === 1) return el("div", { class: "event" }, icon("layers"), says(run[0]));
  const line = el("button", { type: "button", class: "event event-more", title: run.map(says).join("\n"),
    onclick: () => line.replaceWith(...run.map((item) => el("div", { class: "event" }, icon("layers"), says(item)))) },
  icon("layers"), `${says(run[0])} + ${run.length - 1} more`);
  return line;
}

function threadView(email, { loading = false, enter = false }) {
  const id = String(email.id);
  const data = threads.get(id);
  // The activity line "sent a reply" says what the reply's own card already shows.
  const sent = data ? data.items.filter((item) => item.kind === "sent") : [];
  const items = data
    ? data.items.filter((item) => !(item.kind === "event" && item.text === "sent a reply" && sent.some((s) => s.user_id === item.user_id && Math.abs(s.at - item.at) < 120)))
    : [{ kind: "email", id: email.id, current: true }];
  const nodes = [];
  let run = [];
  const flush = () => {
    if (run.length) nodes.push(eventsView(run));
    run = [];
  };
  for (const item of items) {
    if (item.kind === "event") {
      run.push(item);
      continue;
    }
    flush();
    if (item.kind === "email" && (item.current || String(item.id) === id)) nodes.push(currentCard(email, loading));
    else if (item.kind === "email") {
      nodes.push(foldedCard(`email:${item.id}`, {
        who: item.from_name || item.from_address || "", address: item.from_name ? `<${item.from_address || ""}>` : "",
        line: item.preview || item.subject || "", at: item.at * 1000, load: () => fetchEmail(String(item.id)),
      }));
    } else if (item.kind === "sent") {
      nodes.push(foldedCard(`sent:${item.id}`, {
        who: item.name ?? "Former team member", address: `via ${item.mailbox}`, line: item.text, at: item.at * 1000, ours: true, text: item.text,
      }));
    } else if (item.kind === "comment") nodes.push(commentView(item));
  }
  flush();
  return el("div", { class: enter ? "thread enter" : "thread", id: "thread" }, nodes);
}

// --- the dock: comment bar or reply -----------------------------------------

function dockView(email) {
  const reply = replying === String(email.id) && email.can_reply && email.status !== "done";
  return el("div", { class: "dock", "data-kind": reply ? "reply" : "comment" }, reply ? replyBox(email) : commentBar(email));
}

function openReply(email) {
  if (!email.can_reply) {
    toast(`Replies from ${email.mailbox} are not set up: answer from your mail app, then mark it Waiting or Done here. An admin can turn on replies in Settings → Mailboxes.`, true);
    return;
  }
  if (email.status === "done") {
    toast("This email is Done: reopen it (U) to reply.");
    return;
  }
  replying = String(email.id);
  $("detail").querySelector(".dock")?.replaceWith(dockView(email));
  $("detail").querySelector(".dock textarea")?.focus();
}
function focusComment() {
  if (!openEmail) return;
  if (replying === String(openEmail.id)) {
    replying = "";
    $("detail").querySelector(".dock")?.replaceWith(dockView(openEmail));
  }
  $("detail").querySelector(".comment-bar textarea")?.focus();
}

// Ctrl+Enter (⌘+Enter on a Mac) sends, as in Gmail and Front.
const sendKey = (event) => event.key === "Enter" && (event.ctrlKey || event.metaKey);

// "Cc" and "Bcc" links that open their address line, as in Gmail; a line with addresses stays open.
function ccLinks(lines) {
  return el("span", { class: "cc-links" }, lines.map((line) => {
    const input = line.querySelector("input");
    const link = el("button", { type: "button", class: "link-btn", text: input.getAttribute("aria-label"), hidden: !line.hidden,
      onclick: () => { line.hidden = false; link.hidden = true; input.focus(); } });
    return link;
  }));
}

// The button that makes a writing box bigger, and back; remembered per kind of box ("reply", "compose").
let bigBoxes = stored("mf-big", {});
function sizeButton(box, kind) {
  const button = el("button", { type: "button", class: "icon-btn size-btn" });
  const show = () => {
    const big = box.classList.contains("big");
    button.title = big ? "Make it smaller" : "Make it bigger";
    button.setAttribute("aria-label", button.title);
    button.setAttribute("aria-pressed", String(big));
    button.replaceChildren(icon(big ? "shrink" : "expand"));
  };
  button.addEventListener("click", () => {
    bigBoxes = { ...bigBoxes, [kind]: box.classList.toggle("big") };
    store("mf-big", bigBoxes);
    show();
  });
  box.classList.toggle("big", Boolean(bigBoxes[kind]));
  show();
  return button;
}

function replyBox(email) {
  const id = String(email.id);
  const saved = drafts.replies[id] || {};
  const text = el("textarea", { rows: "5", required: true, placeholder: `Write to ${email.from_name || email.from_address}…`, "aria-label": "Reply" });
  text.value = saved.text || "";
  const line = (name, label) => el("label", { class: "reply-field", hidden: !saved[name] }, label,
    el("input", { name, type: "text", inputmode: "email", autocomplete: "off", spellcheck: "false", "aria-label": label, value: saved[name] || "" }));
  const lines = [line("cc", "Cc"), line("bcc", "Bcc")];
  const [cc, bcc] = lines.map((l) => l.querySelector("input"));
  const keep = () => keepReplyDraft(email, { text: text.value, cc: cc.value, bcc: bcc.value });
  const send = el("button", { type: "submit", class: "btn primary" }, "Send", el("kbd", { text: "Ctrl ↵" }));
  const form = el("form", {
    class: "reply",
    oninput: keep,
    onkeydown: (event) => {
      if (sendKey(event)) {
        event.preventDefault();
        form.requestSubmit();
      }
    },
    onsubmit: async (event) => {
      event.preventDefault();
      if (!text.value.trim()) return;
      send.disabled = true;
      send.firstChild.textContent = "Sending…";
      try {
        await api(`/api/emails/${email.id}/reply`, { method: "POST", body: { text: text.value, cc: cc.value, bcc: bcc.value } });
        setCachedStatus(email.id, "waiting");
        dropReplyDraft(id);
        replying = "";
        toast("Reply sent. The email waits under Later.");
        await render();
        loadThread(id);
        loadActivity(id);
      } catch (error) {
        toast(error.message, true);
      } finally {
        send.disabled = false;
        send.firstChild.textContent = "Send";
      }
    },
  },
    el("div", { class: "reply-to" }, icon("reply"),
      el("span", {}, "Reply from ", el("b", { text: email.mailbox }), " to ", el("b", { text: email.from_address || "" })),
      ccLinks(lines),
      el("button", { type: "button", class: "icon-btn", title: "Close the reply (the draft is kept)", "aria-label": "Close the reply", onclick: focusComment }, icon("x"))),
    lines,
    text,
    el("div", { class: "reply-foot" },
      el("span", { class: "hint", text: "Sent in the same conversation; the email then waits under Later." }),
      send));
  form.querySelector(".reply-to .icon-btn").before(sizeButton(form, "reply"));
  return form;
}

// The comment bar: team-only notes. "@" lists the people who see this mailbox; Enter sends,
// Shift+Enter starts a new line.
function commentBar(email) {
  const picked = new Map(); // name → id, as chosen from the @ list
  const text = el("textarea", { rows: "1", maxlength: String(MAX_COMMENT), placeholder: "Add internal comment", "aria-label": "Add internal comment" });
  const list = el("div", { class: "mentions-list", role: "listbox", hidden: true });
  let options = [];
  let at = 0;
  // Who sees this email (from its thread); until that has loaded, everyone (the server drops the rest).
  const people = () => {
    const seeing = threads.get(String(email.id))?.people;
    return (inbox?.people || []).filter((person) => person.id !== me.id && (!seeing || seeing.includes(person.id)));
  };
  const query = () => text.value.slice(0, text.selectionStart).match(/(?:^|\s)@([\p{L}\p{N}._-]*)$/u);
  const grow = () => {
    text.style.height = "auto";
    text.style.height = `${Math.min(text.scrollHeight + 2, 160)}px`;
  };
  const choose = (person) => {
    const found = query();
    const start = text.selectionStart - found[1].length - 1;
    text.value = `${text.value.slice(0, start)}@${person.name} ${text.value.slice(text.selectionStart)}`;
    picked.set(person.name, person.id);
    list.hidden = true;
    text.focus();
    const caret = start + person.name.length + 2;
    text.setSelectionRange(caret, caret);
    grow();
  };
  const showList = () => {
    const found = query();
    options = found ? people().filter((person) => person.name.toLowerCase().includes(found[1].toLowerCase())).slice(0, 6) : [];
    at = 0;
    list.hidden = !options.length;
    list.replaceChildren(...options.map((person, k) => el("button", {
      type: "button", role: "option", class: k === at ? "on" : "", "aria-selected": String(k === at),
      onmousedown: (event) => { event.preventDefault(); choose(person); },
    }, avatar(person.name, "xs"), person.name)));
  };
  const submit = async () => {
    const value = text.value.trim();
    if (!value) return;
    const mentions = [...picked].filter(([name]) => value.includes(`@${name}`)).map(([, id]) => id);
    text.disabled = true;
    try {
      const comment = await api(`/api/emails/${email.id}/comments`, { method: "POST", body: { text: value, mentions } });
      // The server mentions only people who see this mailbox: say who was left out.
      const left = mentions.filter((id) => !comment.mentions.includes(id)).map(personName);
      if (left.length) toast(`${left.join(", ")} cannot see ${email.mailbox}, so ${left.length === 1 ? "was" : "were"} not mentioned.`, true);
      text.value = "";
      picked.clear();
      grow();
      const thread = threads.get(String(email.id));
      if (thread) thread.items.push({ kind: "comment", ...comment });
      $("thread")?.replaceWith(threadView(email, {}));
      scrollThreadDown();
      bumpComments(email.id, 1);
      loadThread(String(email.id));
    } catch (error) {
      toast(error.message, true);
    } finally {
      text.disabled = false;
      text.focus();
    }
  };
  text.addEventListener("input", () => { grow(); showList(); });
  text.addEventListener("keydown", (event) => {
    if (event.isComposing) return; // Enter that confirms an input method's word is not "send"
    if (!list.hidden && options.length) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        at = (at + (event.key === "ArrowDown" ? 1 : options.length - 1)) % options.length;
        [...list.children].forEach((node, k) => { node.classList.toggle("on", k === at); node.setAttribute("aria-selected", String(k === at)); });
        return;
      }
      if (event.key === "Enter" || event.key === "Tab") {
        event.preventDefault();
        choose(options[at]);
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        list.hidden = true;
        return;
      }
    }
    if ((event.key === "Enter" && !event.shiftKey) || sendKey(event)) {
      event.preventDefault();
      submit();
    }
  });
  text.addEventListener("blur", () => setTimeout(() => { list.hidden = true; }, 100));
  return [
    el("div", { class: "comment-bar" }, list, text),
    el("div", { class: "dock-note" },
      el("span", {}, "Comment will be visible to teammates in ", el("b", { text: email.mailbox || "" })),
      el("span", { class: "spacer" }),
      email.can_reply && email.status !== "done"
        ? el("button", { type: "button", class: "btn small ghost", onclick: () => openReply(email) }, icon("reply"), "Reply", el("kbd", { text: "R" })) : null),
  ];
}

async function deleteComment(item) {
  if (!confirm("Delete this comment?")) return;
  try {
    await api(`/api/comments/${item.id}`, { method: "DELETE" });
    const email = openEmail;
    const thread = email && threads.get(String(email.id));
    if (thread) thread.items = thread.items.filter((other) => !(other.kind === "comment" && other.id === item.id));
    if (email && state().id === String(email.id)) $("thread")?.replaceWith(threadView(email, {}));
    if (email) bumpComments(email.id, -1);
  } catch (error) {
    toast(error.message, true);
  }
}

// The comment count on the email's row, in every list it is in.
function bumpComments(id, by) {
  for (const list of [...lists.values(), found].filter(Boolean)) {
    const item = list.items.find((other) => other.id === id);
    if (item) item.comments = Math.max(0, (item.comments || 0) + by);
  }
  const node = $("list").querySelector(`.item[data-id="${CSS.escape(String(id))}"]`);
  const item = listedItem(id);
  if (node && item) node.replaceWith(row(item, rowContext));
}

// --- Later: snooze ------------------------------------------------------------

// The times offered, in the reader's own day: later today (until 17:00), tomorrow morning, the
// weekend (until Friday), next Monday.
function snoozeChoices(now = new Date()) {
  const at = (days, hour) => {
    const date = new Date(now);
    date.setDate(date.getDate() + days);
    date.setHours(hour, 0, 0, 0);
    return date;
  };
  const day = now.getDay(); // 0 Sunday … 6 Saturday
  const choices = [];
  if (now.getHours() < 17) choices.push(["Later today", at(0, 18)]);
  choices.push(["Tomorrow", at(1, 9)]);
  if (day >= 1 && day <= 5) choices.push(["This weekend", at(6 - day, 9)]);
  choices.push(["Next week", at(((8 - day) % 7) || 7, 9)]);
  return choices;
}

function snoozeMenu(anchor, email) {
  const listed = listedItem(email.id) || email;
  const custom = el("input", { type: "datetime-local", "aria-label": "Snooze until" });
  popover(anchor, [
    el("div", { class: "pop-head", text: "Snooze until" }),
    snoozed(listed) ? popItem("Wake it now", `was ${showTime(listed.snoozed_until * 1000, wakeTime)}`, () => snooze(email.id, null)) : null,
    snoozeChoices().map(([label, date]) => popItem(label, showTime(date, wakeTime), () => snooze(email.id, date.getTime() / 1000))),
    el("hr"),
    el("form", { class: "custom-time", onsubmit: (event) => {
      event.preventDefault();
      const date = new Date(custom.value);
      if (Number.isNaN(date.getTime())) return;
      closePop();
      snooze(email.id, date.getTime() / 1000);
    } }, custom, el("button", { type: "submit", class: "btn small" }, "Snooze")),
    el("hr"),
    NEXT_STATUS[email.status]?.includes("waiting") ? popItem("Until they reply", "W", () => setStatus(email.id, "waiting")) : null,
  ]);
}

// Snooze (or wake, with null) at once on the page, with Undo.
function snooze(id, until, { quiet = false } = {}) {
  const listed = listedItem(id);
  const before = listed?.snoozed_until && listed.snoozed_until * 1000 > Date.now() ? listed.snoozed_until : null;
  change(id, { snoozed_until: until, woke: false }, `/api/emails/${id}/snooze`, { until }).then(({ saved }) => {
    if (saved && state().id === String(id)) loadActivity(String(id));
  });
  const said = until ? `Snoozed until ${showTime(until * 1000, wakeDay)}.` : "Back in Open.";
  if (quiet) toast(said);
  else {
    undo = () => {
      snooze(id, before, { quiet: true });
      go({ id: String(id) });
    };
    toast(said, false, ["Undo", runUndo]);
  }
}

// --- the app panel on the right -----------------------------------------------

let appPanel = stored("mf-panel", "");
function openPanel(kind) {
  appPanel = appPanel === kind && !matchMedia("(max-width: 900px)").matches ? "" : kind;
  store("mf-panel", appPanel);
  renderPanel();
}

function renderRail() {
  $("rail").replaceChildren(...PANELS.map(([key, label, iconName]) => el("button", {
    type: "button", class: appPanel === key ? "rail-btn on" : "rail-btn", title: label, "aria-label": label, "aria-pressed": String(appPanel === key),
    onclick: () => openPanel(key),
  }, el("span", { class: `rail-ico ${key === "boxes" ? "boxes" : key}` }, icon(iconName)))));
}

function renderPanel() {
  renderRail();
  const box = $("app-panel");
  box.hidden = !appPanel;
  if (!appPanel) return;
  const [, title] = PANELS.find(([key]) => key === appPanel) || PANELS[0];
  const body = el("div", { class: "panel-body" });
  box.replaceChildren(
    el("div", { class: "panel-head" }, el("span", { id: "panel-title", text: title }),
      el("button", { type: "button", class: "icon-btn", "aria-label": `Close ${title}`, onclick: () => { appPanel = ""; store("mf-panel", ""); renderPanel(); } }, icon("x"))),
    body);
  const email = openEmail;
  if (appPanel === "boxes") return fill(body, mailboxesPanel());
  if (!email) return body.append(el("p", { class: "muted", text: "Open an email to see this." }));
  if (appPanel === "contact") fill(body, contactPanel(email));
  else if (appPanel === "ai") fill(body, aiPanel(email));
  else body.append(activityPanel(String(email.id)));
}

const contacts = new Map(); // email id → contact, from /contact
function contactPanel(email) {
  const id = String(email.id);
  const contact = contacts.get(id);
  if (!contact) {
    api(`/api/emails/${encodeURIComponent(id)}/contact`).then((data) => {
      contacts.set(id, data);
      if (appPanel === "contact" && state().id === id) renderPanel();
    }, () => {});
  }
  const name = email.from_name || email.from_address || "";
  return [
    el("div", { class: "panel-who" }, avatar(name, "lg"),
      el("div", {}, el("b", { text: name }), el("small", { text: email.from_address || "" }))),
    el("h4", { text: "Details" }),
    el("dl", { class: "facts" },
      el("dt", { text: "Sender type" }), el("dd", {}, email.sender ? el("span", { class: "tag", text: email.sender }) : "–"),
      el("dt", { text: "Mailbox" }), el("dd", { text: email.mailbox || "" }),
      contact ? [
        el("dt", { text: "First email" }), el("dd", { text: contact.first_at ? showTime(contact.first_at * 1000, shortDay) : "–" }),
        el("dt", { text: "Emails" }), el("dd", { text: String(contact.count) }),
        el("dt", { text: "Usual topic" }), el("dd", { text: contact.usual_topic || "–" }),
      ] : null),
    el("h4", {}, el("span", { text: "Conversations" }), contact ? el("span", { text: String(contact.conversations.length) }) : null),
    !contact ? el("p", { class: "muted", text: "Loading…" })
      : el("ul", { class: "links" }, contact.conversations.map((c) => el("li", {},
        el("button", { type: "button", onclick: () => go({ id: String(c.id) }) },
          el("b", { text: c.subject || "(no subject)" }), el("small", { text: showTime(c.at * 1000, shortDay) }),
          el("span", { text: [STATUS_TEXT[c.status] || c.status, c.assignee ? personName(c.assignee) : ""].filter(Boolean).join(" · ") }))))),
  ];
}

// What the AI made of it, and the labels a person can change if it got them wrong.
function labelPick(label, text, options, current, onpick) {
  const select = el("select", { "aria-label": label, onchange: (event) => onpick(event.target.value) },
    // Nothing chosen yet (an unsorted email): a placeholder, so every real choice fires a change.
    options.some(([value]) => value === current) ? null : el("option", { value: "", text: "–", selected: true, disabled: true }),
    options.map(([value, name]) => el("option", { value, text: name, selected: value === current })));
  return el("label", { class: "label-pick editable", title: `${label}: change it if the AI got it wrong` },
    el("span", { text: label }), el("b", { text }), select);
}
function aiPanel(email) {
  return [
    el("p", { class: "ai-summary", text: email.summary || "No summary." }),
    email.next_step ? [el("h4", { text: "Next step" }), el("p", { class: "ai-summary", text: email.next_step })] : null,
    el("h4", { text: "Labels" }),
    el("div", { class: "label-picks" },
      labelPick("Priority", email.priority || "–", ["High", "Medium", "Low"].map((p) => [p, p]), email.priority, (value) => relabel(email.id, { priority: value })),
      labelPick("Topic", email.type || "No topic", (inbox?.all_topics || []).map((t) => [t, t]), email.type, (value) => relabel(email.id, { type: value })),
      labelPick("Needs a reply", email.needs_reply ? "Yes" : "No", [["yes", "Yes"], ["no", "No"]], email.needs_reply ? "yes" : "no",
        (value) => relabel(email.id, { needs_reply: value === "yes" }))),
    el("h4", { text: "Sorted by" }),
    el("p", { class: "muted", text: SORTED_BY[email.sorted_by] || SORTED_BY.ai }),
    email.sender ? [el("h4", { text: "Sender" }), el("p", { class: "muted", text: email.sender })] : null,
  ];
}

// Who did what to the email, newest first (loaded each time it is opened, and after a change).
const activityCache = new Map();
function activityPanel(id) {
  const entries = activityCache.get(id);
  return !entries ? el("p", { class: "muted", text: "Loading…" })
    : !entries.length ? el("p", { class: "muted", text: "Nobody has done anything with it yet." })
      : el("ol", { class: "activity-list", id: "activity" }, entries.map((entry) => el("li", {},
        // No name: a line nobody did (an email back in the queue after its holder's account was deleted).
        entry.name === null ? el("span", { class: "avatar xs", "aria-hidden": "true" }) : avatar(entry.name, "xs"),
        entry.name === null ? el("span", { text: entry.text }) : el("span", {}, el("b", { text: entry.name }), ` ${entry.text}`),
        el("time", { text: showTime(entry.at * 1000, listTime) }))));
}
async function loadActivity(id) {
  const entries = await api(`/api/emails/${encodeURIComponent(id)}/activity`).catch(() => null);
  if (!entries) return;
  activityCache.set(id, entries);
  if (state().id === id && appPanel === "activity") renderPanel();
}

// The mailboxes this person sees: how many emails each holds, whether replies and new messages
// can go out from it.
function mailboxesPanel() {
  if (!inbox) return [el("p", { class: "muted", text: "Loading…" })];
  return [
    el("ul", { class: "links" }, inbox.mailboxes.map(([name, count]) => el("li", {},
      el("button", { type: "button", onclick: () => go({ mailbox: name, id: "" }) },
        el("b", {}, el("span", { class: `dot ${colourOf(name)}`, "aria-hidden": "true" }), name), el("small", { text: String(count) }),
        el("span", { text: [
          inbox.reply_mailboxes.includes(name) ? "Replies on" : "Replies off",
          (inbox.send_mailboxes || []).includes(name) ? "new messages on" : "new messages off",
        ].join(" · ") }))))),
    me.is_admin ? el("button", { type: "button", class: "btn small panel-action", onclick: () => openSettings("mailboxes") }, icon("settings"), "Settings → Mailboxes") : null,
  ];
}

// --- New message ----------------------------------------------------------------

$("compose-btn").append(icon("plus"));
$("compose-btn").addEventListener("click", () => openCompose());
$("compose-close").append(icon("x"));
$("compose-close").addEventListener("click", closeCompose);
$("compose-close").before(sizeButton($("compose"), "compose"));
const composeLines = () => [...$("compose").querySelectorAll(".cc-line")];
function openCompose() {
  const form = $("compose");
  const boxes = inbox?.send_mailboxes || [];
  const draft = drafts.message || {};
  form.mailbox.replaceChildren(...boxes.map((name) => el("option", { value: name, text: name, selected: name === draft.mailbox })));
  form.to.value = draft.to || "";
  form.cc.value = draft.cc || "";
  form.bcc.value = draft.bcc || "";
  for (const line of composeLines()) line.hidden = !line.querySelector("input").value;
  form.querySelector(".cc-links").replaceWith(ccLinks(composeLines()));
  form.subject.value = draft.subject || "";
  form.text.value = draft.text || "";
  const error = form.querySelector(".error");
  error.hidden = Boolean(boxes.length);
  error.textContent = boxes.length ? "" : "No mailbox can send new messages yet: an admin can set that up in Settings → Mailboxes.";
  form.querySelector(".hint").hidden = !boxes.length;
  form.querySelector("button[type=submit]").disabled = !boxes.length;
  form.hidden = false;
  closeDrawer();
  (form.to.value ? form.text : form.to).focus();
}
function closeCompose() {
  $("compose").hidden = true;
}
$("compose").addEventListener("input", () => {
  const form = $("compose");
  const fields = { mailbox: form.mailbox.value, to: form.to.value, cc: form.cc.value, bcc: form.bcc.value, subject: form.subject.value, text: form.text.value };
  drafts.message = [fields.to, fields.cc, fields.bcc, fields.subject, fields.text].some((value) => value.trim()) ? { ...fields, at: Date.now() } : null;
  clearTimeout(messageDraftTimer);
  messageDraftTimer = setTimeout(saveDrafts, 400);
});
$("compose").addEventListener("keydown", (event) => {
  if (sendKey(event)) {
    event.preventDefault();
    $("compose").requestSubmit();
  } else if (event.key === "Escape") {
    event.stopPropagation();
    closeCompose();
  }
});
$("compose").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const error = form.querySelector(".error");
  const send = form.querySelector("button[type=submit]");
  const body = { mailbox: form.mailbox.value, to: form.to.value.trim(), cc: form.cc.value.trim(), bcc: form.bcc.value.trim(), subject: form.subject.value.trim(), text: form.text.value };
  if (!body.to || !body.subject || !body.text.trim()) {
    error.textContent = "Fill in To, Subject and the message.";
    error.hidden = false;
    form.querySelector(".hint").hidden = true;
    return;
  }
  send.disabled = true;
  try {
    await api("/api/messages", { method: "POST", body });
    clearTimeout(messageDraftTimer);
    drafts.message = null;
    saveDrafts();
    form.reset();
    closeCompose();
    toast(`Sent from ${body.mailbox} to ${body.to}.`);
  } catch (problem) {
    // Not sent: the window stays, with the draft and why.
    error.textContent = problem.message;
    error.hidden = false;
    form.querySelector(".hint").hidden = true;
  } finally {
    send.disabled = false;
  }
});

// --- changes ------------------------------------------------------------------

// Which views an email belongs to: the server's rules (queue.py), so the page can move an email at
// once instead of waiting for the server.
const IN_VIEW = {
  open: (item) => item.status === "open" && !snoozed(item),
  later: (item) => item.status === "waiting" || (item.status !== "done" && snoozed(item)),
  done: (item) => item.status === "done",
  high: (item) => item.priority === "High" && item.status !== "done" && !snoozed(item),
  reply: (item) => item.needs_reply && item.status === "open" && !snoozed(item),
  mentioned: (item) => Boolean(item.mentioned),
  all: () => true,
};
const IN_PILL = {
  all: () => true,
  mine: (item) => item.assignee === me?.id,
  unassigned: (item) => item.assignee === null || item.assignee === undefined,
  snoozed: (item) => snoozed(item),
  waiting: (item) => item.status === "waiting",
};
// What each count in the sidebar counts (the server's `counts`).
const COUNTED = {
  open: IN_VIEW.open, later: IN_VIEW.later, done: IN_VIEW.done, high: IN_VIEW.high, reply: IN_VIEW.reply,
  unassigned: (item) => IN_VIEW.open(item) && IN_PILL.unassigned(item),
  mine: (item) => IN_VIEW.open(item) && IN_PILL.mine(item),
};
// Whether an email is in a view and pill; a name from the address that is no view counts as all.
const inViewAndPill = (view, pill, item) => (Object.hasOwn(IN_VIEW, view) ? IN_VIEW[view] : IN_VIEW.all)(item)
  && (Object.hasOwn(IN_PILL, pill) ? IN_PILL[pill] : IN_PILL.all)(item);
// And its order (queue.py): Done, Everything and Mentioned newest first; snoozed soonest awake
// first; the rest High to Low then oldest first. received_at is ISO 8601 in one format, so text
// order is time order.
const RANK = { High: 0, Medium: 1, Low: 2 };
function comesBefore(view, pill, a, b) {
  if (view === "done" || view === "all" || view === "mentioned") return a.received_at > b.received_at;
  if (view === "later" && pill === "snoozed") return (a.snoozed_until || 0) < (b.snoozed_until || 0);
  const ra = RANK[a.priority] ?? 3;
  const rb = RANK[b.priority] ?? 3;
  return ra !== rb ? ra < rb : a.received_at < b.received_at;
}
// A kept list's view and filters, from its key (LIST_KEYS).
function keyParts(key) {
  const [view, pillKey, who, mailbox, topic, sender] = key.split("\u0000");
  return { view: view === "drafts" ? "open" : view, pill: view === "drafts" ? "all" : pillKey, who: view === "drafts" ? "" : who, mailbox, topic, sender };
}
let undo = null; // the last change, while its toast is up
function runUndo() {
  const u = undo;
  undo = null;
  if (u) {
    $("toast").hidden = true;
    u();
  }
}

// Change the lists on the page now, the one on screen and every kept one: the counts, and the row
// updated, leaving a view it no longer belongs to, or joining one it now belongs to, in the
// server's order. `patch` holds the fields that change (status, assignee, labels, snooze); `known`
// is the email as last seen, for one no longer on screen (Undo). Returns the email after the change.
function applyLocally(id, patch, known = null) {
  const listed = listedItem(id) || known;
  if (!listed) return null;
  const was = { ...listed };
  const now = { ...listed, ...patch };
  if (patch.status && patch.status !== "open") Object.assign(now, { waiting: "", late: false });
  if (patch.status === "done") now.snoozed_until = null;
  // Every kept list, the one on screen, and the search's answer.
  const targets = [...new Map([...lists, [listKey(state()), inbox]])];
  if (found) targets.push([found.key, found]);
  // Lists share their counts (and held) objects only by accident: count each once.
  const counted = new Set();
  const heldBy = (item) => (IN_VIEW.open(item) && item.assignee ? String(item.assignee) : null);
  for (const [key, list] of targets) {
    if (!counted.has(list.counts)) {
      counted.add(list.counts);
      for (const [name, test] of Object.entries(COUNTED)) {
        if (name in list.counts) list.counts[name] += (test(now) ? 1 : 0) - (test(was) ? 1 : 0);
      }
    }
    // Assigned conversations: the open emails each person holds.
    if (list.held && !counted.has(list.held)) {
      counted.add(list.held);
      if (heldBy(was)) list.held[heldBy(was)] = Math.max(0, (list.held[heldBy(was)] || 0) - 1);
      if (heldBy(now)) list.held[heldBy(now)] = (list.held[heldBy(now)] || 0) + 1;
    }
    placeRow(key, list, now, was);
  }
  recentChanges.push({ n: statusChanges + 1, now });
  if (recentChanges.length > 50) recentChanges.shift();
  return now;
}

// Put one email where it now belongs in one list: in its place, gone, or inserted in order. A list
// not loaded whole only takes it among the emails it has: past them, a later page brings it. `was`
// (the email before the change) keeps the list's number of matches right.
function placeRow(key, list, now, was = null) {
  const parts = keyParts(key);
  const fits = (item) => inViewAndPill(parts.view, parts.pill, item)
    && (!parts.who || item.assignee === Number(parts.who))
    && (!parts.mailbox || item.mailbox === parts.mailbox) && (!parts.topic || item.type === parts.topic) && (!parts.sender || item.sender === parts.sender)
    && (!list.q || matches(item, wordsOf(list.q)));
  if (was) list.matched += (fits(now) ? 1 : 0) - (fits(was) ? 1 : 0);
  const at = list.items.findIndex((item) => item.id === now.id);
  if (at >= 0) list.items.splice(at, 1);
  if (!fits(now)) return;
  const place = list.items.findIndex((other) => comesBefore(parts.view, parts.pill, now, other));
  if (place < 0 && list.next) return;
  list.items.splice(place < 0 ? list.items.length : place, 0, { ...now });
}
const recentChanges = []; // the last changes made here, for lists that were on their way meanwhile

// Change an email on the page at once, then tell the server in the background (as Superhuman and
// Front do). If the email leaves the view and it was open, the next one opens. Saves for one email
// go one after another, and no list is fetched while a save is under way (it would show the old
// state); if the server refuses, the list is loaded again so the page shows the truth.
let pending = 0;
const saving = new Map(); // email id → its last save, which the next one waits for
async function change(id, patch, path, body, known = null) {
  const s = state();
  const listed = listedItem(id) || known;
  const wasOpen = s.id === String(id);
  const leaves = Boolean(listed && inbox) && s.view !== "drafts" && !inViewAndPill(s.view, s.pill, { ...listed, ...patch });
  const next = wasOpen && leaves ? neighbour(1) || neighbour(-1) || "" : null;

  const now = applyLocally(id, patch, known);
  emails.get(String(id))?.then((email) => Object.assign(email, patch), () => {});
  if (openEmail?.id === id) Object.assign(openEmail, patch);
  inboxToken += 1; // a list already on its way predates this change: drop it
  statusChanges += 1; // likewise the other views being loaded ahead
  // The row moves and the next email opens as one short animation (the next email shows from
  // what the list knows, synchronously, so the animation never waits for the network).
  smoothly(() => {
    if (inbox) {
      renderSidebar();
      renderList();
    }
    if (next !== null) go({ id: next });
    else if (wasOpen) renderDetail();
  });

  pending += 1;
  const run = (saving.get(id) || Promise.resolve()).catch(() => {}).then(() => api(path, { method: "POST", body }));
  saving.set(id, run);
  try {
    await run;
  } catch (error) {
    pending -= 1;
    toast(`Not saved: ${error.message}`, true);
    emails.delete(String(id));
    await render();
    return { now, saved: false };
  } finally {
    if (saving.get(id) === run) saving.delete(id);
  }
  pending -= 1;
  if (state().id === String(id)) {
    loadActivity(String(id));
    loadThread(String(id));
  }
  // Once every change is saved, take the server's list (late flags, waiting times) quietly.
  if (pending === 0) {
    backgroundRefresh();
    loadOtherViews();
  }
  return { now, saved: true };
}

// Done / Waiting / Reopen, with Undo, which puts the status back and reopens the email.
function setStatus(id, to, { quiet = false, known = null } = {}) {
  const listed = listedItem(id) || known;
  const before = listed?.status ?? (openEmail?.id === id ? openEmail.status : undefined);
  const result = change(id, { status: to }, `/api/emails/${id}/status`, { to }, known);
  if (quiet) {
    toast(`Back to ${STATUS_TEXT[to]}.`);
  } else if (before && before !== to) {
    // Undo needs the email as it was; one never in the list on screen is only reopened, not re-listed.
    const was = listed ? { ...listed, status: to, ...(to === "open" ? {} : { waiting: "", late: false }) } : null;
    undo = () => {
      setStatus(id, before, { quiet: true, known: was });
      go({ id: String(id) });
    };
    toast(`Marked ${STATUS_TEXT[to]}.`, false, ["Undo", runUndo]);
  } else {
    toast(`Marked ${STATUS_TEXT[to]}.`);
  }
  return result;
}

// Who has an email. Staff take one or let theirs go; an admin gives it to anyone.
function personName(id) {
  return inbox?.people.find((person) => person.id === id)?.name || "someone";
}
function assign(id, userId) {
  const text = userId === null ? "Nobody has it now." : userId === me.id ? "It's yours." : `Given to ${personName(userId)}.`;
  change(id, { assignee: userId }, `/api/emails/${id}/assign`, { user_id: userId }).then(({ saved }) => saved && toast(text));
}
function assigneeOf(email) {
  const listed = listedItem(email.id);
  return listed ? listed.assignee ?? null : email.assignee ?? null;
}

// A person's correction of the AI's labels; the email is marked as sorted by a person.
function relabel(id, patch) {
  scrolledTo = ""; // a new priority can move the row: bring it back into sight
  change(id, { ...patch, sorted_by: "person" }, `/api/emails/${id}/labels`, patch).then(({ saved }) => saved && toast("Labels saved."));
}

// --- loading ------------------------------------------------------------------

// The 60-second refresh must not fail silently: say since when the list is old, and why.
async function backgroundRefresh() {
  if (document.hidden || pending) return; // a save under way refreshes when it is done
  try {
    await loadInbox();
  } catch (error) {
    syncError = error.message;
    renderSync();
  }
}

// Each load gets a number; an answer that arrives after a newer load started is dropped, so a
// click during a slow load is never lost and an old answer never overwrites a newer one.
let inboxToken = 0;
let statusChanges = 0; // made on this page; a list asked for before one is out of date
let staleTimer = null;
let staleDelay = 2000;
async function loadInbox() {
  const token = ++inboxToken;
  const s = state();
  const loaded = lists.get(listKey(s))?.items.length || 0;
  const data = await api(`/api/inbox?${listQuery(s, loaded > PAGE ? { limit: Math.min(loaded, MAX_PAGE) } : {})}`);
  if (token !== inboxToken) return;
  showInbox(data);
}

function showInbox(data, { remembered = false } = {}) {
  inbox = data;
  lists.set(listKey(state()), data);
  if (found && (found.key !== listKey(state()) || !data.next)) found = null;
  if (!remembered) {
    loadedAt = new Date();
    syncError = "";
  }
  renderSync();
  renderSidebar();
  renderList();
  if (!state().id) prefetch(neighbour(1)); // what J would open first
  searchSoon(); // a search in a list not loaded whole asks the server again
  if (remembered) return;
  // The server sent the list it had while it reads a fresh one from n8n: ask again shortly, and
  // again, waiting longer each time (2 s, 4 s … 30 s) while n8n is slow or away.
  clearTimeout(staleTimer);
  if (data.stale) {
    staleTimer = setTimeout(backgroundRefresh, staleDelay);
    staleDelay = Math.min(staleDelay * 2, 30_000);
  } else {
    staleDelay = 2000;
  }
  setTimeout(loadOtherViews, 300);
}

// A failed load keeps the list already on screen (flagged as not refreshed); with nothing to keep
// it says what went wrong and offers to try again.
async function render() {
  try {
    await Promise.all([loadInbox(), renderDetail()]);
  } catch (error) {
    if (error.status === 401) return;
    syncError = error.message;
    renderSync();
    if (inbox) {
      toast(error.message, true);
      return;
    }
    $("list").replaceChildren(emptyState({
      kind: "bad", iconName: "warning", title: "The list could not load", text: error.message, action: ["Try again", render],
    }));
  }
}

// --- account dialogs --------------------------------------------------------

function openDialog(dialog) {
  toggleMenu(false);
  for (const box of dialog.querySelectorAll(".error")) box.hidden = true;
  dialog.showModal();
}
for (const button of document.querySelectorAll("[data-close]")) {
  button.addEventListener("click", () => button.closest("dialog").close());
}

function formError(form, message) {
  const box = form.querySelector(".error");
  box.textContent = message;
  box.hidden = false;
}

$("open-password").addEventListener("click", () => openDialog($("password-dialog")));
$("open-shortcuts").addEventListener("click", () => openDialog($("shortcuts-dialog")));
$("open-guide").addEventListener("click", () => openDialog($("guide-dialog")));
$("guide-tip").hidden = localStorage.getItem("mf-guide-dismissed") === "1";
$("guide-tip-open").addEventListener("click", () => openDialog($("guide-dialog")));
$("guide-tip-close").addEventListener("click", () => {
  localStorage.setItem("mf-guide-dismissed", "1");
  $("guide-tip").hidden = true;
});
$("password-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  if (form.new.value !== form.again.value) return formError(form, "The two new passwords differ.");
  try {
    await api("/api/me/password", { method: "POST", body: { current: form.current.value, new: form.new.value } });
    location.href = "/login?changed=1";
  } catch (error) {
    formError(form, error.message);
  }
});

let googleSignIn = false; // whether "Continue with Google" is on; then a user may have no password
let twoStepRequired = false; // MAILFLOW_REQUIRE_2FA asks this person for two-step sign-in: it cannot be turned off

// Two-step sign-in: off → set up (QR code, key, first code) → recovery codes → on (turn off with a code or the password).
function twoStepView(view, data = {}) {
  const dialog = $("two-step-dialog");
  const error = el("p", { class: "error", role: "alert", hidden: true });
  const fail = (message) => { error.textContent = message; error.hidden = false; };
  const close = el("button", { type: "button", class: "btn", onclick: () => dialog.close() }, view === "codes" ? "Done" : "Close");
  let body;
  if (view === "off") {
    // The current password first: a session left open must not let someone else add their phone.
    const password = el("input", { name: "password", type: "password", autocomplete: "current-password", required: true });
    const start = el("button", { type: "submit", class: "btn primary" }, "Set it up");
    const form = el("form", { method: "dialog", onsubmit: async (event) => {
      event.preventDefault();
      start.disabled = true;
      try {
        twoStepView("scan", await api("/api/me/two-step", { method: "POST", body: { password: password.value } }));
      } catch (problem) {
        fail(problem.message);
        start.disabled = false;
      }
    } },
      el("p", { class: "muted", text: "With it on, signing in with your password also asks for a 6-digit code from an authenticator app on your phone (Google Authenticator, Microsoft Authenticator, 1Password, Aegis…). Continue with Google asks for no code here: Google has its own." }),
      el("label", {}, "Your password", password),
      error, el("div", { class: "row-buttons" }, start, close));
    body = [form];
    queueMicrotask(() => password.focus());
  } else if (view === "scan") {
    const code = el("input", { name: "code", autocomplete: "one-time-code", inputmode: "numeric", maxlength: "6", required: true });
    const confirm = el("button", { type: "submit", class: "btn primary" }, "Turn on");
    const form = el("form", { method: "dialog", onsubmit: async (event) => {
      event.preventDefault();
      confirm.disabled = true;
      try {
        const done = await api("/api/me/two-step/confirm", { method: "POST", body: { code: code.value } });
        me.two_step = true;
        twoStepView("codes", done);
      } catch (problem) {
        fail(problem.message);
        confirm.disabled = false;
      }
    } },
      el("p", { class: "muted", text: "Scan this with your authenticator app, then type the code it shows." }),
      el("img", { class: "qr", src: data.qr, alt: "QR code for your authenticator app", width: "185", height: "185" }),
      el("p", { class: "muted small" }, "Or type this key into the app: ", el("code", { class: "secret", text: data.secret })),
      el("label", {}, "Code from the app", code),
      error, el("div", { class: "row-buttons" }, confirm, close));
    body = [form];
    queueMicrotask(() => code.focus());
  } else if (view === "codes") {
    body = [
      el("p", { text: "Two-step sign-in is on. Keep these recovery codes somewhere safe: each one signs you in once if you lose your phone. They are not shown again." }),
      el("ol", { class: "recovery-codes" }, data.recovery_codes.map((code) => el("li", { text: code }))),
      el("div", { class: "row-buttons" }, close)];
  } else if (twoStepRequired) {
    body = [el("p", { class: "muted", text: "On. This server requires two-step sign-in, so it stays on. Lost your phone and recovery codes? An admin can reset it in Settings → Team." }),
      el("div", { class: "row-buttons" }, close)];
  } else {
    const proof = el("input", { name: "proof", type: "password", autocomplete: "current-password", required: true });
    const off = el("button", { type: "submit", class: "btn danger" }, "Turn off");
    const form = el("form", { method: "dialog", onsubmit: async (event) => {
      event.preventDefault();
      off.disabled = true;
      try {
        await api("/api/me/two-step/off", { method: "POST", body: { proof: proof.value } });
        me.two_step = false;
        dialog.close();
        toast("Two-step sign-in is off.");
      } catch (problem) {
        fail(problem.message);
        off.disabled = false;
      }
    } },
      el("p", { class: "muted", text: "On: signing in with your password also asks for a code from your authenticator app." }),
      el("label", {}, "To turn it off: a code from the app, a recovery code, or your password", proof),
      error, el("div", { class: "row-buttons" }, off, close));
    body = [form];
  }
  dialog.replaceChildren(el("h2", { id: "two-step-title", text: "Two-step sign-in" }), ...body);
}
$("open-two-step").addEventListener("click", () => {
  twoStepView(me.two_step ? "on" : "off");
  openDialog($("two-step-dialog"));
});

$("logout").addEventListener("click", async () => {
  try {
    await api("/api/logout", { method: "POST" });
    location.href = "/login";
  } catch (error) {
    // Not signed out on the server: say so rather than show the sign-in page over a live session.
    toast(`Not signed out: ${error.message}`, true);
  }
});
$("sync").addEventListener("click", render);
// --- keyboard ---------------------------------------------------------------

// Single keys as in Gmail, Front and Superhuman. They stay out of the way while typing and
// while a dialog is open; Ctrl/Alt/Cmd combinations belong to the browser.
function typing(target) {
  return target.closest("input, textarea, select, [contenteditable]") !== null;
}

function act(to) {
  if (openEmail && (NEXT_STATUS[openEmail.status] || []).includes(to)) setStatus(openEmail.id, to);
}

// A: take the open email, or let it go if it is yours (an admin uses the menu to give it away).
function takeOrLetGo() {
  if (!openEmail) return;
  const current = assigneeOf(openEmail);
  if (current === null) assign(openEmail.id, me.id);
  else if (current === me.id) assign(openEmail.id, null);
  else toast(`${personName(current)} has it.${me.is_admin ? " Use the menu to give it to someone else." : ""}`);
}

// J past the last email loaded loads the next page first.
async function step(by) {
  let id = neighbour(by);
  if (!id && by > 0 && (await loadMore())) id = neighbour(by);
  if (id) go({ id });
}

const KEYS = {
  j: () => step(1), ArrowDown: () => step(1),
  k: () => step(-1), ArrowUp: () => step(-1),
  e: () => act("done"), w: () => act("waiting"), u: () => act("open"),
  h: () => openEmail && $("snooze-btn") && snoozeMenu($("snooze-btn"), openEmail),
  z: runUndo,
  a: takeOrLetGo,
  r: () => openEmail && openReply(openEmail),
  m: focusComment,
  c: () => openCompose(),
  "/": openSearch,
  "[": () => $("list").querySelector(".collapse-btn")?.click(),
  "?": () => openDialog($("shortcuts-dialog")),
  Escape: () => state().id && go({ id: "" }),
  // 1–5: Open, Later, Done, High priority, Needs reply
  ...Object.fromEntries(KEY_VIEWS.map((view, i) => [String(i + 1), () => go({ view, pill: "all", who: "", topic: "", id: "" })])),
};

document.addEventListener("keydown", (event) => {
  if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing) return;
  if (document.querySelector("dialog[open]") || typing(event.target) || !$("user-menu").hidden || openPopover) return;
  // Settings covers the queue: its keys rest there, and Esc goes back to the inbox.
  if (!$("settings").hidden) {
    if (event.key === "Escape") {
      event.preventDefault();
      closeSettings();
    }
    return;
  }
  const handler = KEYS[event.key];
  if (!handler) return;
  event.preventDefault();
  handler();
});

// --- start ------------------------------------------------------------------

(async () => {
  $("search").value = state().q;
  $("search-box").hidden = !state().q;
  shown = state();
  // The server sends the account, whether Google sign-in is on, and the list and open email when
  // it has them in memory, with the page; what it did not send is loaded now.
  const boot = JSON.parse($("boot").textContent);
  me = boot.me;
  googleSignIn = boot.google;
  twoStepRequired = Boolean(boot.twoStepRequired);
  if (boot.email) {
    emails.set(String(boot.email.id), Promise.resolve(boot.email));
    fetched.add(String(boot.email.id));
  }
  renderUser();
  renderRail();
  let first;
  if (boot.inbox) {
    showInbox(boot.inbox);
    first = renderDetail();
  } else {
    $("list").replaceChildren(...listSkeleton());
    first = render();
  }
  await first;
  setInterval(backgroundRefresh, REFRESH_MS);
  document.addEventListener("visibilitychange", backgroundRefresh);
})();
