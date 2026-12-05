(() => {
  const $ = (id) => document.getElementById(id);
  const cfgUrl = (window.CONFIG && window.CONFIG.apiUrl) || "http://127.0.0.1:9876";
  const mobile = window.matchMedia("(max-width: 640px)");
  let mode = "domain";
  let last = null; // pagination state of the last domain search
  let hostsTable = null;
  let hostTotal = 0;

  const getUrl = () => (localStorage.getItem("apiUrl") || cfgUrl).replace(/\/+$/, "");
  const getToken = () => sessionStorage.getItem("token") || localStorage.getItem("token") || "";

  // Static, trusted SVG markup only (never mixed with API data)
  const ICONS = {
    cloud: '<path d="M17.5 19H9a7 7 0 1 1 6.7-9h1.8a4.5 4.5 0 1 1 0 9z"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    globe: '<circle cx="12" cy="12" r="10"/><path d="M2 12h20M12 2a15 15 0 0 1 0 20 15 15 0 0 1 0-20"/>',
    server: '<rect x="2" y="3" width="20" height="7" rx="2"/><rect x="2" y="14" width="20" height="7" rx="2"/><path d="M6 6.5h.01M6 17.5h.01"/>',
    building: '<path d="M4 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16M16 9h2a2 2 0 0 1 2 2v10M3 21h18M8 7h4M8 11h4M8 15h4"/>',
    settings: '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
    monitor: '<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/>',
    database: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    layers: '<path d="m12 2 10 5-10 5L2 7z"/><path d="m2 17 10 5 10-5M2 12l10 5 10-5"/>',
    file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/>',
    clock: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
    hash: '<path d="M4 9h16M4 15h16M10 3 8 21M16 3l-2 18"/>',
    copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
    sheet: '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M3 15h18M9 3v18"/>',
    alert: '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0zM12 9v4M12 17h.01"/>',
    inbox: '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5.1 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.9A2 2 0 0 0 16.8 4H7.2a2 2 0 0 0-1.7 1.1z"/>',
    lock: '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    x: '<path d="M18 6 6 18M6 6l12 12"/>',
    github: '<path d="M15 22v-4a4.8 4.8 0 0 0-1-3.5c3 0 6-2 6-5.5.08-1.25-.27-2.48-1-3.5.28-1.15.28-2.35 0-3.5 0 0-1 0-3 1.5-2.64-.5-5.36-.5-8 0C6 2 5 2 5 2c-.3 1.15-.3 2.35 0 3.5A5.4 5.4 0 0 0 4 9c0 3.5 3 5.5 6 5.5-.39.49-.68 1.05-.85 1.65S8.93 17.38 9 18v4"/><path d="M9 18c-4.51 2-5-2-7-2"/>',
    down: '<path d="M12 5v14M19 12l-7 7-7-7"/>',
  };
  const svg = (name) => '<svg class="i" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + ICONS[name] + "</svg>";
  function icon(name) {
    const s = document.createElement("span");
    s.className = "ico";
    s.innerHTML = svg(name);
    return s;
  }
  document.querySelectorAll("[data-icon]").forEach((n) => n.prepend(icon(n.dataset.icon)));

  // DOM is built with textContent only: API data is never parsed as HTML
  function el(tag, cls, text, children) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    (children || []).forEach((c) => c && n.appendChild(c));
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
    m.className = "notice " + (kind || "");
    m.replaceChildren();
    if (text) m.append(icon(kind === "err" || kind === "warn" ? "alert" : "inbox"), el("span", null, text));
  }

  const num = (v) => Number(v).toLocaleString();
  const fmt = (s) => (s ? s.replace("T", " ").replace(/\+00:00$|Z$/, "").slice(0, 16) + " UTC" : "-");
  function ago(iso) {
    const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
    if (s < 90) return "just now";
    if (s < 5400) return Math.round(s / 60) + " min ago";
    if (s < 129600) return Math.round(s / 3600) + " h ago";
    return Math.round(s / 86400) + " days ago";
  }
  const kpi = (name, label, value) => el("div", "kpi", null, [
    el("div", "kpi-icon", null, [icon(name)]),
    el("div", "kpi-body", null, [el("div", "kpi-value", String(value)), el("div", "kpi-label", label)]),
  ]);

  function setResults(on) {
    $("results").hidden = !on;
    document.body.classList.toggle("has-results", on);
  }

  function empty(title, sub, name) {
    const root = $("results");
    root.replaceChildren(el("div", "empty", null, [el("div", "kpi-icon", null, [icon(name || "inbox")]), el("h3", null, title), el("p", null, sub)]));
    setResults(true);
  }

  function head(title, sub) {
    return el("div", "results-head", null, [el("div", null, null, [el("h2", null, title), sub ? el("p", null, sub) : null])]);
  }

  const text = DataTable.render.text(); // escapes cell content
  const col = (title, data, extra) => Object.assign({ title, data, render: text }, extra);

  // A card with a DataTable: sorting, paging, global + per-column filters, copy/excel export.
  // On phones rows render as labelled cards and a sort dropdown replaces the header.
  function makeTable(root, title, iconName, columns, data, opts) {
    opts = opts || {};
    const table = el("table", "table table-hover cards w-100" + (opts.clickable ? " clickable" : ""));
    const count = el("span", "count", num(data.length));
    const panel = el("section", "panel", null, [
      el("div", "panel-head", null, [icon(iconName), el("h3", null, title), opts.hint ? el("span", "panel-hint", opts.hint) : null, count]),
      el("div", "panel-body", null, [table]),
    ]);
    root.appendChild(panel);
    const dt = new DataTable(table, Object.assign({
      data, columns, pageLength: 25, lengthMenu: [10, 25, 100, 500], autoWidth: false,
      language: { search: "", searchPlaceholder: "Search table…", lengthMenu: "_MENU_ per page", info: "_START_–_END_ of _TOTAL_", infoEmpty: "0 results", emptyTable: "No data", zeroRecords: "No matching rows" },
      layout: {
        topStart: "buttons", topEnd: "search", bottomStart: ["pageLength", "info"],
        bottomEnd: { paging: { buttons: mobile.matches ? 3 : 7, firstLast: !mobile.matches } },
      },
      buttons: [
        { extend: "copy", text: svg("copy") + "<span>Copy</span>", titleAttr: "Copy rows to clipboard" },
        { extend: "excel", text: svg("sheet") + "<span>Excel</span>", titleAttr: "Download as .xlsx", title: null, filename: opts.filename || "cloud-sni" },
      ],
      createdRow(row) {
        Array.from(row.children).forEach((td, i) => td.setAttribute("data-label", columns[i].title));
      },
      initComplete() {
        const api = this.api();
        const tr = el("tr", "filters");
        api.columns().every(function () {
          const input = el("input", "form-control form-control-sm");
          input.type = "search";
          input.placeholder = "Filter…";
          input.setAttribute("aria-label", "Filter " + this.header().textContent);
          input.addEventListener("input", () => { if (this.search() !== input.value) this.search(input.value).draw(); });
          tr.appendChild(el("th", null, null, [input]));
        });
        api.table().header().appendChild(tr);

        const sel = el("select", "form-select form-select-sm");
        sel.setAttribute("aria-label", "Sort by");
        sel.appendChild(el("option", null, "Default order")).value = "";
        columns.forEach((c, i) => {
          sel.appendChild(el("option", null, c.title + " ↑")).value = i + ":asc";
          sel.appendChild(el("option", null, c.title + " ↓")).value = i + ":desc";
        });
        sel.addEventListener("change", () => {
          const [i, dir] = sel.value.split(":");
          api.order(sel.value ? [[+i, dir]] : []).draw();
        });
        const search = api.table().container().querySelector(".dt-search");
        if (search) search.parentNode.insertBefore(el("label", "dt-sort-mobile", null, [el("span", null, "Sort"), sel]), search);
      },
    }, opts.dt));
    dt.on("draw", () => { count.textContent = num(dt.rows({ search: "applied" }).count()); });
    return dt;
  }

  const ipCol = () => col("IP", "ip", { className: "ip-cell mono", createdCell: (td) => { td.title = "Look up this IP"; } });
  const wildcardCol = () => col("Type", "wildcard", {
    render: (v, type) => (type === "display" ? (v ? '<span class="tag warn">wildcard only</span>' : '<span class="tag">confirmed</span>') : (v ? "wildcard" : "confirmed")),
  });

  function lookupIp(ip) {
    setMode("ip");
    $("q").value = ip;
    run(false);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function renderDomain(d, append) {
    const root = $("results");
    last = d.next_cursor ? { cursor: d.next_cursor } : null;
    const rows = d.hostnames.flatMap((h) => h.ips.map((i) => ({
      hostname: h.hostname, ip: i.ip, wildcard: h.wildcard, first_seen: fmt(i.first_seen), last_seen: fmt(i.last_seen),
    })));

    if (append && hostsTable) {
      hostsTable.rows.add(rows).draw(false);
      hostTotal += d.hostnames.length;
      $("hostKpi").textContent = num(hostTotal) + (d.next_cursor ? "+" : "");
    } else {
      if (d.shared_suffix) msg("This domain is a multi-tenant cloud suffix: hits belong to unrelated customers.", "warn");
      else if (d.under_shared_suffix) msg("Below shared suffix " + d.under_shared_suffix + ": confirm ownership separately.", "warn");
      if (!rows.length) return empty("No hostnames found", "Nothing in the dataset matches " + d.domain + ". Try the parent domain or enable subdomains.", "globe");
      hostTotal = d.hostnames.length;
      const hostKpi = kpi("globe", "Hostnames", num(hostTotal) + (d.next_cursor ? "+" : ""));
      hostKpi.querySelector(".kpi-value").id = "hostKpi";
      root.replaceChildren(
        head(d.domain, $("subs").checked ? "Including subdomains" : "Exact hostname only"),
        el("div", "kpis", null, [hostKpi, kpi("server", "Unique IPs", num(new Set(rows.map((r) => r.ip)).size)), kpi("layers", "/24 ranges", num(d.ranges.length))]),
      );
      setResults(true);
      hostsTable = makeTable(root, "Hostnames", "globe", [
        col("Hostname", "hostname", { className: "mono" }), ipCol(), wildcardCol(),
        col("First seen", "first_seen", { className: "text-nowrap" }), col("Last seen", "last_seen", { className: "text-nowrap" }),
      ], rows, { filename: "cloud-sni-" + d.domain, hint: "Click an IP to look it up" });
      hostsTable.on("click", "td.ip-cell", (e) => lookupIp(e.currentTarget.textContent));
      if (d.ranges.length) {
        makeTable(root, "IP ranges", "layers", [
          col("CIDR", "cidr", { className: "mono text-nowrap" }), col("Hosts", "count", { className: "text-end" }), col("Hostnames", "hostnames", { className: "mono" }),
        ], d.ranges.map((r) => ({ cidr: r.cidr, count: r.hostnames.length, hostnames: r.hostnames.join(", ") })), { filename: "cloud-sni-ranges-" + d.domain });
      }
    }

    const old = $("more");
    if (old) old.remove();
    if (d.next_cursor) {
      const b = el("button", "button", null, [icon("down"), el("span", null, "Load more hostnames")]);
      b.type = "button";
      b.addEventListener("click", () => run(true, b));
      const w = el("div", "more-wrap", null, [b]);
      w.id = "more";
      root.insertBefore(w, hostsTable.table().container().closest(".panel").nextSibling);
    }
  }

  function renderIp(d) {
    if (!d.hostnames.length) return empty("No hostnames on this IP", d.ip + " does not appear in any indexed certificate.", "server");
    const root = $("results");
    root.replaceChildren(head(d.ip, "Reverse lookup"), el("div", "kpis", null, [kpi("globe", "Hostnames", num(d.hostnames.length))]));
    setResults(true);
    makeTable(root, "Hostnames", "globe", [
      col("Hostname", "hostname", { className: "mono" }), col("First seen", "first_seen", { className: "text-nowrap" }), col("Last seen", "last_seen", { className: "text-nowrap" }),
    ], d.hostnames.map((h) => ({ hostname: h.hostname, first_seen: fmt(h.first_seen), last_seen: fmt(h.last_seen) })), { filename: "cloud-sni-" + d.ip });
  }

  function renderOrgs(d) {
    if (!d.results.length) return empty("No organizations found", "No certificate organization contains “" + d.query + "”. Try a shorter or different term.", "building");
    const root = $("results");
    root.replaceChildren(head("“" + d.query + "”", "Organization search"),
      el("div", "kpis", null, [kpi("building", "Organizations", num(d.results.length)), kpi("hash", "Entries", num(d.results.reduce((a, r) => a + r.entries, 0)))]));
    setResults(true);
    const dt = makeTable(root, "Organizations", "building", [
      col("Organization", "name"), col("Entries", "entries", { className: "text-end" }),
    ], d.results, { filename: "cloud-sni-orgs", clickable: true, hint: "Select a row to list its IPs", dt: { order: [] } });
    const detail = el("div");
    root.appendChild(detail);
    dt.on("click", "tbody tr", async (e) => {
      const data = dt.row(e.currentTarget).data();
      if (!data) return;
      dt.rows(".is-active").nodes().each((n) => n.classList.remove("is-active"));
      e.currentTarget.classList.add("is-active");
      try {
        const o = await api("/org/" + data.id);
        detail.replaceChildren();
        if (o.truncated) msg("Only the first " + num(o.entries.length) + " entries are shown.", "warn");
        const t = makeTable(detail, o.name, "server", [ipCol(), col("Common name", "common_name", { className: "mono" })],
          o.entries, { filename: "cloud-sni-org-" + o.id, hint: "Click an IP to look it up" });
        t.on("click", "td.ip-cell", (ev) => lookupIp(ev.currentTarget.textContent));
        const panel = detail.querySelector(".panel");
        panel.classList.add("flash");
        panel.scrollIntoView({ behavior: "smooth", block: "start" });
      } catch (err) {
        msg(err.message, "err");
      }
    });
  }

  async function run(more, btn) {
    const q = $("q").value.trim();
    if (!q) return $("q").focus();
    btn = btn || $("go");
    btn.disabled = true;
    btn.classList.add("loading");
    if (!more) msg("");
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
      if (!more) setResults(false);
      if (e.status === 401) msg("Unauthorized: set a valid API token in Settings.", "err");
      else if (e.status === 503) msg("Initial import still in progress, try again shortly.", "warn");
      else msg(e.message === "Failed to fetch" ? "Cannot reach the API at " + getUrl() : e.message, "err");
    } finally {
      btn.disabled = false;
      btn.classList.remove("loading");
    }
  }

  function setMode(m) {
    mode = m;
    document.querySelectorAll(".tabs button").forEach((b) => {
      const on = b.dataset.mode === m;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on);
    });
    $("q").placeholder = { ip: "1.2.3.4", org: "Organization name, e.g. carexpert", domain: "example.com" }[m];
    $("q").inputMode = m === "ip" ? "decimal" : "text";
    $("opts").hidden = m !== "domain";
  }

  async function loadStats() {
    const box = $("overview");
    try {
      const d = await api("/stats");
      if (d.entries == null) { box.hidden = true; return; }
      $("dbstats").replaceChildren(
        kpi("hash", "Entries", num(d.entries)), kpi("globe", "Hostnames", num(d.hostnames)), kpi("server", "Unique IPs", num(d.ips)),
        kpi("building", "Organizations", num(d.organizations)), kpi("file", "Source files", num(d.files)),
        kpi("clock", "Last full sync", d.last_update ? ago(d.last_update) : "-"));
      if (d.last_update) $("dbstats").lastChild.title = fmt(d.last_update);
      box.hidden = false;
    } catch (_) {
      box.hidden = true;
    }
  }

  async function health() {
    const h = $("health");
    const set = (cls, label) => { h.className = "status " + cls; h.querySelector(".label").textContent = label; h.title = label; };
    try {
      const d = await api("/health");
      if (d.status === "ok") set("ok", "Operational"); else set("warn", "Importing…");
    } catch (_) {
      set("err", "API unreachable");
    }
  }

  const THEMES = ["auto", "light", "dark"];
  const THEME_ICON = { auto: "monitor", light: "sun", dark: "moon" };
  function renderThemeBtn() {
    const pref = localStorage.getItem("theme") || "auto";
    const b = $("themeBtn");
    b.replaceChildren(icon(THEME_ICON[pref]));
    b.title = "Theme: " + pref;
  }
  $("themeBtn").addEventListener("click", () => {
    const pref = localStorage.getItem("theme") || "auto";
    localStorage.setItem("theme", THEMES[(THEMES.indexOf(pref) + 1) % THEMES.length]);
    window.applyTheme();
    renderThemeBtn();
  });
  renderThemeBtn();

  document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => { setMode(b.dataset.mode); $("q").focus(); }));
  $("form").addEventListener("submit", (e) => { e.preventDefault(); run(false); });
  document.addEventListener("keydown", (e) => {
    const typing = /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement.tagName);
    if (e.key === "/" && !typing && !$("settings").open) { e.preventDefault(); $("q").focus(); $("q").select(); }
  });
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
  if (!mobile.matches) $("q").focus();
  health();
  loadStats();
})();
