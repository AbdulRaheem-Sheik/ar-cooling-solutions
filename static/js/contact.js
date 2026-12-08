// Quick enquiry form in the contact section. Sending, duplicate protection, error messages and
// analytics are shared with the full form: see enquiry-send.js.
(() => {
  const form = document.querySelector("[data-contact-form]");
  if (!form || !window.AREnquiry) return;

  const value = (name) => form.elements.namedItem(name).value.trim();
  const button = form.querySelector('button[type="submit"]');

  window.AREnquiry.handle(form, {
    status: form.querySelector("[data-contact-status]"),
    buttons: [button],
    busyButton: button,
    // Exactly what the customer typed; the server checks it, picks the team and saves it.
    payload: () => ({
      form: "quick",
      submission_id: value("submission_id"),
      source_page: value("source_page"),
      _honey: value("_honey"),
      name: value("name"),
      phone: value("phone"),
      email_address: value("email_address"),
      topic: value("topic"),
      message: value("message"),
    }),
    thanks: () => ({
      name: value("name"),
      about: value("topic") === "Other" ? "" : form.elements.namedItem("topic").selectedOptions[0].textContent,
      type: { Service: "service", Product: "product", "Spare part": "spare", AMC: "service" }[value("topic")] || "general",
    }),
  });
})();
