// Explore: search any topic, or pick industry -> category -> product. Data: assets/index.json.
// Text from the data is inserted with textContent, never as HTML.
(function () {
  var D, $ts = document.getElementById("ts"), $r = document.getElementById("tsr"),
      $ind = document.getElementById("ind"), $cat = document.getElementById("cat"),
      $prod = document.getElementById("prod"), $go = document.getElementById("go"), active = -1;

  function el(tag, attrs, kids) {
    var e = document.createElement(tag);
    for (var k in attrs || {}) {
      if (k === "text") e.textContent = attrs[k]; else if (k === "cls") e.className = attrs[k]; else e.setAttribute(k, attrs[k]);
    }
    (kids || []).forEach(function (c) { if (c) e.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return e;
  }
  function url(id) { return "product/" + id + ".html"; }
  function indName(id) { var i = D.industries.filter(function (x) { return x.id === id; })[0]; return i ? i.name : ""; }

  // ---- search: name first, then terms; products before categories when equal
  function search(q) {
    q = q.trim().toLowerCase();
    if (!q) return [];
    var out = [];
    Object.keys(D.topics).forEach(function (id) {
      var t = D.topics[id], n = t.n.toLowerCase(), s = t.s.toLowerCase(), score = 0;
      if (n === q) score = 100;
      else if (n.indexOf(q) === 0) score = 80;
      else if (n.indexOf(q) !== -1) score = 60;
      else if ((" " + s + " ").indexOf(" " + q) !== -1) score = 40;
      else if (s.indexOf(q) !== -1) score = 20;
      if (score) out.push({ id: id, score: score + (t.k === "p" ? 1 : 0) + Math.min(t.np + t.nh, 500) / 1000 });
    });
    return out.sort(function (a, b) { return b.score - a.score; }).slice(0, 12);
  }
  function showResults() {
    var res = search($ts.value);
    $r.innerHTML = ""; active = -1;
    if (!$ts.value.trim()) { $r.hidden = true; return; }
    if (!res.length) {
      $r.appendChild(el("li", { cls: "none", text: "No product matches. Try a broader word, e.g. haircare, snacks, payments." }));
    }
    res.forEach(function (x) {
      var t = D.topics[x.id], c = D.topics[t.c];
      var where = (t.k === "c" ? "Category · " : (c ? c.n + " · " : "")) + indName(t.i);
      $r.appendChild(el("li", {}, [el("a", { href: url(x.id) }, [el("b", { text: t.n }),
        el("span", { cls: "muted", text: "  " + where + " · " + t.np + " papers · " + t.nh + " headlines (12m)" })])]));
    });
    $r.hidden = false;
  }
  function move(d) {
    var items = $r.querySelectorAll("a");
    if (!items.length) return;
    active = (active + d + items.length) % items.length;
    items.forEach(function (a, i) { a.classList.toggle("on", i === active); });
  }

  // ---- pickers
  function fill(sel, items, first) {
    sel.innerHTML = "";
    sel.appendChild(el("option", { value: "", text: first }));
    items.forEach(function (x) { sel.appendChild(el("option", { value: x[0], text: x[1] })); });
    sel.disabled = !items.length;
  }
  function pickInd() {
    var i = D.industries.filter(function (x) { return x.id === $ind.value; })[0];
    fill($cat, i ? i.cats.map(function (c) { return [c, D.topics[c].n]; }) : [], "Choose…");
    fill($prod, [], "Choose…");
    $go.disabled = true;
  }
  function pickCat() {
    var c = D.topics[$cat.value];
    fill($prod, c ? [[$cat.value, "All of " + c.n]].concat(c.p.map(function (p) { return [p, D.topics[p].n]; })) : [], "Choose…");
    $go.disabled = !$cat.value;
  }

  fetch(window.INDEX_URL).then(function (r) { return r.json(); }).then(function (data) {
    D = data;
    var groups = {};
    D.industries.forEach(function (i) {
      if (!groups[i.group]) { groups[i.group] = el("optgroup", { label: i.group }); $ind.appendChild(groups[i.group]); }
      groups[i.group].appendChild(el("option", { value: i.id, text: i.name }));
    });
    $ts.addEventListener("input", showResults);
    $ts.addEventListener("keydown", function (e) {
      if (e.key === "ArrowDown") { e.preventDefault(); move(1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); move(-1); }
      else if (e.key === "Enter") {
        var items = $r.querySelectorAll("a");
        if (items.length) location.href = items[Math.max(active, 0)].getAttribute("href");
      } else if (e.key === "Escape") { $r.hidden = true; }
    });
    document.addEventListener("click", function (e) { if (!e.target.closest(".search")) $r.hidden = true; });
    $ind.addEventListener("change", pickInd);
    $cat.addEventListener("change", pickCat);
    $prod.addEventListener("change", function () { $go.disabled = !($prod.value || $cat.value); });
    $go.addEventListener("click", function () { location.href = url($prod.value || $cat.value); });
    var q = new URLSearchParams(location.search).get("q");
    if (q) { $ts.value = q; showResults(); }
    $ts.focus();
  });
})();
