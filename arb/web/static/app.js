// Small helpers on top of htmx. No inline scripts are used (the Content-Security-Policy forbids them).
document.addEventListener("click", function (event) {
  // Open / close a deal's details. "Contact supplier" opens the same panel and jumps to the outreach section.
  var button = event.target.closest("[data-toggle-detail]");
  if (button) {
    var rowId = button.getAttribute("data-toggle-detail");
    var row = document.getElementById(rowId);
    if (!row) return;
    var wantsOutreach = button.getAttribute("data-focus") === "outreach";
    var detailsButton = document.querySelector('[data-toggle-detail="' + rowId + '"]:not([data-focus])');
    var isOpen = !row.hidden;
    var loaded = row.getAttribute("data-loaded") === "1";
    var stop = function () { event.preventDefault(); event.stopPropagation(); };
    if (isOpen && !wantsOutreach) {            // "Details" on an open row closes it
      row.hidden = true;
      if (detailsButton) { detailsButton.setAttribute("aria-expanded", "false"); detailsButton.textContent = "Details"; }
      stop();
      return;
    }
    row.hidden = false;
    if (detailsButton) { detailsButton.setAttribute("aria-expanded", "true"); detailsButton.textContent = "Close"; }
    if (wantsOutreach) row.setAttribute("data-focus", "outreach");
    if (loaded) {                               // already fetched: no second request
      stop();
      showOutreach(row);
    } else {
      row.setAttribute("data-loaded", "1");     // let htmx fetch it; afterSwap scrolls to the outreach section
    }
    return;
  }
  // Copy text (email drafts)
  var copy = event.target.closest("[data-copy]");
  if (copy) {
    var source = document.querySelector(copy.getAttribute("data-copy"));
    if (source && navigator.clipboard) {
      navigator.clipboard.writeText(source.value || source.textContent).then(function () {
        var label = copy.textContent;
        copy.textContent = "Copied";
        setTimeout(function () { copy.textContent = label; }, 1500);
      });
    }
  }
  // Fill a form from an example link
  var fill = event.target.closest("[data-fill]");
  if (fill) {
    event.preventDefault();
    var values = JSON.parse(fill.getAttribute("data-fill"));
    Object.keys(values).forEach(function (name) {
      var input = document.querySelector('[name="' + name + '"]');
      if (input) input.value = values[name];
    });
  }
}, true);

// Submit filter forms as soon as a select changes
document.addEventListener("change", function (event) {
  var form = event.target.closest("form[data-autosubmit]");
  if (form && event.target.tagName === "SELECT") form.requestSubmit();
});

// htmx: show server error text instead of failing silently
document.addEventListener("htmx:responseError", function (event) {
  var target = event.detail.target;
  if (target && event.detail.xhr && event.detail.xhr.responseText) {
    target.innerHTML = event.detail.xhr.responseText;
  }
});

// After a deal's details load, jump to the supplier outreach section if that is what was asked for
function showOutreach(row) {
  if (row.getAttribute("data-focus") !== "outreach") return;
  row.removeAttribute("data-focus");
  var section = row.querySelector("[data-outreach]");
  if (!section) return;
  // wait a moment so the freshly inserted panel has its final position, then jump straight to it
  setTimeout(function () {
    section.scrollIntoView({ block: "center" });
    section.classList.add("is-target");
    setTimeout(function () { section.classList.remove("is-target"); }, 1600);
  }, 30);
}
document.addEventListener("htmx:afterSettle", function (event) {
  var row = event.detail.target && event.detail.target.closest ? event.detail.target.closest("tr.detail-row") : null;
  if (row) showOutreach(row);
});

// Close the "More filters" panel when clicking elsewhere
document.addEventListener("click", function (event) {
  document.querySelectorAll("details.more[open]").forEach(function (panel) {
    if (!panel.contains(event.target)) panel.removeAttribute("open");
  });
});
