// Tooltips for chart marks (hover and keyboard focus) and the filters on list pages.
(function () {
  var tip = document.getElementById("tip");
  function show(el, x, y) {
    tip.textContent = el.getAttribute("data-tip");
    tip.classList.add("on");
    var w = tip.offsetWidth;
    tip.style.left = Math.min(x + 12, window.innerWidth - w - 8) + "px";
    tip.style.top = (y - 34) + "px";
  }
  document.addEventListener("mousemove", function (e) {
    var el = e.target.closest && e.target.closest("[data-tip]");
    if (el) show(el, e.clientX, e.clientY); else tip.classList.remove("on");
  });
  document.addEventListener("focusin", function (e) {
    var el = e.target.closest && e.target.closest("[data-tip]");
    if (!el) return;
    var r = el.getBoundingClientRect();
    show(el, r.left + r.width / 2, r.top);
  });
  document.addEventListener("focusout", function () { tip.classList.remove("on"); });

  // List filters: chips (data-k) + optional search box.
  var list = document.getElementById("list");
  if (!list) return;
  var kind = "", q = document.getElementById("q"), count = document.getElementById("count");
  function apply() {
    var text = q ? q.value.trim().toLowerCase() : "", n = 0;
    list.querySelectorAll("[data-k]").forEach(function (item) {
      var ok = (!kind || item.getAttribute("data-k") === kind) &&
               (!text || item.textContent.toLowerCase().indexOf(text) !== -1);
      item.style.display = ok ? "" : "none";
      if (ok) n++;
    });
    if (count) count.textContent = n + " shown";
  }
  document.querySelectorAll(".chip").forEach(function (c) {
    c.addEventListener("click", function () {
      document.querySelectorAll(".chip").forEach(function (o) { o.classList.remove("on"); });
      c.classList.add("on");
      kind = c.getAttribute("data-k");
      apply();
    });
  });
  if (q) q.addEventListener("input", apply);
  apply();
})();
