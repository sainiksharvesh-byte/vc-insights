// Explore: industry -> product pickers, type filters and search over assets/explore.json.
// All text from the data is inserted with textContent, never as HTML.
(function () {
  var D, state = { ind: "", prod: "", type: "all", q: "" };
  var $ind = document.getElementById("ind"), $prod = document.getElementById("prod"),
      $q = document.getElementById("eq"), $types = document.getElementById("types"), $out = document.getElementById("out");
  var browse = $out.innerHTML;

  function el(tag, attrs, kids) {
    var e = document.createElement(tag);
    for (var k in attrs || {}) {
      if (k === "text") e.textContent = attrs[k];
      else if (k === "cls") e.className = attrs[k];
      else e.setAttribute(k, attrs[k]);
    }
    (kids || []).forEach(function (c) { if (c) e.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return e;
  }
  function link(text, href, ext) {
    var a = el("a", { href: href, text: text });
    if (ext) { a.target = "_blank"; a.rel = "noopener"; }
    return a;
  }

  // ---- selection -> merged records
  function selected() {
    if (!state.ind) return null;
    var ind = D.industries.filter(function (i) { return i.id === state.ind; })[0];
    var ids = state.prod && state.prod !== "*" ? [state.prod] : ind.products.map(function (p) { return p.id; });
    var out = { papers: [], insights: [], market: [], companies: [], theories: {} }, seen = {};
    ids.forEach(function (pid) {
      var p = D.products[pid];
      p.papers.forEach(function (x) { if (!seen["p" + x.id]) { seen["p" + x.id] = 1; x.pid = pid; out.papers.push(x); } });
      p.insights.forEach(function (x) { var k = "i" + x.s + x.t; if (!seen[k]) { seen[k] = 1; out.insights.push(x); } });
      p.market.forEach(function (x) { var k = "m" + x.e + x.m + x.p; if (!seen[k]) { seen[k] = 1; out.market.push(x); } });
      p.companies.forEach(function (x) { if (!seen["c" + x.n]) { seen["c" + x.n] = 1; out.companies.push(x); } });
    });
    out.papers.forEach(function (x) { x.th.forEach(function (t) { out.theories[t] = (out.theories[t] || 0) + 1; }); });
    out.theoryList = Object.keys(out.theories).sort(function (a, b) { return out.theories[b] - out.theories[a]; });
    out.ind = ind; out.ids = ids;
    return out;
  }

  function matches(text) { return !state.q || text.toLowerCase().indexOf(state.q) !== -1; }

  // ---- renderers
  function paperNode(x) {
    var meta = [x.a, x.y, x.v, x.c ? "cited " + x.c.toLocaleString() + "×" : ""].filter(Boolean).join(" · ");
    var li = el("li", { cls: "paper" }, [link(x.t, x.u, true), el("div", { cls: "pm", text: meta })]);
    if (x.f.length) {
      var f = el("div", { cls: "pf" }, [el("span", { cls: "muted", text: "Key findings, in the paper's words:" })]);
      x.f.forEach(function (s) { f.appendChild(el("blockquote", { text: "“" + s + "”" })); });
      li.appendChild(f);
    }
    if (x.th.length) {
      var t = el("div", { cls: "ptags" });
      x.th.forEach(function (id) { if (D.theories[id]) t.appendChild(el("a", { cls: "tag", href: "theories.html#" + id, text: D.theories[id].n })); });
      li.appendChild(t);
    }
    var more = [link("Abstract and details on the product page", "product/" + x.pid + ".html")];
    if (x.oa) { more.push(" · "); more.push(link("free full text", x.oa, true)); }
    li.appendChild(el("div", { cls: "pm" }, more));
    return li;
  }
  function insightNode(x) {
    var src = [x.w ? "Industry-wide · " : "", x.co ? link(x.co, x.cu) : "", x.u ? " · " : "", x.u ? link("source page", x.u, true) : ""];
    return el("li", {}, [el("span", { cls: "tag", text: D.kinds[x.k] || x.k }), el("span", { cls: "subj", text: x.s }), " " + x.t,
      el("details", {}, [el("summary", {}, src), el("blockquote", { text: "“" + x.q + "”" })])]);
  }
  function marketRow(x) {
    return el("tr", {}, [el("td", { text: x.e + (x.w ? " (industry-wide)" : "") }), el("td", { text: x.m }),
      el("td", { cls: "num" }, [x.u ? link(x.v, x.u, true) : x.v]), el("td", { text: x.p }), el("td", { text: x.co })]);
  }

  function section(title, note, body) {
    var s = el("section", {}, [el("h2", { text: title })]);
    if (note) s.appendChild(el("p", { cls: "muted", text: note }));
    s.appendChild(body);
    return s;
  }

  function render() {
    var S = selected();
    $types.innerHTML = "";
    if (!S) { $out.innerHTML = browse; return; }
    var papers = S.papers.filter(function (x) { return matches([x.t, x.a, x.v, x.f.join(" "), x.th.map(function (t) { return D.theories[t] ? D.theories[t].n : t; }).join(" ")].join(" ")); });
    var insights = S.insights.filter(function (x) { return matches([x.s, x.t, x.q, x.co].join(" ")); });
    var market = S.market.filter(function (x) { return matches([x.e, x.m, x.co].join(" ")); });
    var companies = S.companies.filter(function (x) { return matches(x.n + " " + x.d); });
    var theories = S.theoryList.filter(function (t) { return D.theories[t] && matches(D.theories[t].n + " " + D.theories[t].i); });
    var types = [["all", "Everything"], ["papers", "Research papers", papers.length], ["theories", "Theories", theories.length],
                 ["insights", "Consumer insights from filings", insights.length], ["market", "Market data", market.length],
                 ["companies", "Companies", companies.length]];
    types.forEach(function (t) {
      var b = el("button", { cls: "chip" + (state.type === t[0] ? " on" : ""), text: t[1] + (t[2] !== undefined ? " (" + t[2] + ")" : "") });
      b.addEventListener("click", function () { state.type = t[0]; save(); render(); });
      $types.appendChild(b);
    });

    $out.innerHTML = "";
    var one = state.prod && state.prod !== "*";
    var title = one ? D.products[state.prod].name : S.ind.name + ": all products";
    var head = el("div", { cls: "xhead" }, [el("h2", { text: title }),
      one ? link("Open the full product page →", "product/" + state.prod + ".html")
          : link("Open the industry page →", "industry/" + state.ind + ".html")]);
    $out.appendChild(head);
    var show = function (t) { return state.type === "all" || state.type === t; };

    if (show("theories")) {
      var ul = el("ul", { cls: "theories" });
      theories.slice(0, state.type === "theories" ? 99 : 8).forEach(function (t) {
        ul.appendChild(el("li", {}, [link(D.theories[t].n, "theories.html#" + t),
          el("span", { cls: "muted", text: " · " + S.theories[t] + " paper" + (S.theories[t] > 1 ? "s" : "") }),
          el("br"), D.theories[t].i]));
      });
      $out.appendChild(section("Theories that explain this consumer", theories.length ? "Used by the papers below, most used first." : "No theory named in these papers' abstracts yet.", ul));
    }
    if (show("papers")) {
      var pl = el("ul", { cls: "papers" });
      papers.slice(0, state.type === "papers" ? 400 : 10).forEach(function (x) { pl.appendChild(paperNode(x)); });
      var note = papers.length + " papers" + (state.type !== "papers" && papers.length > 10 ? "; showing the 10 most relevant. Choose “Research papers” above for all." : ".") +
                 " Findings are copied word for word from each abstract.";
      $out.appendChild(section("Research papers", note, pl));
    }
    if (show("insights")) {
      var il = el("ul", { cls: "claims" });
      insights.slice(0, state.type === "insights" ? 500 : 8).forEach(function (x) { il.appendChild(insightNode(x)); });
      $out.appendChild(section("Consumer insights from IPO filings",
        insights.length ? insights.length + " statements from the research reports inside IPO filings." : "No IPO filing in this area yet.", il));
    }
    if (show("market")) {
      var tb = el("tbody");
      market.slice(0, state.type === "market" ? 500 : 12).forEach(function (x) { tb.appendChild(marketRow(x)); });
      var tbl = el("div", { cls: "scroll" }, [el("table", { cls: "data mk" }, [el("thead", {}, [el("tr", {}, [
        el("th", { text: "Market or segment" }), el("th", { text: "Measure" }), el("th", { text: "Value" }),
        el("th", { text: "Period" }), el("th", { text: "Source" })])]), tb])]);
      $out.appendChild(section("Market data", market.length ? market.length + " figures; click a value to open the source page." : "No figures yet: they come from IPO filings and government data.", tbl));
    }
    if (show("companies")) {
      var cards = el("div", { cls: "cards" });
      companies.forEach(function (x) { cards.appendChild(el("a", { cls: "card", href: x.u }, [el("div", { cls: "ct", text: x.n }), el("p", { text: x.d })])); });
      $out.appendChild(section("Companies", companies.length ? "Companies in this industry whose IPO filings have been read." : "No company in this industry has filed for an IPO yet.", cards));
    }
  }

  // ---- pickers and URL state (#ind=...&p=...&t=...)
  function fillProducts() {
    $prod.innerHTML = "";
    $prod.appendChild(el("option", { value: "", text: state.ind ? "All products in this industry" : "Choose a product…" }));
    if (!state.ind) { $prod.disabled = true; return; }
    var ind = D.industries.filter(function (i) { return i.id === state.ind; })[0];
    ind.products.forEach(function (p) {
      var n = D.products[p.id].papers.length;
      $prod.appendChild(el("option", { value: p.id, text: p.name + " (" + n + " papers)" }));
    });
    $prod.disabled = false;
    $prod.value = state.prod || "";
  }
  function save() {
    var h = [];
    if (state.ind) h.push("ind=" + state.ind);
    if (state.prod) h.push("p=" + state.prod);
    if (state.type !== "all") h.push("t=" + state.type);
    history.replaceState(null, "", h.length ? "#" + h.join("&") : location.pathname);
  }
  function load() {
    location.hash.replace(/^#/, "").split("&").forEach(function (kv) {
      var p = kv.split("=");
      if (p[0] === "ind") state.ind = decodeURIComponent(p[1] || "");
      if (p[0] === "p") state.prod = decodeURIComponent(p[1] || "");
      if (p[0] === "t") state.type = decodeURIComponent(p[1] || "all");
    });
    if (state.prod && D.products[state.prod]) state.ind = D.products[state.prod].industry;
    if (!D.industries.some(function (i) { return i.id === state.ind; })) { state.ind = ""; state.prod = ""; }
  }

  fetch(window.EXPLORE_URL).then(function (r) { return r.json(); }).then(function (data) {
    D = data;
    var groups = {};
    D.industries.forEach(function (i) {
      if (!groups[i.sector]) { groups[i.sector] = el("optgroup", { label: i.sector }); $ind.appendChild(groups[i.sector]); }
      groups[i.sector].appendChild(el("option", { value: i.id, text: i.name }));
    });
    load();
    $ind.value = state.ind;
    fillProducts();
    render();
    $ind.addEventListener("change", function () { state.ind = $ind.value; state.prod = ""; state.type = "all"; fillProducts(); save(); render(); });
    $prod.addEventListener("change", function () { state.prod = $prod.value; save(); render(); });
    $q.addEventListener("input", function () { state.q = $q.value.trim().toLowerCase(); render(); });
    // the browse cards' product links open the product in the picker instead of leaving the page
    $out.addEventListener("click", function (e) {
      var a = e.target.closest && e.target.closest("a[href^='product/']");
      if (!a || $out.querySelector(".xhead")) return;
      var pid = a.getAttribute("href").replace("product/", "").replace(".html", "");
      if (!D.products[pid]) return;
      e.preventDefault();
      state.prod = pid; state.ind = D.products[pid].industry; state.type = "all";
      $ind.value = state.ind; fillProducts(); save(); render(); window.scrollTo(0, 0);
    });
  });
})();
