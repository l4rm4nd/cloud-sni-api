(() => {
  const $ = (id) => document.getElementById(id);
  const cfgUrl = (window.CONFIG && window.CONFIG.apiUrl) || "http://127.0.0.1:9876";
  let mode = "domain";
  let last = null; // pagination state of the last domain search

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

  function chip(text, onShift) {
    const c = el("button", "chip", text);
    c.type = "button";
    c.title = "Click to copy" + (onShift ? ", shift-click to look up" : "");
    c.addEventListener("click", (e) => {
      if (e.shiftKey && onShift) return onShift();
      if (navigator.clipboard) navigator.clipboard.writeText(text).catch(() => {});
    });
    return c;
  }

  function renderDomain(d, append) {
    const root = $("results");
    if (!append) root.replaceChildren();
    root.hidden = false;
    last = d.next_cursor ? { cursor: d.next_cursor } : null;

    let box;
    if (!append) {
      const ipCount = new Set(d.hostnames.flatMap((h) => h.ips.map((i) => i.ip))).size;
      root.appendChild(el("div", "stats", null, [
        stat("Hostnames", d.hostnames.length), stat("Unique IPs", ipCount), stat("/24 ranges", d.ranges.length),
      ]));
      if (d.shared_suffix) msg("This domain is a multi-tenant cloud suffix: hits belong to unrelated customers.", "warn");
      else if (d.under_shared_suffix) msg("Below shared suffix " + d.under_shared_suffix + ": confirm ownership separately.", "warn");
      root.appendChild(el("h2", "sec", "Hostnames"));
      box = el("div");
      box.id = "hostsBox";
      root.appendChild(box);
    } else {
      box = $("hostsBox");
    }

    d.hostnames.forEach((h) => {
      const title = el("h3", null, h.hostname);
      if (h.wildcard) title.appendChild(el("span", "tag warn", "wildcard only"));
      const chips = el("div", "chips", null, h.ips.map((i) => chip(i.ip, () => { setMode("ip"); $("q").value = i.ip; run(false); })));
      box.appendChild(el("div", "card", null, [
        title, el("div", "meta", "First seen " + fmt(h.first_seen) + " · Last seen " + fmt(h.last_seen)), chips,
      ]));
    });

    if (!append && d.ranges.length) {
      root.appendChild(el("h2", "sec", "IP ranges"));
      d.ranges.forEach((r) => {
        root.appendChild(el("div", "card", null, [
          el("h3", null, r.cidr, [el("span", "tag", r.hostnames.length + " host(s)")]),
          el("div", "chips", null, r.hostnames.map((n) => chip(n))),
        ]));
      });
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
    if (!append && !d.hostnames.length) { root.hidden = true; msg("No results.", ""); }
  }

  function renderIp(d) {
    const root = $("results");
    root.replaceChildren();
    root.hidden = false;
    root.appendChild(el("div", "stats", null, [stat("IP", d.ip), stat("Hostnames", d.hostnames.length)]));
    d.hostnames.forEach((h) => {
      root.appendChild(el("div", "card", null, [
        el("h3", null, h.hostname),
        el("div", "meta", "First seen " + fmt(h.first_seen) + " · Last seen " + fmt(h.last_seen)),
      ]));
    });
    if (!d.hostnames.length) { root.hidden = true; msg("No results.", ""); }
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
    $("q").placeholder = m === "ip" ? "1.2.3.4" : "example.com";
    $("opts").hidden = m === "ip";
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
  });
  health();
})();
