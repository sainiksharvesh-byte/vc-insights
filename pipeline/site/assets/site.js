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

  // Lists with their own filters: chips (.chips[data-for]) and text boxes (input.lf[data-for]).
  var lists = {};
  function applyFor(id) {
    var st = lists[id], ul = document.getElementById(id);
    if (!ul) return;
    ul.querySelectorAll(":scope > li, :scope > tr").forEach(function (li) {
      var ok = (!st.k || li.getAttribute("data-k") === st.k) && (!st.q || li.textContent.toLowerCase().indexOf(st.q) !== -1)
               && !(li.dataset && li.dataset.hideInd);
      li.style.display = ok ? "" : "none";
    });
  }
  document.querySelectorAll(".chips[data-for]").forEach(function (box) {
    var id = box.getAttribute("data-for");
    lists[id] = lists[id] || { k: "", q: "" };
    box.querySelectorAll(".chip").forEach(function (c) {
      c.addEventListener("click", function () {
        box.querySelectorAll(".chip").forEach(function (o) { o.classList.remove("on"); });
        c.classList.add("on");
        lists[id].k = c.getAttribute("data-k");
        applyFor(id);
      });
    });
  });
  document.querySelectorAll("input.lf[data-for]").forEach(function (inp) {
    var id = inp.getAttribute("data-for");
    lists[id] = lists[id] || { k: "", q: "" };
    inp.addEventListener("input", function () { lists[id].q = inp.value.trim().toLowerCase(); applyFor(id); });
  });

  // Industry dropdowns (select.indf[data-for]) filter rows by their data-ind.
  document.querySelectorAll("select.indf[data-for]").forEach(function (sel) {
    var id = sel.getAttribute("data-for");
    lists[id] = lists[id] || { k: "", q: "" };
    sel.addEventListener("change", function () {
      var v = sel.value, body = document.getElementById(id);
      body.querySelectorAll(":scope > tr").forEach(function (tr) {
        tr.dataset.hideInd = v && tr.getAttribute("data-ind") !== v ? "1" : "";
      });
      applyFor(id);
    });
  });

  // Sortable tables: click a header with data-sort ("n" numbers, "t" text); cells may carry data-v.
  document.querySelectorAll("table.sortable").forEach(function (tb) {
    tb.querySelectorAll("th[data-sort]").forEach(function (th, i) {
      th.style.cursor = "pointer";
      th.title = "Sort";
      th.addEventListener("click", function () {
        var body = tb.tBodies[0], num = th.getAttribute("data-sort") === "n";
        var dir = th.getAttribute("data-dir") === "desc" ? "asc" : "desc";
        tb.querySelectorAll("th[data-sort]").forEach(function (o) { o.removeAttribute("data-dir"); });
        th.setAttribute("data-dir", dir);
        var idx = Array.prototype.indexOf.call(th.parentNode.children, th);
        var rows = Array.prototype.slice.call(body.rows);
        rows.sort(function (a, b) {
          var x = a.cells[idx], y = b.cells[idx];
          var u = x.getAttribute("data-v") || x.textContent.trim(), w = y.getAttribute("data-v") || y.textContent.trim();
          var r = num ? (parseFloat(u) || 0) - (parseFloat(w) || 0) : u.localeCompare(w);
          return dir === "desc" ? -r : r;
        });
        rows.forEach(function (r) { body.appendChild(r); });
      });
    });
  });

  // Older pages: one list (#list) with chips (data-k) + optional search box.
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
