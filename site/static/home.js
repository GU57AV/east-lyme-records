// Home page: switch the board grades between the scorecard's periods (last 12 months, since 2024). Remembered.
(function () {
  "use strict";
  const tabs = document.querySelectorAll(".ptab");
  if (!tabs.length) return;
  function show(i) {
    tabs.forEach((t) => t.setAttribute("aria-pressed", t.dataset.period === i ? "true" : "false"));
    document.querySelectorAll(".sc").forEach((s) => { s.hidden = s.dataset.period !== i; });
    try { localStorage.setItem("elr-period", i); } catch (e) { /* private mode */ }
  }
  tabs.forEach((t) => t.addEventListener("click", () => show(t.dataset.period)));
  let saved = null;
  try { saved = localStorage.getItem("elr-period"); } catch (e) { /* private mode */ }
  if (saved && document.querySelector('.ptab[data-period="' + saved + '"]')) show(saved);
})();
