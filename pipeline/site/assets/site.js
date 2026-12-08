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

// Company profile tabs: one panel at a time, remembered in the address (#t-financials).
(function () {
  var tabs = document.querySelector("nav.tabs");
  if (!tabs) return;
  document.documentElement.classList.add("js");
  function sel(id) {
    tabs.querySelectorAll("a[data-tab]").forEach(function (a) { a.classList.toggle("on", a.getAttribute("data-tab") === id); });
    document.querySelectorAll(".tabpanel").forEach(function (p) { p.classList.toggle("on", p.getAttribute("data-tab") === id); });
  }
  tabs.addEventListener("click", function (e) {
    var a = e.target.closest("a[data-tab]");
    if (!a) return;
    e.preventDefault();
    sel(a.getAttribute("data-tab"));
    history.replaceState(null, "", "#t-" + a.getAttribute("data-tab"));
  });
  var h = location.hash.replace("#t-", "");
  var first = tabs.querySelector("a[data-tab]");
  sel(document.querySelector('.tabpanel[data-tab="' + h + '"]') ? h : first.getAttribute("data-tab"));
})();

// Screener: filters on row data attributes, a live count, a column picker and CSV download.
(function () {
  document.querySelectorAll("form.screen[data-for]").forEach(function (form) {
    var id = form.getAttribute("data-for"), body = document.getElementById(id);
    if (!body) return;
    var table = body.closest("table"), rows = Array.prototype.slice.call(body.rows);
    var count = document.querySelector('[data-count-for="' + id + '"]');
    var timer = null;
    function tests() {
      var out = [];
      form.querySelectorAll("[data-f]").forEach(function (inp) {
        var f = inp.getAttribute("data-f"), op = inp.getAttribute("data-op") || "eq";
        var v = inp.type === "checkbox" ? (inp.checked ? "1" : "") : inp.value.trim();
        if (!v) return;
        var lv = v.toLowerCase(), nv = parseFloat(v);
        out.push(function (tr) {
          var x = tr.getAttribute("data-" + f) || "";
          if (op === "text") return tr.textContent.toLowerCase().indexOf(lv) !== -1;
          if (op === "min") return x !== "" && parseFloat(x) >= nv;
          if (op === "max") return x !== "" && parseFloat(x) <= nv;
          if (op === "flag") return x !== "" && x !== "0";
          if (op === "sign") return x !== "" && (v === "pos" ? parseFloat(x) >= 0 : parseFloat(x) < 0);
          return x === v;
        });
      });
      return out;
    }
    function apply() {
      var t = tests(), n = 0;
      rows.forEach(function (tr) {
        var ok = t.every(function (fn) { return fn(tr); });
        tr.style.display = ok ? "" : "none";
        if (ok) n++;
      });
      if (count) count.textContent = n.toLocaleString() + " of " + rows.length.toLocaleString() + " " + (form.getAttribute("data-noun") || "companies");
    }
    form.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(apply, 120); });
    form.addEventListener("change", apply);
    form.addEventListener("submit", function (e) { e.preventDefault(); });
    form.addEventListener("reset", function () { setTimeout(apply, 0); });
    apply();

    // column picker
    var cols = document.querySelector('[data-cols-for="' + id + '"]');
    var heads = table.tHead.rows[0].cells, style = document.createElement("style");
    document.head.appendChild(style);
    var hidden = {};
    function paint() {
      style.textContent = Object.keys(hidden).filter(function (k) { return hidden[k]; }).map(function (k) {
        return "#" + table.id + " tr > :nth-child(" + k + "){display:none}";
      }).join("\n");
    }
    if (!table.id) table.id = "tbl-" + id;
    if (cols) {
      Array.prototype.forEach.call(heads, function (th, i) {
        if (i === 0) return;
        var l = document.createElement("label"), c = document.createElement("input");
        c.type = "checkbox"; c.checked = true;
        c.addEventListener("change", function () { hidden[i + 1] = !c.checked; paint(); });
        l.appendChild(c); l.appendChild(document.createTextNode(" " + th.textContent.replace(/[↕↓↑]/g, "").trim()));
        cols.appendChild(l);
      });
    }

    // CSV of the rows on screen
    var btn = document.querySelector('[data-csv-for="' + id + '"]');
    if (btn) btn.addEventListener("click", function () {
      function cell(td) {
        var first = td.firstElementChild && td.firstElementChild.tagName === "A" ? td.firstElementChild : null;
        var txt = (first ? first.textContent : (td.childNodes[0] ? td.childNodes[0].textContent : td.textContent)) || "";
        return '"' + txt.trim().replace(/"/g, '""') + '"';
      }
      var out = [Array.prototype.map.call(heads, function (th) { return '"' + th.textContent.replace(/[↕↓↑]/g, "").trim() + '"'; }).join(",")];
      rows.forEach(function (tr) { if (tr.style.display !== "none") out.push(Array.prototype.map.call(tr.cells, cell).join(",")); });
      var a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([out.join("\n")], { type: "text/csv" }));
      a.download = (id === "ct" ? "companies" : id) + ".csv";
      a.click();
    });
  });

  // Watchlist: starred products and companies, kept in this browser (localStorage) only.
  var WL = "vci-watchlist";
  function wlGet() { try { return JSON.parse(localStorage.getItem(WL) || "[]"); } catch (e) { return []; } }
  function wlSet(v) { try { localStorage.setItem(WL, JSON.stringify(v)); } catch (e) {} }
  var rootHref = (document.querySelector("a.brand") || {}).getAttribute ? document.querySelector("a.brand").getAttribute("href").replace("index.html", "") : "";
  document.querySelectorAll("button.watch[data-watch]").forEach(function (btn) {
    var key = btn.getAttribute("data-watch");
    function paint() {
      var on = wlGet().some(function (x) { return x.key === key; });
      btn.setAttribute("aria-pressed", on ? "true" : "false");
      btn.textContent = on ? "★ Watching" : "☆ Watch";
    }
    btn.addEventListener("click", function () {
      var list = wlGet(), i = list.findIndex(function (x) { return x.key === key; });
      if (i >= 0) list.splice(i, 1);
      else list.unshift({ key: key, name: btn.getAttribute("data-name"), href: btn.getAttribute("data-href"), at: new Date().toISOString().slice(0, 10) });
      wlSet(list); paint();
    });
    paint();
  });
  var box = document.getElementById("watchlist");
  function wlRender() {
    if (!box) return;
    var list = wlGet();
    if (!list.length) { box.innerHTML = '<p class="muted">Nothing starred yet. Open any product or company and press ☆ Watch.</p>'; return; }
    var groups = { p: "Products", c: "Companies" }, html = "";
    ["p", "c"].forEach(function (g) {
      var items = list.filter(function (x) { return x.key.charAt(0) === g; });
      if (!items.length) return;
      html += "<h3>" + groups[g] + " (" + items.length + ")</h3><ul class=\"plain wl\">";
      items.forEach(function (x) {
        var a = document.createElement("a"); a.href = rootHref + x.href; a.textContent = x.name;
        html += "<li>" + a.outerHTML + ' <span class="muted small">added ' + (x.at || "") + '</span> <button type="button" class="wl-rm" data-k="' +
                x.key.replace(/"/g, "") + '">Remove</button></li>';
      });
      html += "</ul>";
    });
    box.innerHTML = html;
    box.querySelectorAll(".wl-rm").forEach(function (b) {
      b.addEventListener("click", function () { wlSet(wlGet().filter(function (x) { return x.key !== b.getAttribute("data-k"); })); wlRender(); });
    });
  }
  wlRender();
  var ex = document.getElementById("wl-export"), im = document.getElementById("wl-import"), cl = document.getElementById("wl-clear");
  if (ex) ex.addEventListener("click", function () {
    var a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(wlGet(), null, 1)], { type: "application/json" }));
    a.download = "watchlist.json"; a.click();
  });
  if (im) im.addEventListener("change", function () {
    var f = im.files[0]; if (!f) return;
    f.text().then(function (t) {
      try {
        var add = JSON.parse(t).filter(function (x) { return x && typeof x.key === "string" && typeof x.href === "string" && !/^[a-z]+:/i.test(x.href); });
        var list = wlGet(), keys = list.map(function (x) { return x.key; });
        add.forEach(function (x) { if (keys.indexOf(x.key) < 0) list.push({ key: x.key, name: String(x.name || x.key), href: x.href, at: x.at || "" }); });
        wlSet(list); wlRender();
      } catch (e) { alert("That file is not a watchlist export."); }
    });
  });
  if (cl) cl.addEventListener("click", function () { if (confirm("Remove everything from your watchlist?")) { wlSet([]); wlRender(); } });
})();
