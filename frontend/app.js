(() => {
  // Bootstrap follows the OS colour scheme, like the rest of the page
  const scheme = window.matchMedia("(prefers-color-scheme: light)");
  const applyScheme = () => document.documentElement.setAttribute("data-bs-theme", scheme.matches ? "light" : "dark");
  applyScheme();
  scheme.addEventListener("change", applyScheme);
  const $ = (id) => document.getElementById(id);
  const cfgUrl = (window.CONFIG && window.CONFIG.apiUrl) || "http://127.0.0.1:9876";
  let mode = "domain";
  let last = null; // pagination state of the last domain search
  let hostsTable = null;

  const getUrl = () => (localStorage.getItem("apiUrl") || cfgUrl).replace(/\/+$/, "");
  const getToken = () => sessionStorage.getItem("token") || localStorage.getItem("token") || "";

  // DOM is built with textContent only: API data is never parsed as HTML
  function el(tag, cls, text, children) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    (children || []).forEach((c) => n.appendChild(c));
    return n;
  }

  async function api(path) {
    const headers = {};
    const t = getToken();
    if (t) headers["Authorization"] = "Bearer " + t;
    const r = await fetch(getUrl() + path, { headers });
    let body = null;
    try { body = await r.json(); } catch (_) { /* non-JSON */ }
    if (!r.ok) {
      const d = body && body.detail;
      const e = new Error(typeof d === "string" ? d : (d && d.error) || "HTTP " + r.status);
      e.status = r.status;
      throw e;
    }
    return body;
  }

  function msg(text, kind) {
    const m = $("msg");
    m.hidden = !text;
    m.className = "msg " + (kind || "");
    m.textContent = text || "";
  }

  const fmt = (s) => (s ? s.replace("T", " ").replace(/\+00:00$|Z$/, " UTC") : "-");
  const stat = (label, value) => el("div", "stat", null, [el("b", null, String(value)), el("span", null, label)]);

  const text = DataTable.render.text(); // escapes cell content: API data is never parsed as HTML
  const col = (title, data, extra) => Object.assign({ title, data, render: text }, extra);

  // Builds a DataTable with sorting, paging, global search, a per-column filter row and copy/excel buttons.
  function makeTable(root, title, columns, data, opts) {
    root.appendChild(el("h2", "sec", title));
    const table = el("table", "table table-sm table-hover table-striped w-100");
    const wrap = el("div", "dt-wrap", null, [table]);
    root.appendChild(wrap);
    const dt = new DataTable(table, Object.assign({
      data, columns, pageLength: 25, lengthMenu: [10, 25, 100, 500],
      layout: { topStart: "buttons", topEnd: "search", bottomStart: ["pageLength", "info"], bottomEnd: "paging" },
      buttons: [
        { extend: "copy", text: "Copy" },
        { extend: "excel", text: "Excel", title: null, filename: (opts && opts.filename) || "cloud-sni" },
      ],
      initComplete() {
        const api = this.api();
        const tr = el("tr", "filters");
        api.columns().every(function () {
          const input = el("input", "form-control form-control-sm");
          input.type = "search";
          input.placeholder = "Filter";
          input.setAttribute("aria-label", "Filter " + this.header().textContent);
          input.addEventListener("input", () => { if (this.search() !== input.value) this.search(input.value).draw(); });
          tr.appendChild(el("th", null, null, [input]));
        });
        api.table().header().appendChild(tr);
      },
    }, opts && opts.dt));
    return dt;
  }

  function lookupIpOnClick(dt) {
    dt.on("click", "td.ip-cell", (e) => { setMode("ip"); $("q").value = e.currentTarget.textContent; run(false); });
  }

  const ipCol = () => col("IP", "ip", { className: "ip-cell mono", createdCell: (td) => { td.title = "Click to look up this IP"; } });

  function renderDomain(d, append) {
    const root = $("results");
    last = d.next_cursor ? { cursor: d.next_cursor } : null;
    const rows = d.hostnames.flatMap((h) => h.ips.map((i) => ({
      hostname: h.hostname, ip: i.ip, wildcard: h.wildcard ? "wildcard only" : "", first_seen: fmt(i.first_seen), last_seen: fmt(i.last_seen),
    })));

    if (append && hostsTable) {
      hostsTable.rows.add(rows).draw(false);
    } else {
      root.replaceChildren();
      const ipCount = new Set(rows.map((r) => r.ip)).size;
      root.appendChild(el("div", "stats", null, [
        stat("Hostnames", d.hostnames.length), stat("Unique IPs", ipCount), stat("/24 ranges", d.ranges.length),
      ]));
      if (d.shared_suffix) msg("This domain is a multi-tenant cloud suffix: hits belong to unrelated customers.", "warn");
      else if (d.under_shared_suffix) msg("Below shared suffix " + d.under_shared_suffix + ": confirm ownership separately.", "warn");
      root.hidden = false;
      if (!rows.length) { root.hidden = true; msg("No results.", ""); return; }
      hostsTable = makeTable(root, "Hostnames", [
        col("Hostname", "hostname", { className: "mono" }), ipCol(), col("Wildcard", "wildcard"),
        col("First seen", "first_seen"), col("Last seen", "last_seen"),
      ], rows, { filename: "cloud-sni-" + $("q").value.trim() });
      lookupIpOnClick(hostsTable);
      if (d.ranges.length) {
        makeTable(root, "IP ranges", [
          col("CIDR", "cidr", { className: "mono" }), col("Hosts", "count", { className: "text-end" }), col("Hostnames", "hostnames", { className: "mono" }),
        ], d.ranges.map((r) => ({ cidr: r.cidr, count: r.hostnames.length, hostnames: r.hostnames.join(", ") })), { filename: "cloud-sni-ranges" });
      }
    }

    const old = $("more");
    if (old) old.remove();
    if (d.next_cursor) {
      const b = el("button", "btn primary", "Load more hostnames");
      b.id = "more";
      b.type = "button";
      b.addEventListener("click", () => run(true));
      root.appendChild(b);
    }
  }

  function renderIp(d) {
    const root = $("results");
    root.replaceChildren();
    root.hidden = false;
    root.appendChild(el("div", "stats", null, [stat("IP", d.ip), stat("Hostnames", d.hostnames.length)]));
    if (!d.hostnames.length) { root.hidden = true; msg("No results.", ""); return; }
    makeTable(root, "Hostnames", [
      col("Hostname", "hostname", { className: "mono" }), col("First seen", "first_seen"), col("Last seen", "last_seen"),
    ], d.hostnames.map((h) => ({ hostname: h.hostname, first_seen: fmt(h.first_seen), last_seen: fmt(h.last_seen) })), { filename: "cloud-sni-" + d.ip });
  }

  function renderOrgs(d) {
    const root = $("results");
    root.replaceChildren();
    root.hidden = false;
    if (!d.results.length) { root.hidden = true; msg("No results.", ""); return; }
    root.appendChild(el("div", "stats", null, [stat("Organizations", d.results.length)]));
    const dt = makeTable(root, "Organizations (click a row to list its IPs)", [
      col("Organization", "name"), col("Entries", "entries", { className: "text-end" }),
    ], d.results, { filename: "cloud-sni-orgs", dt: { order: [] } });
    const detail = el("div");
    detail.id = "orgDetail";
    root.appendChild(detail);
    dt.on("click", "tbody tr", async (e) => {
      const data = dt.row(e.currentTarget).data();
      if (!data) return;
      try {
        const o = await api("/org/" + data.id);
        detail.replaceChildren();
        if (o.truncated) msg("Only the first " + o.entries.length + " entries are shown.", "warn");
        makeTable(detail, o.name, [col("IP", "ip", { className: "mono" }), col("Common name", "common_name", { className: "mono" })],
          o.entries, { filename: "cloud-sni-org-" + o.id });
        detail.scrollIntoView({ behavior: "smooth" });
      } catch (err) {
        msg(err.message, "err");
      }
    });
  }

  async function run(more) {
    const q = $("q").value.trim();
    if (!q) return;
    const btn = document.querySelector("#form .primary");
    btn.disabled = true;
    msg("");
    try {
      if (mode === "ip") {
        renderIp(await api("/ip/" + encodeURIComponent(q)));
      } else if (mode === "org") {
        renderOrgs(await api("/orgs?" + new URLSearchParams({ q, limit: 200 })));
      } else {
        const p = new URLSearchParams({ domain: q, subdomains: $("subs").checked, limit: $("limit").value || 1000 });
        if ($("age").value) p.set("max_age_days", $("age").value);
        if (more && last) p.set("cursor", last.cursor);
        renderDomain(await api("/search?" + p), !!more);
      }
    } catch (e) {
      $("results").hidden = true;
      if (e.status === 401) msg("Unauthorized: set a valid API token in Settings.", "err");
      else if (e.status === 503) msg("Initial import still in progress, try again shortly.", "warn");
      else msg(e.message === "Failed to fetch" ? "Cannot reach API at " + getUrl() : e.message, "err");
    } finally {
      btn.disabled = false;
    }
  }

  function setMode(m) {
    mode = m;
    document.querySelectorAll(".seg button").forEach((b) => b.classList.toggle("active", b.dataset.mode === m));
    $("q").placeholder = { ip: "1.2.3.4", org: "organization name", domain: "example.com" }[m];
    $("opts").hidden = m !== "domain";
  }

  async function loadStats() {
    const box = $("dbstats");
    try {
      const d = await api("/stats");
      if (d.entries == null) { box.hidden = true; return; }
      const n = (v) => v.toLocaleString();
      box.replaceChildren(stat("Entries", n(d.entries)), stat("Hostnames", n(d.hostnames)), stat("Unique IPs", n(d.ips)),
        stat("Organizations", n(d.organizations)), stat("Files", n(d.files)),
        stat("Last full sync", d.last_update ? fmt(d.last_update) : "-"));
      box.hidden = false;
    } catch (_) {
      box.hidden = true;
    }
  }

  async function health() {
    const h = $("health");
    try {
      const d = await api("/health");
      h.textContent = d.status === "ok" ? "API online" : "Importing…";
      h.className = "pill " + (d.status === "ok" ? "ok" : "warn");
    } catch (_) {
      h.textContent = "API unreachable";
      h.className = "pill err";
    }
  }

  document.querySelectorAll(".seg button").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));
  $("form").addEventListener("submit", (e) => { e.preventDefault(); run(false); });
  $("settingsBtn").addEventListener("click", () => {
    $("apiUrl").value = localStorage.getItem("apiUrl") || "";
    $("apiUrl").placeholder = cfgUrl;
    $("token").value = getToken();
    $("remember").checked = !!localStorage.getItem("token");
    $("settings").showModal();
  });
  $("settings").addEventListener("close", () => {
    if ($("settings").returnValue !== "save") return;
    const u = $("apiUrl").value.trim();
    if (u) localStorage.setItem("apiUrl", u); else localStorage.removeItem("apiUrl");
    const t = $("token").value.trim();
    sessionStorage.removeItem("token");
    localStorage.removeItem("token");
    if (t) ($("remember").checked ? localStorage : sessionStorage).setItem("token", t);
    health();
    loadStats();
  });
  health();
  loadStats();
})();
