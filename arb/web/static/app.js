// Small helpers on top of htmx. No inline scripts are used (the Content-Security-Policy forbids them).
document.addEventListener("click", function (event) {
  // Expand / collapse a deal's cost breakdown
  var button = event.target.closest("[data-toggle-detail]");
  if (button) {
    var row = document.getElementById(button.getAttribute("data-toggle-detail"));
    if (!row) return;
    var open = !row.hidden;
    if (open) {
      row.hidden = true;
      button.setAttribute("aria-expanded", "false");
      button.textContent = "Breakdown";
      event.preventDefault();
      event.stopPropagation();
    } else {
      row.hidden = false;
      button.setAttribute("aria-expanded", "true");
      button.textContent = "Close";
      if (row.getAttribute("data-loaded") === "1") {
        event.preventDefault();
        event.stopPropagation();
      } else {
        row.setAttribute("data-loaded", "1");
      }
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
