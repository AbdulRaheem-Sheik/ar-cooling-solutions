// Shared by both enquiry forms (contact.js: home page quick enquiry; enquiry.js: /enquiry/).
// Sends the form to our own server (/enquiry/submit/), which saves it and gives a reference
// before anything is emailed. The customer only sees "received" after that answer. On any
// problem the form keeps everything that was typed and shows how to call or WhatsApp instead.
window.AREnquiry = (() => {
  const COUNTED_TYPES = ["product", "service", "spare", "general"];

  // One ID per filled-in form. Sending the same form again (double tap, or "Try again" after
  // a dropped connection) reuses it, so the server recognises the repeat and returns the
  // first reference instead of saving a second enquiry.
  function newSubmissionId() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    const bytes = new Uint8Array(16);
    (window.crypto || window.msCrypto).getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  }

  function prepare(form) {
    const id = form.elements.namedItem("submission_id");
    if (!id.value) id.value = newSubmissionId();
    // Back from the thank-you page can restore this page as it was left; a new enquiry from
    // it must not reuse the old ID (it would get the old reference back).
    window.addEventListener("pageshow", (event) => {
      if (event.persisted) id.value = newSubmissionId();
    });
    const source = form.elements.namedItem("source_page");
    if (source) source.value = window.location.pathname;
  }

  // POST the enquiry. Resolves to the server's answer, or {network: true} when no answer came
  // (offline, timeout): then it isn't known whether it was saved, and trying again is safe.
  async function send(url, payload) {
    const controller = window.AbortController ? new AbortController() : null;
    const timer = controller && setTimeout(() => controller.abort(), 30000);
    try {
      const response = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(payload),
        signal: controller ? controller.signal : undefined,
      });
      const result = await response.json().catch(() => ({}));
      result.status = response.status;
      result.ok = response.ok && result.ok === true && !!result.reference;
      return result;
    } catch {
      return { ok: false, network: true };
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  function clearErrors(form, status) {
    form.querySelectorAll(".field-error").forEach((element) => element.remove());
    form.querySelectorAll("[aria-invalid]").forEach((element) => {
      element.removeAttribute("aria-invalid");
      element.removeAttribute("aria-describedby");
    });
    status.hidden = true;
    status.replaceChildren();
  }

  // Message box above the form: what went wrong, what to do, and a call / WhatsApp way out.
  function showProblem(form, status, result) {
    clearErrors(form, status);
    let text;
    if (result.network) {
      text = "We couldn't reach our server, so we can't confirm your enquiry was received. Your details are still in the form: please check your connection and press the button again (it won't be sent twice).";
    } else if (result.errors && Object.keys(result.errors).length) {
      text = "Please check the highlighted details and send again.";
      let first = null;
      Object.entries(result.errors).forEach(([name, message]) => {
        const input = form.elements.namedItem(name);
        if (!input || !input.insertAdjacentElement) return;
        const note = document.createElement("p");
        note.className = "field-error";
        note.id = `${input.id || name}-error`;
        note.textContent = message;
        input.setAttribute("aria-invalid", "true");
        input.setAttribute("aria-describedby", note.id);
        input.insertAdjacentElement("afterend", note);
        first = first || input;
      });
      if (first) first.focus({ preventScroll: true });
    } else {
      text = result.message || "Sorry, we couldn't save your enquiry just now. Your details are still in the form: please try again in a minute.";
    }
    const message = document.createElement("p");
    message.textContent = text;
    const ways = document.createElement("p");
    const call = document.createElement("a");
    call.href = form.dataset.phoneHref;
    call.textContent = `Call ${form.dataset.phone}`;
    const whatsapp = document.createElement("a");
    whatsapp.href = form.dataset.whatsapp;
    whatsapp.target = "_blank";
    whatsapp.rel = "noopener noreferrer";
    whatsapp.textContent = "WhatsApp us";
    ways.append("In a hurry? ", call, " or ", whatsapp, ".");
    status.replaceChildren(message, ways);
    status.hidden = false;
    status.scrollIntoView({ block: "center", behavior: "smooth" });
  }

  // Count the accepted enquiry in Google Analytics (fixed words only: which form and the kind
  // of enquiry, never what was typed), then run next(). Waits for Google at most 1 second and
  // not at all if the tag didn't load. Each submission is counted once, even if the customer
  // comes Back and the server answers "already received".
  function countAccepted(details, submissionId, next) {
    let done = false;
    const go = () => { if (!done) { done = true; next(); } };
    let counted = [];
    try { counted = JSON.parse(sessionStorage.getItem("ar-enquiry-counted") || "[]"); } catch { /* blocked */ }
    const type = COUNTED_TYPES.includes(details.enquiry_type) ? details.enquiry_type : "general";
    if (counted.includes(submissionId) || typeof gtag !== "function" || !window.google_tag_manager) return go();
    try { sessionStorage.setItem("ar-enquiry-counted", JSON.stringify(counted.concat(submissionId).slice(-20))); } catch { /* blocked */ }
    setTimeout(go, 1000);   // the real guarantee: event_callback may never come through GTM
    try {
      gtag("event", "enquiry_sent", { enquiry_form: details.enquiry_form, enquiry_type: type, event_callback: go, event_timeout: 1000 });
    } catch {
      go();
    }
  }

  // The thank-you page shows the name, topic and reference from here (this tab only).
  function rememberForThanks(details) {
    try { sessionStorage.setItem("ar-enquiry", JSON.stringify(details)); } catch { /* blocked: generic page */ }
  }

  // Wire a form: block double taps, send, then thank-you page or problem message.
  function handle(form, { status, buttons, busyButton, payload, thanks }) {
    prepare(form);
    const idle = busyButton.innerHTML;
    const setBusy = (busy) => {
      buttons.forEach((button) => { button.disabled = busy; });
      if (busy) busyButton.textContent = "Sending…";
      else busyButton.innerHTML = idle;
    };
    window.addEventListener("pageshow", (event) => { if (event.persisted) setBusy(false); });
    let sending = false;

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (sending) return;   // a second tap while the first is on its way does nothing
      if (!form.reportValidity()) return;
      sending = true;
      setBusy(true);
      clearErrors(form, status);
      const body = payload();
      const result = await send(form.action, body);
      if (!result.ok) {
        sending = false;
        setBusy(false);
        showProblem(form, status, result);
        return;
      }
      const details = thanks(result);
      rememberForThanks({ ...details, reference: result.reference });
      countAccepted({ enquiry_form: body.form, enquiry_type: result.enquiry_type }, body.submission_id, () => {
        const url = new URL(form.dataset.thanksUrl, window.location.href);
        url.searchParams.set("ref", result.reference);
        window.location.href = url.toString();
      });
    });
  }

  return { handle };
})();
