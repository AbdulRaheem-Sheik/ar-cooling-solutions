/* HVAC calculators: shows and hides fields, sends the inputs to the server and shows the
   result it sends back. There are no formulas or unit conversions here on purpose: every
   number is calculated on the server (hvac/ in the project), so the answer is the same with
   or without JavaScript. */
(function () {
  "use strict";

  // ---- Calculator list: search box --------------------------------------------------------
  const index = document.querySelector("[data-calc-index]");
  if (index) {
    const search = index.querySelector("[data-calc-search]");
    const empty = index.querySelector("[data-calc-empty]");
    search.hidden = false;
    search.addEventListener("input", () => {
      const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
      let shown = 0;
      index.querySelectorAll("[data-calc-group]").forEach((group) => {
        let inGroup = 0;
        group.querySelectorAll("[data-calc-card]").forEach((card) => {
          const match = words.every((w) => card.dataset.keywords.includes(w));
          card.hidden = !match;
          inGroup += match ? 1 : 0;
        });
        group.hidden = inGroup === 0;
        shown += inGroup;
      });
      empty.hidden = shown > 0;
    });
  }

  // ---- One calculator -------------------------------------------------------------------------
  const form = document.querySelector("[data-calc-form]");
  if (!form) return;
  const config = JSON.parse(form.querySelector("[data-calc-fields]").textContent);
  const results = document.querySelector("[data-calc-results]");
  const errorBox = form.querySelector("[data-calc-errors]");
  const wrapper = (name) => form.querySelector(`[data-field="${name}"]`);

  function mode() {
    const checked = form.querySelector("input[name=_mode]:checked");
    return checked ? checked.value : "quick";
  }

  // A field is used when it belongs to the mode and the field it depends on is used and has
  // one of the listed values: the same rule as active_fields() on the server.
  function isActive(name, seen) {
    const field = config.fields[name];
    if (!field || !field.modes.includes(mode())) return false;
    if (!field.show_if) return true;
    const [other, ...allowed] = field.show_if;
    if ((seen || []).includes(other) || !isActive(other, [...(seen || []), name])) return false;
    const control = form.elements[other];
    return control ? allowed.includes(control.value) : false;
  }

  function refresh() {
    Object.keys(config.fields).forEach((name) => {
      const box = wrapper(name);
      if (box) box.hidden = !isActive(name);
    });
    form.querySelectorAll("[data-calc-section]").forEach((section) => {
      section.hidden = !section.querySelector("[data-field]:not([hidden])");
    });
  }

  // Switching to Imperial picks the Imperial unit for empty fields only, so a number already
  // typed is never silently reinterpreted in a different unit.
  function applySystem() {
    const imperial = form.querySelector("input[name=_system]:checked")?.value === "imperial";
    form.querySelectorAll("select[data-unit-kind]").forEach((select) => {
      const input = form.elements[select.name.replace(/__unit$/, "")];
      if (input && input.value.trim() !== "") return;
      const wanted = imperial ? config.imperial[select.dataset.unitKind] : select.options[0].value;
      if (wanted && [...select.options].some((o) => o.value === wanted)) select.value = wanted;
    });
  }

  form.addEventListener("change", (event) => {
    if (event.target.name === "_system") applySystem();
    refresh();
  });

  function clearErrors() {
    errorBox.hidden = true;
    errorBox.textContent = "";
    form.querySelectorAll("[data-error-for]").forEach((p) => { p.hidden = true; p.textContent = ""; });
    form.querySelectorAll("[aria-invalid]").forEach((el) => el.removeAttribute("aria-invalid"));
  }

  function showErrors(message, errors) {
    errorBox.hidden = false;
    errorBox.innerHTML = "";
    const title = document.createElement("p");
    title.textContent = message || "Please check the highlighted inputs.";
    errorBox.append(title);
    let first = null;
    Object.entries(errors || {}).forEach(([name, text]) => {
      const p = form.querySelector(`[data-error-for="${name}"]`);
      if (p && !p.parentElement.closest("[hidden]")) {
        p.textContent = text;
        p.hidden = false;
        const input = form.elements[name];
        if (input && input.setAttribute) input.setAttribute("aria-invalid", "true");
        first = first || input;
      } else {
        const li = document.createElement("li");
        li.textContent = text;
        errorBox.append(li);
      }
    });
    (first && first.focus ? first : errorBox).focus?.();
    errorBox.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  function wireResult() {
    const print = results.querySelector("[data-calc-print]");
    const share = results.querySelector("[data-calc-share]");
    if (print) { print.hidden = false; print.addEventListener("click", () => window.print()); }
    if (share && navigator.clipboard) {
      share.hidden = false;
      share.addEventListener("click", () => {
        navigator.clipboard.writeText(window.location.href).then(() => { share.textContent = "Link copied"; });
      });
    }
  }
  wireResult();
  // Print / Save as PDF should include the working, even if a section was folded away.
  window.addEventListener("beforeprint", () => results.querySelectorAll("details").forEach((d) => { d.open = true; }));

  // Only the fields in use are sent, as typed; the server checks and converts them.
  function collect() {
    const data = {};
    new FormData(form).forEach((value, key) => {
      const name = key.replace(/__unit$/, "");
      if (key.startsWith("_") || !(name in config.fields) || isActive(name)) data[key] = value;
    });
    return data;
  }

  let busy = false;
  form.addEventListener("submit", (event) => {
    if (!window.fetch) return;   // old browser: the page calculates it instead
    event.preventDefault();
    if (busy) return;
    busy = true;
    clearErrors();
    const data = collect();
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    fetch(form.dataset.api, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(data),
    })
      .then((response) => response.json().then((body) => ({ status: response.status, body })))
      .then(({ body }) => {
        if (!body.ok) {
          showErrors(body.message, body.errors);
          return;
        }
        results.innerHTML = body.html;
        wireResult();
        // The address now holds the inputs, so it can be shared, bookmarked or reloaded.
        const query = new URLSearchParams(data);
        query.set("_calc", "1");
        history.replaceState(null, "", `${window.location.pathname}?${query}#results`);
        if (window.matchMedia("(max-width: 1000px)").matches) results.scrollIntoView({ behavior: "smooth" });
        if (window.dataLayer) window.dataLayer.push({ event: "hvac_calculate", calculator: body.result.slug });
      })
      .catch(() => {
        showErrors("Couldn't reach the server. Please check your connection and try again.", {});
      })
      .finally(() => { busy = false; button.disabled = false; });
  });

  refresh();
})();
