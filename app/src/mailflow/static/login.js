"use strict";

const form = document.getElementById("login-form");
const notice = document.getElementById("login-error");
const toggle = form.querySelector(".pw-toggle");
const title = document.querySelector(".auth-card h1");
const subtitle = document.querySelector(".auth-card > .muted");
// The parts of the card each step shows; everything else is hidden while it is on.
const STEPS = ["login-form", "code-form", "enrol-form", "recovery", "forgot-form", "reset-form"];
const googleParts = [...document.querySelectorAll("[data-google]")].filter((part) => !part.hidden);
const resetParts = [...document.querySelectorAll("[data-reset]")].filter((part) => !part.hidden);
let challenge = ""; // after a right password, when a code (or setting two-step sign-in up) must follow

// Codes the server puts on /login after a Google sign-in that did not work out.
const GOOGLE_ERRORS = {
  google_denied: "Google sign-in was cancelled.",
  google_state: "That Google sign-in expired or was started in another tab. Try again.",
  google_failed: "Google sign-in did not work. Try again, or use your password.",
  google_no_account: "That Google account cannot open MailFlow. Ask an admin to add your email address, or sign in with your password (Google links itself only for Gmail and Google Workspace addresses).",
  google_busy: "Too many sign-ins at once. Try again in a moment.",
};

function show(message, ok = false) {
  notice.textContent = message;
  notice.classList.toggle("ok", ok);
  notice.hidden = false;
}

function step(id, heading) {
  for (const part of STEPS) document.getElementById(part).hidden = part !== id;
  const signingIn = id === "login-form";
  for (const part of [...googleParts, ...resetParts, subtitle]) part.hidden = !signingIn;
  document.getElementById("back-to-sign-in").hidden = signingIn || id === "recovery";
  title.textContent = heading;
  notice.hidden = true;
  document.getElementById(id).querySelector("input")?.focus();
}

// POST to the API; the answer's body, or an Error carrying the server's message.
async function post(path, body) {
  let response;
  try {
    response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-MailFlow": "1" },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error("MailFlow could not be reached. Check your connection.");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "That did not work. Try again.");
  return data;
}

// Run a form's request with its button busy; errors show in the notice.
async function run(target, working, request) {
  const button = target.querySelector("button[type=submit]");
  const before = button.textContent;
  button.disabled = true;
  button.textContent = working;
  notice.hidden = true;
  try {
    await request();
  } catch (error) {
    show(error.message);
  }
  button.disabled = false;
  button.textContent = before;
}

const query = new URLSearchParams(location.search);
if (query.get("changed") === "1") show("Password changed. Sign in with the new one.", true);
if (query.get("reset") === "1") show("New password set. Sign in with it.", true);
const googleError = query.get("error");
if (Object.hasOwn(GOOGLE_ERRORS, googleError ?? "")) show(GOOGLE_ERRORS[googleError]);
if (query.has("changed") || query.has("reset") || query.has("error")) history.replaceState(null, "", "/login");

toggle.addEventListener("click", () => {
  const showing = form.password.type === "text";
  form.password.type = showing ? "password" : "text";
  toggle.textContent = showing ? "Show" : "Hide";
  toggle.setAttribute("aria-pressed", String(!showing));
  toggle.setAttribute("aria-label", showing ? "Show password" : "Hide password");
  form.password.focus();
});

async function startEnrol() {
  const setup = await post("/api/login/enrol", { challenge });
  const enrol = document.getElementById("enrol-form");
  enrol.querySelector(".qr").src = setup.qr;
  enrol.querySelector(".secret").textContent = setup.secret;
  step("enrol-form", "Set up two-step sign-in");
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = form.querySelector("button[type=submit]");
  button.disabled = true;
  button.textContent = "Signing in…";
  notice.hidden = true;
  try {
    const answer = await post("/api/login", { email: form.email.value, password: form.password.value });
    if (!answer.step) {
      location.href = "/";
      return;
    }
    challenge = answer.challenge;
    form.password.value = "";
    if (answer.step === "code") step("code-form", "Two-step sign-in");
    else await startEnrol();
  } catch (error) {
    show(error.message);
    form.password.value = "";
    form.password.focus();
  }
  button.disabled = false;
  button.textContent = "Sign in";
});

document.getElementById("code-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const target = event.target;
  run(target, "Checking…", async () => {
    await post("/api/login/code", { challenge, code: target.code.value });
    location.href = "/";
  }).then(() => { target.code.value = ""; target.code.focus(); });
});

document.getElementById("enrol-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const target = event.target;
  run(target, "Checking…", async () => {
    const done = await post("/api/login/enrol/confirm", { challenge, code: target.code.value });
    document.querySelector(".recovery-codes").replaceChildren(...done.recovery_codes.map((code) => {
      const item = document.createElement("li");
      item.textContent = code;
      return item;
    }));
    step("recovery", "Save your recovery codes");
  });
});

document.getElementById("forgot-open").addEventListener("click", () => {
  document.getElementById("forgot-form").email.value = form.email.value;
  step("forgot-form", "Forgot password");
});

document.getElementById("forgot-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const target = event.target;
  run(target, "Sending…", async () => {
    await post("/api/password/forgot", { email: target.email.value });
    show("If that address has an account here, a link to set a new password is on its way. Check your inbox (and spam).", true);
  });
});

// A reset link: /reset#<token>. The token stays in this page only (the #part never reaches a server).
const resetToken = location.pathname === "/reset" ? location.hash.slice(1) : "";
if (location.pathname === "/reset") {
  history.replaceState(null, "", "/reset");
  step("reset-form", "Set a new password");
  if (!resetToken) show("This reset link is incomplete. Copy the whole link from the email, or ask for a new one.");
}

document.getElementById("reset-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const target = event.target;
  if (target.password.value !== target.again.value) {
    show("The two passwords differ.");
    return;
  }
  run(target, "Saving…", async () => {
    await post("/api/password/reset", { token: resetToken, password: target.password.value });
    location.href = "/login?reset=1";
  });
});
