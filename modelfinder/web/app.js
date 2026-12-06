
(() => {
  "use strict";

  const CHUNK = 60;

  const els = {
    grid: document.getElementById("grid"),
    sentinel: document.getElementById("sentinel"),
    empty: document.getElementById("empty"),
    search: document.getElementById("search"),
    sort: document.getElementById("sort"),
    tileSize: document.getElementById("tile-size"),
    tileSizeValue: document.getElementById("tile-size-value"),
    chips: document.getElementById("license-chips"),
    ratedOnly: document.getElementById("rated-only"),
    count: document.getElementById("count"),
    toast: document.getElementById("toast"),
    palette: document.getElementById("palette"),
    commandForm: document.getElementById("command-form"),
    commandInput: document.getElementById("command-input"),
    commandRun: document.getElementById("command-run"),
    commandLog: document.getElementById("command-log"),
    runCommand: document.getElementById("run-command"),
    refresh: document.getElementById("refresh"),
    undo: document.getElementById("undo"),
    clearAll: document.getElementById("clear-all"),
    emptyAuthors: document.getElementById("empty-authors"),
    fetchForm: document.getElementById("fetch-form"),
    fetchQuery: document.getElementById("fetch-query"),
    fetchLicenses: document.getElementById("fetch-licenses"),
    fetchLimit: document.getElementById("fetch-limit"),
    fetchScan: document.getElementById("fetch-scan"),
    fetchAny: document.getElementById("fetch-any"),
    fetchAdvanced: document.getElementById("fetch-advanced"),
    commandPanel: document.getElementById("command-panel"),
    fetchAuthor: document.getElementById("fetch-author"),
    fetchTags: document.getElementById("fetch-tags"),
    fetchTagMode: document.getElementById("fetch-tag-mode"),
    fetchList: document.getElementById("fetch-list"),
    fetchLimitNote: document.getElementById("fetch-limit-note"),
    selectAll: document.getElementById("select-all"),
    selectAuthors: document.getElementById("select-authors"),
    selectRatings: document.getElementById("select-ratings"),
    selbar: document.getElementById("selbar"),
    selbarCount: document.getElementById("selbar-count"),
    selbarDelete: document.getElementById("selbar-delete"),
    selbarClear: document.getElementById("selbar-clear"),
    jobbar: document.getElementById("jobbar"),
    jobbarTitle: document.getElementById("jobbar-title"),
    jobbarLog: document.getElementById("jobbar-log"),
    jobbarSpinner: document.getElementById("jobbar-spinner"),
    jobbarClose: document.getElementById("jobbar-close"),
    reviewThumbs: document.getElementById("review-thumbs"),
    reviewThumbsBlock: document.getElementById("review-thumbs-block"),
    editAuthors: document.getElementById("edit-authors"),
    authorsPanel: document.getElementById("authors-panel"),
    authorsText: document.getElementById("authors-text"),
    authorsSave: document.getElementById("authors-save"),
    authorsScan: document.getElementById("authors-scan"),
    authorsStatus: document.getElementById("authors-status"),
    authorsClose: document.getElementById("authors-close"),
    modal: document.getElementById("modal"),
    reviewImg: document.getElementById("review-img"),
    reviewTitle: document.getElementById("review-title"),
    reviewMeta: document.getElementById("review-meta"),
    reviewStars: document.getElementById("review-stars"),
    reviewNotes: document.getElementById("review-notes"),
    reviewLink: document.getElementById("review-link"),
    reviewSave: document.getElementById("review-save"),
    reviewCancel: document.getElementById("review-cancel"),
    reviewClose: document.getElementById("review-close"),
    emptyRun: document.getElementById("empty-run"),
    sites: document.getElementById("sites"),
    scope: document.getElementById("scope"),
    loginPanel: document.getElementById("login-panel"),
    loginTitle: document.getElementById("login-title"),
    loginHint: document.getElementById("login-hint"),
    loginBrowser: document.getElementById("login-browser"),
    loginCookies: document.getElementById("login-cookies"),
    loginSave: document.getElementById("login-save"),
    loginStatus: document.getElementById("login-status"),
    loginClose: document.getElementById("login-close"),
    fetchSite: document.getElementById("fetch-site"),
    fetchUrl: document.getElementById("fetch-url"),
    fetchUrlRow: document.getElementById("fetch-url-row"),
    fetchPrintables: document.getElementById("fetch-printables"),
    fetchLicensesCults: document.getElementById("fetch-licenses-cults"),
    fetchLicensesSketchfab: document.getElementById("fetch-licenses-sketchfab"),
    fetchAnySketchfab: document.getElementById("fetch-any-sketchfab"),
    fetchListRow: document.getElementById("fetch-list-row"),
    fetchPaidRow: document.getElementById("fetch-paid-row"),
    fetchRestrictedRow: document.getElementById("fetch-restricted-row"),
    fetchRestricted: document.getElementById("fetch-restricted"),
    fetchLink: document.getElementById("fetch-link"),
    fetchLinkAdd: document.getElementById("fetch-link-add"),
    fetchPaid: document.getElementById("fetch-paid"),
    loginCookiesLabel: document.getElementById("login-cookies-label"),
  };

  const state = {
    items: [],
    byKey: new Map(),
    meta: null,
    undo: null,
    undoBusy: false,
    sources: [],
    site: "all",
    loginSource: null,
    loginPoll: null,
    query: "",
    sort: "latest-downloaded",
    licenses: new Set(),
    ratedOnly: false,
    selected: new Set(),
    view: [],
    shown: 0,
    modalKey: null,
    modalRating: 0,
    polling: null,
  };

  const norm = (value) =>
    (value ?? "")
      .toString()
      .toLowerCase()
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/[^\p{L}\p{N}]+/gu, " ")
      .trim();

  const esc = (value) =>
    (value ?? "").toString().replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    })[c]);

  const num = (value) => {
    const n = Number(value) || 0;
    if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
    if (n >= 1_000) return `${(n / 1_000).toFixed(1).replace(/\.0$/, "")}k`;
    return String(n);
  };

  const dateLabel = (iso) => {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
  };

  const money = (value) => {
    const n = Number(value) || 0;
    if (!n) return "";
    return `$${n >= 100 ? Math.round(n) : n.toFixed(2).replace(/\.00$/, "")}`;
  };

  const dateValue = (item) => {
    const t = Date.parse(item.published || "");
    return Number.isNaN(t) ? 0 : t;
  };

  const addedValue = (item) => {
    const t = Date.parse(item.addedAt || "");
    return Number.isNaN(t) ? 0 : t;
  };

  const keyOf = (item) => `${item.source}:${item.id}`;

  const TILE_SCALE_KEY = "mf.tileScale";

  function applyTileScale(scale) {
    const clamped = Math.min(1.6, Math.max(0.75, Number.isFinite(scale) ? scale : 1));
    document.documentElement.style.setProperty("--tile-scale", String(clamped));
    if (els.tileSize) els.tileSize.value = String(Math.round(clamped * 100));
    if (els.tileSizeValue) els.tileSizeValue.textContent = `${Math.round(clamped * 100)}%`;
  }

  function loadTileScale() {
    let scale = 1;
    try {
      const stored = localStorage.getItem(TILE_SCALE_KEY);
      const n = stored === null ? NaN : Number(stored);
      if (Number.isFinite(n)) scale = n;
    } catch {
    }
    applyTileScale(scale);
  }

  function saveTileScale() {
    try {
      localStorage.setItem(TILE_SCALE_KEY, String(Number(els.tileSize?.value) / 100));
    } catch {
    }
  }

  async function openInBrowser(item) {
    if (!item) return;
    try {
      const response = await fetch("/api/open", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source: item.source, id: item.id }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(
          payload.error === "not found"
            ? "the running app server is older than this page - close the app window and start it again"
            : payload.error || "could not open the model page"
        );
      }
    } catch (error) {
      toast(error.message, "error");
    }
  }

  let toastTimer = null;
  function toast(message, kind = "ok") {
    els.toast.textContent = message;
    els.toast.classList.toggle("toast--error", kind === "error");
    els.toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { els.toast.hidden = true; }, kind === "error" ? 5000 : 2600);
  }

  const SEARCH_FIELDS = [
    (item) => item.title,
    (item) => (item.tags || []).join(" "),
    (item) => `${item.author?.name || ""} ${item.author?.handle || ""}`,
    (item) => item.category,
    (item) => item.license?.abbr,
  ];
  const FIELD_WEIGHTS = [1, 0.85, 0.6, 0.45, 0.3];

  function subsequenceScore(token, text) {
    if (token.length < 4) return 0;
    let ti = 0, first = -1, last = -1, gaps = 0, wordStarts = 0;
    for (let i = 0; i < text.length && ti < token.length; i += 1) {
      if (text[i] !== token[ti]) continue;
      if (first === -1) first = i;
      if (last !== -1) gaps += i - last - 1;
      if (i === 0 || text[i - 1] === " ") wordStarts += 1;
      last = i;
      ti += 1;
    }
    if (ti !== token.length) return 0;
    if (first !== 0 && text[first - 1] !== " ") return 0;
    const score = 40 + wordStarts * 8 - gaps * 2;
    return score >= 30 ? score : 0;
  }

  function fieldsOf(item) {
    if (!item._fields) item._fields = SEARCH_FIELDS.map((get) => norm(get(item)));
    return item._fields;
  }

  function fieldScore(token, t, fuzzy = false) {
    if (!t) return 0;

    let best = 0;
    for (const word of t.split(" ")) {
      if (word === token) return 100;
      if (word.startsWith(token)) {
        best = Math.max(best, 92 - Math.min(20, word.length - token.length) * 0.6);
      }
    }
    if (best) return best;

    if (token.length <= 2) return 0;

    const at = t.indexOf(token);
    if (at !== -1) {
      const onBoundary = at === 0 || t[at - 1] === " ";
      return onBoundary ? 74 : Math.max(40, 64 - Math.min(24, at));
    }

    return fuzzy ? subsequenceScore(token, t) : 0;
  }

  function tokenScore(token, item) {
    const fields = fieldsOf(item);
    let best = 0;
    for (let i = 0; i < fields.length; i += 1) {
      const score = fieldScore(token, fields[i], i === 0) * FIELD_WEIGHTS[i];
      if (score > best) best = score;
    }
    return best;
  }

  const STOPWORDS = new Set(["a", "an", "the", "of", "for", "in", "on", "to", "with"]);

  function searchTokens(query) {
    const tokens = query.split(" ").filter(Boolean);
    if (tokens.length === 1) return tokens;
    const kept = tokens.filter((token) => !STOPWORDS.has(token));
    return kept.length ? kept : tokens;
  }

  function scoreItem(tokens, item) {
    if (!tokens.length) return 0;
    let total = 0;
    for (const token of tokens) {
      const score = tokenScore(token, item);
      if (!score) return 0;
      total += score;
    }
    const inTitle = tokens.every((token) => fieldScore(token, fieldsOf(item)[0], true) > 0);
    return total / tokens.length + (inTitle ? 6 : 0);
  }

  const SORTS = {
    "latest-downloaded": (a, b) => addedValue(b) - addedValue(a) || dateValue(b) - dateValue(a),
    newest: (a, b) => dateValue(b) - dateValue(a),
    oldest: (a, b) => dateValue(a) - dateValue(b),
    title: (a, b) => (a.title || "").localeCompare(b.title || ""),
    downloads: (a, b) => (b.stats.downloads || 0) - (a.stats.downloads || 0),
    likes: (a, b) => (b.stats.likes || 0) - (a.stats.likes || 0),
    "site-rating": (a, b) => (b.stats.rating || 0) - (a.stats.rating || 0),
    "my-rating": (a, b) =>
      (b.review?.rating || 0) - (a.review?.rating || 0) || dateValue(b) - dateValue(a),
    "recently-rated": (a, b) =>
      Date.parse(b.review?.updatedAt || 0) - Date.parse(a.review?.updatedAt || 0),
  };

  const STAR_PATH =
    "m12 3.6 2.7 5.5 6 .9-4.35 4.25 1.03 6-5.38-2.83L6.62 20.2l1.03-6L3.3 10l6-.9L12 3.6Z";

  function starIcon() {
    return `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${STAR_PATH}" fill="currentColor"/></svg>`;
  }

  function starsHTML(key, rating, extra = "") {
    let html = `<div class="stars ${extra}" role="group" aria-label="Your rating">`;
    for (let i = 1; i <= 5; i += 1) {
      html += `<button type="button" class="star ${i <= rating ? "is-on" : ""}"
        data-star="${i}" data-key="${esc(key)}" aria-label="${i} star${i === 1 ? "" : "s"}"
        aria-pressed="${i <= rating}" title="${i} / 5">${starIcon()}</button>`;
    }
    return `${html}</div>`;
  }

  function cardHTML(item) {
    const key = keyOf(item);
    const rating = item.review?.rating || 0;
    const hasNote = Boolean((item.review?.notes || "").trim());
    const license = item.license?.abbr || "unknown";
    const price = money(item.price);
    const priceBadge = price || item.premium
      ? `<span class="badge badge--price">${esc(price || "Club")}</span>`
      : "";
    const image = item.thumbnail
      ? `<img src="${esc(item.thumbnail)}" alt="" loading="lazy" decoding="async">`
      : `<div class="thumb__fallback"><svg viewBox="0 0 24 24"><path d="M4 5h16v14H4z" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="m4 15 4.5-4.5L14 16" fill="none" stroke="currentColor" stroke-width="1.4"/></svg></div>`;

    return `
<article class="card${state.selected.has(key) ? " is-selected" : ""}" data-key="${esc(key)}">
  <a class="card__main" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer" title="${esc(item.title)}">
    <div class="thumb">
      ${image}
      <span class="badge">${esc(license)}</span>
      ${priceBadge}
      ${rating ? `<span class="badge badge--mine">${rating}★</span>` : ""}
    </div>
    <div class="card__head">
      <h3 class="card__title">${esc(item.title)}</h3>
      <p class="card__sub">
        <span>${esc(item.author?.name || item.author?.handle || "unknown")}</span>
        <span class="dot">·</span>
        <span>${esc(dateLabel(item.published))}</span>
      </p>
    </div>
  </a>
  <label class="pick" title="Select for bulk actions">
    <input type="checkbox" class="pick__box" data-key="${esc(key)}"${state.selected.has(key) ? " checked" : ""}
           aria-label="Select ${esc(item.title)}">
    <span class="pick__mark"></span>
  </label>
  <div class="card__foot">
    <span class="card__date">${item.premium ? "Club" : `↓ ${num(item.stats?.downloads)}`}</span>
    ${starsHTML(key, rating)}
    <button type="button" class="note-btn ${hasNote ? "has-note" : ""}" data-key="${esc(key)}"
      aria-label="Notes for ${esc(item.title)}" title="${hasNote ? "Edit notes" : "Add notes"}">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 5h14v10l-4 4H5V5Z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/><path d="M8 9h8M8 12.5h5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
    </button>
    <button type="button" class="del-btn" data-key="${esc(key)}"
      aria-label="Delete ${esc(item.title)}" title="Delete from library">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 7h14M10 7V4.5h4V7M7 7l1 13h8l1-13" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>
    </button>
  </div>
</article>`;
  }

  function hydrateImages(root) {
    root.querySelectorAll(".thumb img").forEach((img) => {
      const card = img.closest(".card");
      if (!card) return;
      const done = () => card.classList.add("is-loaded");
      if (img.complete && img.naturalWidth > 0) { done(); return; }
      img.addEventListener("load", done, { once: true });
      img.addEventListener("error", () => {
        card.classList.add("is-loaded");
        img.remove();
      }, { once: true });
    });
    root.querySelectorAll(".card").forEach((card) => {
      if (card.querySelector(".thumb img")) return;
      card.classList.add("is-loaded");
    });
  }

  function replaceCard(item) {
    const node = els.grid.querySelector(`.card[data-key="${CSS.escape(keyOf(item))}"]`);
    if (!node) return;
    const wrapper = document.createElement("div");
    wrapper.innerHTML = cardHTML(item).trim();
    const next = wrapper.firstElementChild;
    node.replaceWith(next);
    hydrateImages(next);
  }

  function renderChunk() {
    const slice = state.view.slice(state.shown, state.shown + CHUNK);
    if (!slice.length) return;
    const wrapper = document.createElement("div");
    wrapper.innerHTML = slice.map(cardHTML).join("");
    const cards = Array.from(wrapper.children);
    cards.forEach((card) => els.grid.appendChild(card));
    hydrateImages(els.grid);
    state.shown += cards.length;
  }

  function fillViewport() {
    let guard = 0;
    while (state.shown < state.view.length && guard < 400) {
      const top = els.sentinel.getBoundingClientRect().top;
      if (top > window.innerHeight + 600) return;
      const before = state.shown;
      renderChunk();
      if (state.shown === before) return;
      guard += 1;
    }
  }

  function updateCount() {
    const total = state.items.length;
    const shown = state.view.length;
    els.count.textContent = shown === total
      ? `${total.toLocaleString()} model${total === 1 ? "" : "s"}`
      : `${shown.toLocaleString()} of ${total.toLocaleString()}`;
  }

  function renderChips() {
    const licenses = state.meta?.licenses || [];
    if (!licenses.length) { els.chips.innerHTML = ""; return; }
    els.chips.innerHTML = licenses.map((entry) => `
      <button type="button" class="chip" data-license="${esc(entry.abbr)}"
        aria-pressed="${state.licenses.has(entry.abbr)}">
        ${esc(entry.abbr)}<span class="chip__n">${entry.count}</span>
      </button>`).join("");
  }

  function renderSites() {
    const counts = new Map();
    for (const item of state.items) {
      counts.set(item.source, (counts.get(item.source) || 0) + 1);
    }
    const tabs = [{ name: "all", label: "All models", count: state.items.length, auth: null }].concat(
      (state.sources || []).map((site) => ({ ...site, count: counts.get(site.name) || 0 }))
    );
    if (!tabs.some((tab) => tab.name === state.site)) state.site = "all";

    if (els.sites) {
      els.sites.innerHTML = tabs.map((tab) => {
        const active = state.site === tab.name;
        const login = tab.name === "all" ? "" : `
          <button type="button" class="site-tab__login${tab.authenticated ? " is-on" : ""}"
            data-login="${esc(tab.name)}"
            title="${tab.authenticated ? "Signed in - click to refresh the session" : `Sign in to ${esc(tab.label)}`}"
            aria-label="${tab.authenticated ? "Signed in to" : "Sign in to"} ${esc(tab.label)}">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14.2 7.8a4.2 4.2 0 1 0-3.7 6.4h1.5v2h2v2h2.4l2.1-2.1V12a4.2 4.2 0 0 0-4.3-4.2Z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>
          </button>`;
        return `<div class="site-tab${active ? " is-active" : ""}" role="presentation">
          <button type="button" class="site-tab__main" data-site="${esc(tab.name)}" role="tab"
            aria-selected="${active}">
            <span>${esc(tab.label)}</span>
            <span class="site-tab__count">${Number(tab.count || 0).toLocaleString()}</span>
          </button>
          ${login}
        </div>`;
      }).join("");
    }

    if (els.scope) {
      els.scope.innerHTML = tabs
        .map((tab) => `<option value="${esc(tab.name)}">${tab.name === "all" ? "All sites" : esc(tab.label)}</option>`)
        .join("");
      els.scope.value = state.site;
    }
  }

  function setSite(name) {
    state.site = name || "all";
    if (els.scope) els.scope.value = state.site;
    renderSites();
    apply();
  }

  async function refreshSources() {
    try {
      const response = await fetch("/api/sources", { cache: "no-store" });
      if (response.ok) {
        const payload = await response.json();
        state.sources = payload.sources || [];
      }
    } catch {
    }
    if (!state.sources.length) {
      const names = [...new Set(state.items.map((item) => item.source))];
      state.sources = names.map((name) => ({ name, label: name, authenticated: false, count: 0 }));
    }
    renderSites();
  }

  function openLogin(name) {
    const site = (state.sources || []).find((entry) => entry.name === name);
    const tokenSite = name === "sketchfab";
    state.loginSource = name;
    els.loginTitle.textContent = `Sign in to ${site?.label || name}`;
    const expiry = site?.expiresAt ? new Date(site.expiresAt).toLocaleString() : "";
    els.loginHint.textContent = tokenSite
      ? "Sketchfab uses a personal API token instead of browser cookies. Open sketchfab.com/settings/password, copy the token from the API section and paste it here. Public models can be read without one."
      : site?.expired
        ? `The saved token expired${expiry ? ` on ${expiry}` : ""}. ${site.label} only renews it inside the logged-in browser, so use "Open Chrome to sign in" (or paste a fresh Cookie header).`
        : site?.authenticated
          ? `A session is already saved${site.capturedAt ? ` (captured ${new Date(site.capturedAt).toLocaleString()})` : ""}${expiry ? `, valid until ${expiry}` : ""}. Paste fresh cookies to replace it, or open Chrome to sign in again.`
          : "Open Chrome and sign in, or paste the Cookie header from a logged-in request.";
    els.loginCookies.value = "";
    els.loginCookies.placeholder = tokenSite
      ? "paste the API token"
      : name === "printables"
        ? "auth.access_token=…; csrftoken=…"
        : "_session_id=…; cf_clearance=…";
    els.loginCookiesLabel.textContent = tokenSite
      ? "API token"
      : "Or paste the Cookie header from a logged-in request";
    els.loginBrowser.hidden = tokenSite;
    els.loginSave.textContent = tokenSite ? "Save token" : "Save cookies";
    els.loginStatus.textContent = "";
    els.loginPanel.hidden = false;
    els.loginCookies.focus();
  }

  function closeLogin() {
    els.loginPanel.hidden = true;
    state.loginSource = null;
    clearInterval(state.loginPoll);
    state.loginPoll = null;
  }

  async function startBrowserLogin() {
    const source = state.loginSource;
    if (!source) return;
    els.loginBrowser.disabled = true;
    els.loginStatus.textContent = "opening Chrome…";
    try {
      const response = await fetch("/api/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "could not open the login window");
      const startedAt = Number(payload.startedAt) || Date.now() / 1000;
      els.loginStatus.textContent = "sign in in the Chrome window - waiting for a fresh session…";
      clearInterval(state.loginPoll);
      let attempts = 0;
      state.loginPoll = setInterval(async () => {
        attempts += 1;
        let status = null;
        try {
          const res = await fetch(`/api/login/status?source=${encodeURIComponent(source)}`, {
            cache: "no-store",
          });
          if (res.ok) status = await res.json();
        } catch {
        }
        await refreshSources();
        const savedAt = status?.savedAt ? Date.parse(status.savedAt) / 1000 : 0;

        if (status?.authenticated && savedAt >= startedAt - 2) {
          clearInterval(state.loginPoll);
          state.loginPoll = null;
          els.loginStatus.textContent = "signed in";
          els.loginBrowser.disabled = false;
          await load();
          toast(`Signed in to ${source}`);
          return;
        }
        if (status && !status.running && status.exitCode != null) {
          clearInterval(state.loginPoll);
          state.loginPoll = null;
          els.loginBrowser.disabled = false;
          const detail = status.log ? status.log.split("\n").filter(Boolean).slice(-1)[0] : "";
          els.loginStatus.textContent = `the login window closed without a fresh session${
            detail ? ` - ${detail}` : ""}`;
          toast("Login did not complete", "error");
          return;
        }
        if (attempts > 240) {
          clearInterval(state.loginPoll);
          state.loginPoll = null;
          els.loginBrowser.disabled = false;
          els.loginStatus.textContent = "no session yet - finish the sign-in in the Chrome window";
        }
      }, 2500);
    } catch (error) {
      els.loginStatus.textContent = error.message;
      els.loginBrowser.disabled = false;
      toast(error.message, "error");
    }
  }

  async function saveCookies() {
    const source = state.loginSource;
    const text = els.loginCookies.value.trim();
    if (!source || !text) {
      els.loginStatus.textContent = "paste the Cookie header first";
      return;
    }
    els.loginSave.disabled = true;
    els.loginStatus.textContent = "saving…";
    try {
      const response = await fetch("/api/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source, cookies: text }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "could not save the cookies");
      await refreshSources();
      if (!payload.authenticated) {
        els.loginStatus.textContent = "saved, but no login cookie was found";
        return;
      }
      if (payload.verified === false) {
        els.loginStatus.textContent = "saved, but the site did not accept them";
        return;
      }
      toast("Session saved");
      closeLogin();
      await load();
    } catch (error) {
      els.loginStatus.textContent = error.message;
      toast(error.message, "error");
    } finally {
      els.loginSave.disabled = false;
    }
  }

  function apply() {
    const query = norm(state.query);
    let list = state.items;

    if (state.site !== "all") {
      list = list.filter((item) => item.source === state.site);
    }

    if (state.licenses.size) {
      list = list.filter((item) => state.licenses.has(item.license?.abbr || "unknown"));
    }
    if (state.ratedOnly) {
      list = list.filter((item) => (item.review?.rating || 0) > 0);
    }

    if (query) {
      const tokens = searchTokens(query);
      const scored = [];
      for (const item of list) {
        const score = scoreItem(tokens, item);
        if (score > 0) scored.push({ item, score });
      }
      if (state.sort === "relevance") {
        scored.sort((a, b) => b.score - a.score || (b.item.stats.downloads || 0) - (a.item.stats.downloads || 0));
        list = scored.map((entry) => entry.item);
      } else {
        list = scored.map((entry) => entry.item).sort(SORTS[state.sort] || SORTS.newest);
      }
    } else {
      list = [...list].sort(SORTS[state.sort === "relevance" ? "newest" : state.sort] || SORTS.newest);
    }

    state.view = list;
    state.shown = 0;
    els.grid.innerHTML = "";
    els.empty.hidden = state.items.length > 0;
    updateCount();
    renderChunk();
    fillViewport();

    if (!list.length && state.items.length > 0) {
      els.grid.innerHTML = `<p class="count" style="grid-column:1/-1;padding:28px 2px">No models match those filters.</p>`;
    }
  }

  async function setRating(item, rating) {
    const previous = item.review ? { ...item.review } : null;
    const notes = previous?.notes || "";
    item.review = { rating, notes, updatedAt: new Date().toISOString() };
    state.byKey.set(keyOf(item), item);
    replaceCard(item);

    try {
      const response = await fetch("/api/review", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source: item.source, id: item.id, rating, notes }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "could not save rating");
      item.review = payload.review;
      replaceCard(item);
      if (state.ratedOnly && !(rating > 0)) apply();
    } catch (error) {
      item.review = previous;
      replaceCard(item);
      toast(error.message, "error");
    }
  }

  function renderSelbar() {
    const count = state.selected.size;
    els.selbar.hidden = count === 0;
    els.selbarCount.textContent = `${count} selected`;
    els.selbarDelete.disabled = count === 0;
  }

  function setSelected(key, on) {
    if (on) state.selected.add(key);
    else state.selected.delete(key);
    const card = els.grid.querySelector(`.card[data-key="${CSS.escape(key)}"]`);
    if (card) card.classList.toggle("is-selected", on);
    renderSelbar();
  }

  function clearSelection() {
    state.selected.clear();
    els.grid.querySelectorAll(".pick__box:checked").forEach((box) => { box.checked = false; });
    els.grid.querySelectorAll(".card.is-selected").forEach((card) => card.classList.remove("is-selected"));
    renderSelbar();
  }

  const authorOf = (item) => item.author?.name || item.author?.handle || "unknown";

  function syncSelectionDom() {
    els.grid.querySelectorAll(".card").forEach((card) => {
      const on = state.selected.has(card.dataset.key);
      card.classList.toggle("is-selected", on);
      const box = card.querySelector(".pick__box");
      if (box) box.checked = on;
    });
  }

  function renderSelectAll() {
    if (!els.selectAll) return;
    const authors = new Map();
    const ratings = new Map([[5, 0], [4, 0], [3, 0], [2, 0], [1, 0], [0, 0]]);
    for (const item of state.items) {
      const name = authorOf(item);
      authors.set(name, (authors.get(name) || 0) + 1);
      const rating = item.review?.rating || 0;
      ratings.set(rating, (ratings.get(rating) || 0) + 1);
    }
    els.selectAuthors.innerHTML = [...authors.entries()]
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
      .map(([name, count]) => `<option value="author:${esc(name)}">${esc(name)} (${count})</option>`)
      .join("");
    els.selectRatings.innerHTML = [5, 4, 3, 2, 1, 0].map((rating) => {
      const label = rating ? `${rating} star${rating === 1 ? "" : "s"}` : "No rating";
      return `<option value="rating:${rating}">${label} (${ratings.get(rating) || 0})</option>`;
    }).join("");
    els.selectAll.disabled = state.items.length === 0;
  }

  function selectMatching(predicate, label) {
    const keys = state.items.filter(predicate).map(keyOf);
    if (!keys.length) {
      toast("Nothing to select there", "error");
      return;
    }
    state.selected = new Set(keys);
    syncSelectionDom();
    renderSelbar();
    toast(`Selected ${keys.length.toLocaleString()} model${keys.length === 1 ? "" : "s"} ${label}`);
  }

  function removeFromState(item) {
    const key = keyOf(item);
    state.items = state.items.filter((entry) => keyOf(entry) !== key);
    state.byKey.delete(key);
    state.selected.delete(key);

    if (state.meta) {
      state.meta.count = Math.max(0, (state.meta.count || 1) - 1);
      if (item.review?.rating) {
        state.meta.reviewed = Math.max(0, (state.meta.reviewed || 1) - 1);
      }
      const abbr = item.license?.abbr || "unknown";
      const entry = (state.meta.licenses || []).find((lic) => lic.abbr === abbr);
      if (entry) entry.count = Math.max(0, entry.count - 1);
      state.meta.licenses = (state.meta.licenses || []).filter((lic) => lic.count > 0);
    }

    const index = state.view.findIndex((entry) => keyOf(entry) === key);
    if (index !== -1) state.view.splice(index, 1);
    const card = els.grid.querySelector(`.card[data-key="${CSS.escape(key)}"]`);
    if (card) card.remove();

    if (index !== -1 && index < state.shown) {
      state.shown -= 1;
      renderChunk();
    }

    renderChips();
    renderSelectAll();
    renderSites();
    renderSelbar();
    updateCount();
    els.empty.hidden = state.items.length > 0;
    if (!state.view.length && state.items.length > 0) {
      els.grid.innerHTML = `<p class="count" style="grid-column:1/-1;padding:28px 2px">No models match those filters.</p>`;
    }
  }

  async function deleteModel(item) {
    if (!item) return;
    const ok = window.confirm(
      `Delete \u201c${item.title}\u201d from the library?\n\n` +
      "Its rating, notes and cached thumbnail are removed too."
    );
    if (!ok) return;

    try {
      const response = await fetch("/api/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source: item.source, id: item.id }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "could not delete the model");
      removeFromState(item);
      toast("Model deleted");
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function deleteSelected() {
    const items = [...state.selected].map((key) => state.byKey.get(key)).filter(Boolean);
    if (!items.length) return;
    const ok = window.confirm(
      `Delete ${items.length} selected model${items.length === 1 ? "" : "s"}?\n\n` +
      "Their ratings, notes and cached thumbnails are removed too."
    );
    if (!ok) return;

    try {
      const response = await fetch("/api/delete-many", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items: items.map((item) => ({ source: item.source, id: item.id })) }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "could not delete the selection");
      clearSelection();
      await load();
      toast(`Deleted ${Number(payload.deleted || 0)} model${payload.deleted === 1 ? "" : "s"}`);
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function deleteAll() {
    if (!state.items.length) {
      toast("The library is already empty");
      return;
    }
    const count = state.items.length;
    const ok = window.confirm(
      `Delete all ${count.toLocaleString()} models?\n\n` +
      "Ratings, notes and every cached thumbnail are removed too. The Undo button puts them back."
    );
    if (!ok) return;

    try {
      const response = await fetch("/api/clear", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirm: "DELETE" }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "could not clear the library");
      await load();
      toast(`Deleted ${Number(payload.deleted || 0).toLocaleString()} models`);
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function refreshUndo() {
    try {
      const response = await fetch("/api/undo", { cache: "no-store" });
      const payload = response.ok ? await response.json() : { available: false };
      state.undo = payload.available ? payload : null;
      els.undo.hidden = !state.undo;
      const removed = Number(state.undo?.removed || 0);
      els.undo.title = state.undo
        ? `Undo the last delete (${removed.toLocaleString()} model${removed === 1 ? "" : "s"})`
        : "Undo the last delete";
    } catch {
      state.undo = null;
      els.undo.hidden = true;
    }
  }

  async function undoLast() {
    if (state.undoBusy) return;
    state.undoBusy = true;
    els.undo.disabled = true;
    try {
      const response = await fetch("/api/undo", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "could not undo the delete");
      await load();
      const restored = Number(payload.restored || 0);
      toast(`Restored ${restored.toLocaleString()} model${restored === 1 ? "" : "s"}`);
    } catch (error) {
      toast(error.message, "error");
    } finally {
      state.undoBusy = false;
      els.undo.disabled = false;
      await refreshUndo();
    }
  }

  async function openAuthors() {
    els.authorsPanel.hidden = false;
    els.authorsStatus.textContent = "loading…";
    els.authorsText.value = "";
    try {
      const response = await fetch("/api/authors", { cache: "no-store" });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "could not read authors.txt");
      els.authorsText.value = payload.text || "";
      els.authorsStatus.textContent = payload.exists ? "" : "authors.txt will be created on save";
      els.authorsText.focus();
      els.authorsText.setSelectionRange(els.authorsText.value.length, els.authorsText.value.length);
    } catch (error) {
      els.authorsStatus.textContent = error.message;
      toast(error.message, "error");
    }
  }

  function closeAuthors() { els.authorsPanel.hidden = true; }

  async function saveAuthors(scan) {
    els.authorsSave.disabled = true;
    els.authorsScan.disabled = true;
    els.authorsStatus.textContent = "saving…";
    try {
      const response = await fetch("/api/authors", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: els.authorsText.value }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "could not save authors.txt");
      const count = Number(payload.entries || 0);
      els.authorsStatus.textContent = `saved ${count} author${count === 1 ? "" : "s"}`;
      if (scan) {
        closeAuthors();
        openPalette("authors");
        runCommand("authors");
      } else {
        toast("authors.txt saved");
      }
    } catch (error) {
      els.authorsStatus.textContent = error.message;
      toast(error.message, "error");
    } finally {
      els.authorsSave.disabled = false;
      els.authorsScan.disabled = false;
    }
  }

  async function loadThumbChoices(item) {
    els.reviewThumbsBlock.hidden = false;
    els.reviewThumbs.innerHTML = '<span class="review__thumb-note">loading images…</span>';
    try {
      const source = encodeURIComponent(item.source);
      const id = encodeURIComponent(item.id);
      const response = await fetch(`/api/images/${source}/${id}`, { cache: "no-store" });
      const type = response.headers.get("Content-Type") || "";
      if (!response.ok || !type.includes("json")) {
        const detail = (await response.text()).replace(/\s+/g, " ").trim().slice(0, 90);
        throw new Error(`the API answered ${response.status} ${type || "(no type)"} - ${detail}`);
      }
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "could not load the gallery");
      if (state.modalKey !== keyOf(item)) return;

      const images = payload.images || [];
      if (!images.length) { els.reviewThumbsBlock.hidden = true; return; }
      els.reviewThumbs.innerHTML = images.map((url) => {
        const current = url === payload.current;
        return `<button type="button" class="thumbpick${current ? " is-current" : ""}" data-url="${esc(url)}"
          title="${current ? "Current thumbnail" : "Use this image"}">
          <img src="/api/image?source=${source}&model=${id}&url=${encodeURIComponent(url)}" alt="" loading="lazy" decoding="async">
        </button>`;
      }).join("");
    } catch (error) {
      if (state.modalKey !== keyOf(item)) return;
      els.reviewThumbsBlock.hidden = false;
      els.reviewThumbs.innerHTML =
        `<span class="review__thumb-note">Could not load the gallery: ${esc(error.message)}</span>`;
    }
  }

  async function chooseThumb(item, url, button) {
    button.classList.add("is-busy");
    try {
      const response = await fetch("/api/thumbnail", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source: item.source, id: item.id, url }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "could not set the thumbnail");

      item.thumbnail = payload.thumbnail;
      item.thumbnailRemote = url;
      state.byKey.set(keyOf(item), item);
      els.reviewImg.src = payload.thumbnail;
      els.reviewImg.style.display = "";
      els.reviewThumbs.querySelectorAll(".thumbpick").forEach((other) => {
        other.classList.toggle("is-current", other === button);
      });
      replaceCard(item);
      toast("Thumbnail updated");
    } catch (error) {
      toast(error.message, "error");
    } finally {
      button.classList.remove("is-busy");
    }
  }

  function openReview(item) {
    if (!item) return;
    state.modalKey = keyOf(item);
    state.modalRating = item.review?.rating || 0;

    els.reviewTitle.textContent = item.title;
    els.reviewMeta.textContent = [
      item.author?.name || item.author?.handle,
      item.license?.abbr,
      money(item.price) || (item.premium ? "club model" : null),
      dateLabel(item.published),
      item.stats?.downloads != null ? `${num(item.stats.downloads)} downloads` : null,
    ].filter(Boolean).join(" · ");
    els.reviewNotes.value = item.review?.notes || "";
    els.reviewLink.href = item.url;

    if (item.thumbnail) {
      els.reviewImg.src = item.thumbnail;
      els.reviewImg.alt = item.title;
      els.reviewImg.style.display = "";
    } else {
      els.reviewImg.removeAttribute("src");
      els.reviewImg.style.display = "none";
    }

    renderModalStars();
    els.modal.hidden = false;
    els.reviewNotes.focus();
    loadThumbChoices(item);
  }

  function renderModalStars() {
    els.reviewStars.innerHTML = starsHTML(state.modalKey || "", state.modalRating, "stars--lg")
      .replace(/data-key="[^"]*"/g, "");
  }

  function closeReview() {
    els.modal.hidden = true;
    state.modalKey = null;
    els.reviewThumbs.innerHTML = "";
    els.reviewThumbsBlock.hidden = true;
  }

  async function saveReview() {
    const item = state.byKey.get(state.modalKey);
    if (!item) { closeReview(); return; }
    const notes = els.reviewNotes.value.trim();
    els.reviewSave.disabled = true;
    try {
      const response = await fetch("/api/review", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source: item.source,
          id: item.id,
          rating: state.modalRating,
          notes,
        }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "could not save review");
      item.review = payload.review;
      state.byKey.set(keyOf(item), item);
      replaceCard(item);
      closeReview();
      toast(state.modalRating ? `Saved ${state.modalRating}★` : "Review cleared");
      if (state.sort === "my-rating" || state.sort === "recently-rated" || state.ratedOnly) apply();
    } catch (error) {
      toast(error.message, "error");
    } finally {
      els.reviewSave.disabled = false;
    }
  }

  const FETCH_LIMIT_DEFAULT = 60;
  const FETCH_LIMIT_MAX = 2000;
  const FETCH_SCAN_MAX = 20000;

  function openPalette(prefill) {
    els.palette.hidden = false;
    if (prefill) {
      openAdvanced(prefill);
    } else {
      els.commandPanel.hidden = true;
      syncFetchSite();
      adoptAuthorSite();
      focusFetchField();
    }
  }

  function focusFetchField() {
    if ((els.fetchSite?.value || "printables") === "cults3d" && els.fetchUrl) {
      els.fetchUrl.focus();
      return;
    }
    if (els.fetchQuery) {
      els.fetchQuery.focus();
      els.fetchQuery.select();
    }
  }

  const AUTHOR_SITES = { printables: "printables.com", sketchfab: "sketchfab.com" };

  function siteOfAuthorLink(text) {
    const value = String(text || "").trim().toLowerCase();
    if (!/^https?:\/\//.test(value)) return null;
    let host;
    try {
      host = new URL(value).hostname.replace(/^www\./, "");
    } catch {
      return null;
    }
    for (const [site, domain] of Object.entries(AUTHOR_SITES)) {
      if (host === domain || host.endsWith(`.${domain}`)) return site;
    }
    return null;
  }

  function adoptAuthorSite() {
    const site = siteOfAuthorLink(els.fetchAuthor?.value);
    if (!site || !els.fetchSite || els.fetchSite.value === site) return;
    els.fetchSite.value = site;
    syncFetchSite();
  }

  function syncFetchSite() {
    const site = els.fetchSite?.value || "printables";
    const cults = site === "cults3d";
    const sketchfab = site === "sketchfab";
    if (els.fetchPrintables) els.fetchPrintables.hidden = cults;
    if (els.fetchUrlRow) els.fetchUrlRow.hidden = !cults;
    if (els.fetchLicenses) els.fetchLicenses.hidden = cults || sketchfab;
    if (els.fetchLicensesCults) els.fetchLicensesCults.hidden = !cults;
    if (els.fetchLicensesSketchfab) els.fetchLicensesSketchfab.hidden = !sketchfab;
    if (els.fetchPaidRow) els.fetchPaidRow.hidden = sketchfab;
    if (sketchfab && els.fetchPaid) els.fetchPaid.value = "any";
    if (els.fetchListRow) els.fetchListRow.hidden = sketchfab;
    if (els.fetchRestrictedRow) els.fetchRestrictedRow.hidden = !sketchfab;
    if (!sketchfab && els.fetchRestricted?.checked) els.fetchRestricted.checked = false;
    if (sketchfab && els.fetchList.checked) {
      els.fetchList.checked = false;
      els.fetchAuthor.disabled = false;
    }
    if (els.fetchAuthor) {
      els.fetchAuthor.placeholder = sketchfab
        ? "@handle or https://sketchfab.com/handle"
        : "@handle or https://www.printables.com/@handle/models";
    }
    if (els.fetchLimitNote) {
      els.fetchLimitNote.textContent = cults
        ? "models to read from this listing (max 2000)"
        : "results to keep (max 2000)";
    }
  }

  function openAdvanced(prefill = "") {
    els.commandPanel.hidden = false;
    els.commandInput.value = prefill;
    els.commandInput.focus();
    els.commandInput.select();
  }

  function quoteArg(value) {
    return '"' + String(value).replace(/[\r\n]+/g, " ").replace(/\\/g, "\\\\").replace(/"/g, '\\"') + '"';
  }

  function fetchCommand() {
    const site = els.fetchSite?.value || "printables";
    const tags = els.fetchTags.value.split(",").map((tag) => tag.trim()).filter(Boolean);
    const licenseGroup = site === "cults3d"
      ? els.fetchLicensesCults
      : site === "sketchfab"
        ? els.fetchLicensesSketchfab
        : els.fetchLicenses;
    const licenses = [...licenseGroup.querySelectorAll("input:checked")].map((box) => box.value);
    const raw = Number(els.fetchLimit.value);
    const limit = Math.max(1, Math.min(FETCH_LIMIT_MAX, Number.isFinite(raw) && raw > 0 ? Math.round(raw) : FETCH_LIMIT_DEFAULT));
    const rawScan = Number(els.fetchScan?.value);
    const scan = Number.isFinite(rawScan) && rawScan > 0 ? Math.min(FETCH_SCAN_MAX, Math.round(rawScan)) : 0;
    const paid = els.fetchPaid?.value || "any";

    if (site === "cults3d") {
      const url = els.fetchUrl.value.trim();
      if (!url) return "";
      const browse = ["browse", quoteArg(url), "--source", "cults3d", "--max", String(limit)];
      if (tags.length) browse.push("--tag", quoteArg(tags.join(",")));
      if (licenses.length) browse.push("--license", quoteArg(licenses.join(",")));
      if (paid !== "any") browse.push("--paid", paid);
      return browse.join(" ");
    }

    const query = els.fetchQuery.value.trim();
    const author = els.fetchAuthor.value.trim();
    if (site === "sketchfab") {
      const parts = ["search", quoteArg(query), "--source", "sketchfab"];
      if (author) parts.push("--author", quoteArg(author));
      if (tags.length) {
        parts.push("--tag", quoteArg(tags.join(",")));
        if (els.fetchTagMode.value === "all") parts.push("--tag-mode", "all");
      }
      if (licenses.length) parts.push("--license", quoteArg(licenses.join(",")));
      if (els.fetchRestricted?.checked) parts.push("--restricted");
      parts.push("--max", String(limit));
      if (scan) parts.push("--scan", String(scan));
      return parts.join(" ");
    }

    const parts = ["search", quoteArg(query)];
    if (els.fetchList.checked) parts.push("--list");
    else if (author) parts.push("--author", quoteArg(author));
    if (tags.length) {
      parts.push("--tag", quoteArg(tags.join(",")));
      if (els.fetchTagMode.value === "all") parts.push("--tag-mode", "all");
    }
    if (licenses.length) parts.push("--license", quoteArg(licenses.join(",")));
    if (paid !== "any") parts.push("--paid", paid);
    parts.push("--max", String(limit));
    if (scan) parts.push("--scan", String(scan));
    return parts.join(" ");
  }

  function closePalette() { els.palette.hidden = true; }

  function renderLog(lines) {
    if (!lines?.length) return;
    els.commandLog.hidden = false;
    els.commandLog.textContent = lines.join("\n");
    els.commandLog.scrollTop = els.commandLog.scrollHeight;
  }

  function addLinks() {
    const text = (els.fetchLink?.value || "").trim();
    if (!text) {
      toast("Paste a model link first", "error");
      return;
    }
    const urls = text.split(/\s+/).filter(Boolean);
    els.fetchLink.value = "";
    runCommand(["catalog", ...urls.map(quoteArg)].join(" "));
  }

  async function runCommand(command) {
    if (!command.trim()) return;
    jobBarDismissed = false;
    els.commandRun.disabled = true;
    els.commandLog.hidden = false;
    els.commandLog.textContent = `$ ${command}\nstarting…`;

    try {
      const response = await fetch("/api/command", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ command }),
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.error || "command rejected");
      pollJob(payload.job.id);
    } catch (error) {
      els.commandRun.disabled = false;
      els.commandLog.textContent = `$ ${command}\nerror: ${error.message}`;
      toast(error.message, "error");
    }
  }

  async function pollJob(id) {
    try {
      const response = await fetch(`/api/job/${id}`);
      const job = await response.json();
      if (!response.ok) throw new Error(job.error || "lost job");
      renderLog(job.log);
      renderJob(job);

      if (job.state === "running") {
        state.polling = setTimeout(() => pollJob(id), 700);
        return;
      }

      els.commandRun.disabled = false;
      if (job.state === "error") {
        toast(job.error || "fetch failed", "error");
        return;
      }

      const result = job.result || {};
      let summary = "done";
      if (result.command === "catalog") {
        const added = result.kept ?? 0;
        const skipped = result.problems?.length || 0;
        summary = `${added} model${added === 1 ? "" : "s"} added${skipped ? `, ${skipped} link(s) skipped` : ""}`;
      } else if (result.command === "search" || result.command === "browse" || result.kept != null) {
        const judged = result.examined != null
          ? `, ${result.examined} newly judged, ${result.reused ?? 0} already judged`
          : "";
        summary = `${result.kept ?? 0} kept${judged}, ${result.thumbnails?.cached ?? 0} thumbnails cached`;
      } else if (result.authors != null) {
        summary = `${result.matched ?? 0} kept from ${result.authors} authors`;
      }
      toast(summary);
      await load();
    } catch (error) {
      els.commandRun.disabled = false;
      toast(error.message, "error");
    }
  }

  let jobHideTimer = null;
  let jobBarDismissed = false;

  function shortCommand(command) {
    const text = String(command || "").replace(/\s+/g, " ").trim();
    return text.length > 46 ? `${text.slice(0, 45)}…` : text;
  }

  function jobSummary(job) {
    if (job.state === "error") return `Failed: ${job.error || "unknown error"}`;
    const result = job.result || {};
    if (result.command === "catalog") return `Done \u00b7 ${result.kept ?? 0} added`;
    if (result.kept != null) {
      const reused = result.reused != null ? ` \u00b7 ${result.reused} already judged` : "";
      return `Done \u00b7 ${result.kept} kept${reused} \u00b7 ${result.thumbnails?.cached ?? 0} thumbnails`;
    }
    if (result.matched != null) {
      return `Done \u00b7 ${result.matched} kept from ${result.authors ?? "?"} authors`;
    }
    return "Done";
  }

  function renderJob(job) {
    if (!job || jobBarDismissed) return;
    const running = job.state === "running";
    els.jobbar.hidden = false;
    els.jobbar.dataset.state = job.state;
    els.jobbarSpinner.hidden = !running;
    els.jobbarTitle.textContent = running ? `Running ${shortCommand(job.command)}` : jobSummary(job);
    els.jobbarTitle.title = job.command || "";
    const lines = (job.log || []).slice(-3);
    els.jobbarLog.textContent = lines.join("\n");
    els.jobbarLog.hidden = lines.length === 0;
    clearTimeout(jobHideTimer);
    if (!running) jobHideTimer = setTimeout(() => { els.jobbar.hidden = true; }, 9000);
  }

  async function resumeJob() {
    try {
      const response = await fetch("/api/job/active", { cache: "no-store" });
      if (!response.ok) return;
      const payload = await response.json();
      const job = payload.job;
      if (!job) return;
      if (job.state === "running") {
        jobBarDismissed = false;
        renderJob(job);
        state.polling = setTimeout(() => pollJob(job.id), 200);
      }
    } catch {
    }
  }

  async function load() {
    try {
      const response = await fetch("/api/library", { cache: "no-store" });
      if (!response.ok) throw new Error(`library request failed (${response.status})`);
      const payload = await response.json();
      state.items = payload.items || [];
      state.meta = payload.meta || null;
      state.byKey = new Map(state.items.map((item) => [keyOf(item), item]));
      state.selected.clear();

      const available = new Set((state.meta?.licenses || []).map((entry) => entry.abbr));
      for (const abbr of [...state.licenses]) {
        if (!available.has(abbr)) state.licenses.delete(abbr);
      }

      renderChips();
      renderSelectAll();
      renderSites();
      apply();
      refreshSources();
      refreshUndo();
      els.empty.hidden = state.items.length > 0;
    } catch (error) {
      els.grid.innerHTML = "";
      els.empty.hidden = false;
      els.empty.querySelector("h2").textContent = "Could not load the library";
      els.empty.querySelector("p").textContent = error.message;
      toast(error.message, "error");
    }
  }

  function showSkeletons(count = 12) {
    els.grid.innerHTML = Array.from({ length: count }, () => '<div class="skeleton-card"></div>').join("");
  }

  let searchTimer = null;
  els.search.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.query = els.search.value;
      if (state.query.trim() && state.sort === "latest-downloaded") {
        state.sort = "relevance";
        els.sort.value = "relevance";
      }
      apply();
    }, 90);
  });

  els.sort.addEventListener("change", () => {
    state.sort = els.sort.value;
    apply();
  });

  els.chips.addEventListener("click", (event) => {
    const chip = event.target.closest(".chip");
    if (!chip) return;
    const abbr = chip.dataset.license;
    if (state.licenses.has(abbr)) state.licenses.delete(abbr);
    else state.licenses.add(abbr);
    chip.setAttribute("aria-pressed", String(state.licenses.has(abbr)));
    apply();
  });

  els.ratedOnly.addEventListener("click", () => {
    state.ratedOnly = !state.ratedOnly;
    els.ratedOnly.setAttribute("aria-pressed", String(state.ratedOnly));
    apply();
  });

  els.grid.addEventListener("click", (event) => {
    const main = event.target.closest(".card__main");
    if (main && event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey) {
      event.preventDefault();
      openInBrowser(state.byKey.get(main.closest(".card")?.dataset.key));
      return;
    }

    const star = event.target.closest(".star");
    if (star) {
      event.preventDefault();
      event.stopPropagation();
      const item = state.byKey.get(star.dataset.key);
      if (!item) return;
      const value = Number(star.dataset.star);
      const current = item.review?.rating || 0;
      setRating(item, value === current ? 0 : value);
      return;
    }
    const note = event.target.closest(".note-btn");
    if (note) {
      event.preventDefault();
      event.stopPropagation();
      openReview(state.byKey.get(note.dataset.key));
      return;
    }
    const del = event.target.closest(".del-btn");
    if (del) {
      event.preventDefault();
      event.stopPropagation();
      deleteModel(state.byKey.get(del.dataset.key));
    }
  });

  els.sentinel && new IntersectionObserver((entries) => {
    if (entries.some((entry) => entry.isIntersecting)) {
      fillViewport();
    }
  }, { rootMargin: "600px" }).observe(els.sentinel);

  els.refresh.addEventListener("click", () => window.location.reload());

  els.runCommand.addEventListener("click", () => openPalette(""));
  els.clearAll.addEventListener("click", deleteAll);
  els.undo.addEventListener("click", undoLast);
  els.emptyRun.addEventListener("click", () => openPalette(""));
  els.emptyAuthors.addEventListener("click", () => openPalette("authors"));

  els.fetchForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const command = fetchCommand();
    if (!command) {
      toast("Paste the listing link first", "error");
      return;
    }
    runCommand(command);
  });

  if (els.fetchSite) {
    els.fetchSite.addEventListener("change", () => {
      syncFetchSite();
      focusFetchField();
    });
  }
  if (els.fetchAuthor) els.fetchAuthor.addEventListener("input", adoptAuthorSite);

  if (els.sites) {
    els.sites.addEventListener("click", (event) => {
      const login = event.target.closest("[data-login]");
      if (login) {
        event.preventDefault();
        openLogin(login.dataset.login);
        return;
      }
      const tab = event.target.closest("[data-site]");
      if (tab) setSite(tab.dataset.site);
    });
  }

  if (els.scope) els.scope.addEventListener("change", () => setSite(els.scope.value));
  if (els.tileSize) {
    els.tileSize.addEventListener("input", () => {
      applyTileScale(Number(els.tileSize.value) / 100);
      saveTileScale();
    });
  }

  els.loginBrowser.addEventListener("click", startBrowserLogin);
  els.loginSave.addEventListener("click", saveCookies);
  els.loginClose.addEventListener("click", closeLogin);
  els.loginPanel.addEventListener("click", (event) => {
    if (event.target === els.loginPanel) closeLogin();
  });

  els.grid.addEventListener("change", (event) => {
    const box = event.target.closest(".pick__box");
    if (!box) return;
    setSelected(box.dataset.key, box.checked);
  });

  els.jobbarClose.addEventListener("click", () => {
    jobBarDismissed = true;
    els.jobbar.hidden = true;
  });

  els.reviewThumbs.addEventListener("click", (event) => {
    const button = event.target.closest(".thumbpick");
    if (!button) return;
    const item = state.byKey.get(state.modalKey);
    if (!item) return;
    chooseThumb(item, button.dataset.url, button);
  });

  els.selbarDelete.addEventListener("click", deleteSelected);
  els.selbarClear.addEventListener("click", clearSelection);

  els.selectAll.addEventListener("change", () => {
    const value = els.selectAll.value;
    els.selectAll.value = "";
    const at = value.indexOf(":");
    if (at < 0) return;
    const kind = value.slice(0, at);
    const raw = value.slice(at + 1);
    if (kind === "author") {
      selectMatching((item) => authorOf(item) === raw, `by ${raw}`);
    } else if (kind === "rating") {
      const rating = Number(raw) || 0;
      selectMatching(
        (item) => (item.review?.rating || 0) === rating,
        rating ? `rated ${rating}\u2605` : "with no rating"
      );
    }
  });

  els.fetchList.addEventListener("change", () => {
    const on = els.fetchList.checked;
    els.fetchAuthor.disabled = on;
    els.fetchAuthor.value = on ? "" : els.fetchAuthor.value;
    els.fetchLimitNote.textContent = on
      ? "models per author (max 500)"
      : "models to fetch (max 500)";
    if (!on) els.fetchAuthor.focus();
  });

  els.editAuthors.addEventListener("click", openAuthors);
  els.authorsSave.addEventListener("click", () => saveAuthors(false));
  els.authorsScan.addEventListener("click", () => saveAuthors(true));
  els.authorsClose.addEventListener("click", closeAuthors);
  els.authorsPanel.addEventListener("click", (event) => {
    if (event.target === els.authorsPanel) closeAuthors();
  });

  els.fetchAny.addEventListener("click", () => {
    els.fetchLicenses.querySelectorAll("input").forEach((box) => { box.checked = false; });
    els.fetchLicensesCults?.querySelectorAll("input").forEach((box) => { box.checked = false; });
  });

  els.fetchAnySketchfab?.addEventListener("click", () => {
    els.fetchLicensesSketchfab.querySelectorAll("input").forEach((box) => { box.checked = false; });
  });

  els.fetchLinkAdd?.addEventListener("click", addLinks);
  els.fetchLink?.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      addLinks();
    }
  });

  els.fetchAdvanced.addEventListener("click", () => {
    if (els.commandPanel.hidden) openAdvanced(els.commandInput.value);
    else els.commandPanel.hidden = true;
  });

  els.fetchQuery.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      els.fetchForm.requestSubmit();
    }
  });

  els.commandForm.addEventListener("submit", (event) => {
    event.preventDefault();
    runCommand(els.commandInput.value);
  });

  els.palette.addEventListener("click", (event) => {
    if (event.target === els.palette) closePalette();
  });

  els.palette.querySelectorAll(".hint").forEach((button) => {
    if (!button.dataset.cmd) return;
    button.addEventListener("click", () => {
      openAdvanced(button.dataset.cmd);
    });
  });

  els.modal.addEventListener("click", (event) => {
    if (event.target === els.modal) closeReview();
  });

  els.reviewStars.addEventListener("click", (event) => {
    const star = event.target.closest(".star");
    if (!star) return;
    const value = Number(star.dataset.star);
    state.modalRating = value === state.modalRating ? 0 : value;
    renderModalStars();
  });

  els.reviewLink.addEventListener("click", (event) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    openInBrowser(state.byKey.get(state.modalKey));
  });

  els.reviewSave.addEventListener("click", saveReview);
  els.reviewCancel.addEventListener("click", closeReview);
  els.reviewClose.addEventListener("click", closeReview);
  els.reviewNotes.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") saveReview();
    if (event.key === "Escape") closeReview();
  });

  document.addEventListener("keydown", (event) => {
    const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName || "");

    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      if (els.palette.hidden) openPalette(""); else closePalette();
      return;
    }
    if (event.key === "Escape") {
      if (!els.loginPanel.hidden) closeLogin();
      else if (!els.modal.hidden) closeReview();
      else if (!els.authorsPanel.hidden) closeAuthors();
      else if (!els.palette.hidden) closePalette();
      return;
    }
    if (event.key === "/" && !typing) {
      event.preventDefault();
      els.search.focus();
    }
  });

  showSkeletons();
  loadTileScale();
  load();
  resumeJob();
})();
