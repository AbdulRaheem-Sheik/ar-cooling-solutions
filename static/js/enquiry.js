// Enquiry form on /enquiry/: prefill from the Enquire link, then send it with enquiry-send.js
// to our own server, which saves it, gives a reference and emails the right team.
(() => {
  const form = document.querySelector("[data-enquiry-form]");
  const dataElement = document.getElementById("enquiry-data");
  if (!form || !dataElement || !window.AREnquiry) return;

  const data = JSON.parse(dataElement.textContent);
  const params = new URLSearchParams(window.location.search);
  const field = (name) => form.elements.namedItem(name);
  const status = document.getElementById("form-status");

  // ---- Prefill from the Enquire link ----------------------------------------------
  const prefill = { category: "category", product_description: "details", comments: "comments" };
  Object.entries(prefill).forEach(([param, name]) => {
    const value = params.get(param);
    if (value) field(name).value = value;
  });

  const key = ["product", "service", "part"].map((kind) => params.get(kind) && `${kind}:${params.get(kind)}`).find(Boolean);
  const item = key ? data.items[key] : null;

  function enquiryType() {
    if (item) return item.kind === "part" ? "spare" : item.kind;
    return data.categoryTypes[field("category").value] || "general";
  }

  function showVariant() {
    const variant = enquiryType() === "service" ? "service" : "default";
    document.querySelectorAll("[data-variant]").forEach((element) => {
      element.hidden = element.dataset.variant !== variant;
    });
    const labels = { service: "Service enquiry", spare: "Spare part enquiry", product: "Product enquiry", general: "General enquiry" };
    document.getElementById("enquiry-eyebrow").textContent = labels[enquiryType()];
  }

  if (item) {
    const card = document.getElementById("enquiry-selected");
    const media = document.getElementById("enquiry-selected-media");
    card.href = item.url;
    document.getElementById("enquiry-selected-name").textContent = item.name;
    document.getElementById("enquiry-selected-meta").textContent = item.meta || "";
    const showIcon = () => {
      const template = document.querySelector(`template[data-icon="${CSS.escape(item.icon)}"]`);
      if (template) {
        media.replaceChildren(template.content.cloneNode(true));
        media.firstElementChild.setAttribute("aria-label", item.name);
      }
    };
    if (item.image) {
      const image = document.createElement("img");
      image.src = item.image;
      image.alt = item.name;
      image.addEventListener("error", showIcon);   // photo missing: fall back to the icon
      media.append(image);
    } else {
      showIcon();
    }
    card.hidden = false;
    document.getElementById("enquiry-default-icon").hidden = true;

    const title = document.getElementById("enquiry-title");
    const name = document.createElement("em");
    name.textContent = item.name;
    title.replaceChildren("Enquire about ", name);
    document.title = `Enquire about ${item.name} | AR Cooling Solutions`;
  }
  showVariant();
  field("category").addEventListener("change", showVariant);

  // ---- Preferred visit time ---------------------------------------------------------
  // The date box is only for "Pick a date". It is visible in the HTML so it works without
  // JavaScript; here it is hidden until needed and limited to today .. 30 days ahead.
  const visitDay = field("visit_day");
  const visitTime = field("visit_time");
  const visitDate = field("visit_date");
  const visitDateWrap = form.querySelector("[data-visit-date]");
  const PICK_A_DATE = "Pick a date";

  // YYYY-MM-DD in the visitor's own time zone. toISOString() would use UTC, which in India
  // gives yesterday's date between midnight and 5:30am.
  function isoLocal(date) {
    const pad = (n) => String(n).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  }

  function daysFromToday(days) {
    const date = new Date();
    date.setDate(date.getDate() + days);
    return date;
  }

  // A hidden field that is required or out of range would block the form with a message the
  // visitor can't see, so the hidden date is always cleared and made optional.
  function syncVisitDate() {
    const picking = visitDay.value === PICK_A_DATE;
    visitDateWrap.hidden = !picking;
    visitDate.required = picking;
    if (!picking) visitDate.value = "";
    visitDate.setCustomValidity("");
  }

  visitDate.min = isoLocal(new Date());
  visitDate.max = isoLocal(daysFromToday(30));
  syncVisitDate();
  visitDay.addEventListener("change", syncVisitDate);
  // Coming back with the Back button, the browser may restore the old choices.
  window.addEventListener("pageshow", syncVisitDate);
  visitDate.addEventListener("invalid", () => {
    if (visitDate.validity.valueMissing) visitDate.setCustomValidity("Choose a date, or pick another day option.");
  });
  ["input", "change"].forEach((type) => visitDate.addEventListener(type, () => {
    visitDate.setCustomValidity("");
    if (visitDate.value && visitDay.value !== PICK_A_DATE) {
      visitDay.value = PICK_A_DATE;
      syncVisitDate();
    }
  }));

  // ---- Submit ---------------------------------------------------------------------
  // The link's item travels with the enquiry, so the server can name it and pick the team.
  // Everything else is sent exactly as the customer left it, prefilled text included.
  field("item").value = key && item ? key : "";

  const buttons = form.querySelectorAll('button[type="submit"]');
  const value = (name) => field(name).value.trim();
  window.AREnquiry.handle(form, {
    status,
    buttons,
    busyButton: form.querySelector('button[value="submit"]'),
    payload: () => ({
      form: "full",
      submission_id: value("submission_id"),
      source_page: window.location.pathname,
      item: value("item"),
      _honey: value("_honey"),
      name: value("name"),
      phone: value("phone"),
      category: value("category"),
      details: value("details"),
      area: value("area"),
      visit_day: value("visit_day"),
      visit_time: value("visit_time"),
      visit_date: value("visit_date"),
      email_address: value("email_address"),
      company: value("company"),
      comments: value("comments"),
    }),
    thanks: () => ({
      name: value("name"),
      about: item ? item.name : value("category"),
      type: enquiryType(),
    }),
  });
})();
