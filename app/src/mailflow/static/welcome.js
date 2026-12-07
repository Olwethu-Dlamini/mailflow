"use strict";
// The welcome page's contact form (only on a copy that sells hosting): sent to /api/contact with the
// header every change from MailFlow's own pages carries.

(() => {
  const form = document.getElementById("wl-contact");
  if (!form) return;
  const said = form.querySelector(".wl-contact-said");
  const button = form.querySelector("button[type=submit]");

  function say(text, ok) {
    said.textContent = text;
    said.classList.toggle("ok", ok);
    said.hidden = false;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    const body = Object.fromEntries(["name", "email", "team_size", "message", "website"].map((name) => [name, form.elements[name].value]));
    button.disabled = true;
    try {
      const response = await fetch("/api/contact", {
        method: "POST", credentials: "same-origin",
        headers: { "X-MailFlow": "1", "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        say(data.error || "Your request could not be sent. Write to us by email instead.", false);
        return;
      }
      form.reset();
      say("Thank you: your request is in. We answer by email.", true);
    } catch {
      say("MailFlow could not be reached. Check your connection, or write to us by email.", false);
    } finally {
      button.disabled = false;
    }
  });
})();
