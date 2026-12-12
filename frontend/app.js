/* STATION M — Devis Rapide · Frontend Streaming Controller */

const state = {
  activeTab: "search",
  eventSource: null,
  currentQuery: "",
  currentQueryKey: "",
  currentTiers: [],
  currentPartLabel: "",
  currentDeviceModel: "",
  currentMode: "auto",
  lastTierPrices: {},
  openTierDrawers: new Set(),
  suppliers: [],
  rules: [],
  settings: {},
  modalSupplier: null,
  historyRange: "3M",
  historyMetric: "ttc",
  lastHistoryData: null,
  currentVisual: null,
  pendingUploadSide: "front",
  cart: [],
  cartBundleEnabled: true,
  cartBundleDiscount: 15,
  usbDevices: [],
  usbSelectedKey: null,
  usbDiagnostics: {},
  usbEventSource: null,
  usbAutoSearch: false,
  usbDismissedKeys: new Set(),
  usbLastAutoLaunchedKey: null,
  multiPartSource: null,
  multiPartModel: "",
  multiPartData: {},
  filtersOpen: false,
  sessionsDrawerOpen: false,
  supplierPillsOpen: false,
  cartExpanded: false,
  visualAsideHidden: true,
  techDetailsOpen: false,
  selectedTierKey: null,
  inspectorShowAll: false,
  offerFilterInStock: false,
  offerFilterBrand: "",
  offerSort: "price_asc",
  historyChartOpen: false,
  fromHistoryFallback: false,
  cartManualDiscount: 0,
  cartClientName: "",
  cartClientPhone: "",
  cartNote: "",
  cartForceOpen: false,
  editingTierPriceKey: null,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

const fmtEur = (n) => {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return "—";
  const val = Number(n);
  return Number.isInteger(val)
    ? `${val} €`
    : `${val.toFixed(2).replace(".", ",")} €`;
};

const fmtEurExact = (n) => {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return "—";
  return `${Number(n).toFixed(2).replace(".", ",")} €`;
};

const esc = (str) =>
  String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");

function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $("#toastStack").appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity 0.25s ease";
    setTimeout(() => el.remove(), 260);
  }, 2600);
}

function relativeTimeFr(unixSec) {
  if (!unixSec) return "jamais";
  const diff = Math.max(0, Math.floor(Date.now() / 1000 - unixSec));
  if (diff < 60) return `il y a ${diff} s`;
  if (diff < 3600) return `il y a ${Math.floor(diff / 60)} min`;
  if (diff < 86400) return `il y a ${Math.floor(diff / 3600)} h`;
  return `il y a ${Math.floor(diff / 86400)} j`;
}

function formatDayFr(isoDay, includeYear = true) {
  if (!isoDay) return "—";
  const parts = String(isoDay).split("-");
  if (parts.length !== 3) return isoDay;
  return includeYear ? `${parts[2]}/${parts[1]}/${parts[0]}` : `${parts[2]}/${parts[1]}`;
}

function formatDateFr(unixSec) {
  if (!unixSec) return "date inconnue";
  const d = new Date(Number(unixSec) * 1000);
  return d.toLocaleDateString("fr-FR", { day: "2-digit", month: "2-digit", year: "numeric" });
}

async function api(url, opts = {}) {
  const { timeoutMs = 0, headers, ...fetchOpts } = opts;
  let ctrl = null;
  let timer = null;
  if (timeoutMs > 0 && !fetchOpts.signal && typeof AbortController !== "undefined") {
    ctrl = new AbortController();
    timer = setTimeout(() => ctrl.abort(), timeoutMs);
  }
  let res;
  try {
    res = await fetch(url, {
      cache: fetchOpts.cache || "no-store",
      headers: { "Content-Type": "application/json", ...(headers || {}) },
      ...fetchOpts,
      ...(ctrl ? { signal: ctrl.signal } : {}),
    });
  } catch (err) {
    if (err && err.name === "AbortError") {
      throw new Error("Délai d'attente dépassé — vérifiez que le serveur local STATION M répond.");
    }
    throw err;
  } finally {
    if (timer) clearTimeout(timer);
  }
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    throw new Error((data && data.detail) || `Erreur HTTP ${res.status}`);
  }
  return data;
}

/* ── Navigation & Keyboard Shortcuts ────────────────────────────────────────── */

function setFiltersOpen(open) {
  state.filtersOpen = Boolean(open);
  $("#filtersDrawer")?.classList.toggle("is-open", state.filtersOpen);
  $(".search-hero")?.classList.toggle("filters-open", state.filtersOpen);
  $("#toggleFiltersBtn")?.setAttribute("aria-expanded", String(state.filtersOpen));
}

function setSessionsDrawerOpen(open) {
  state.sessionsDrawerOpen = Boolean(open);
  $("#sessionsStatusBar")?.classList.toggle("is-collapsed", !state.sessionsDrawerOpen);
  const toggleBtn = $("#sessionsToggleBtn");
  if (toggleBtn) {
    toggleBtn.classList.toggle("is-open", state.sessionsDrawerOpen);
    toggleBtn.setAttribute("aria-expanded", String(state.sessionsDrawerOpen));
  }
}

function setSupplierPillsOpen(open) {
  state.supplierPillsOpen = Boolean(open);
  $("#supplierPills")?.classList.toggle("is-collapsed", !state.supplierPillsOpen);
  $("#toggleSupplierPillsBtn")?.setAttribute("aria-expanded", String(state.supplierPillsOpen));
}

function setCartExpanded(open) {
  state.cartExpanded = Boolean(open);
  const panel = $("#repairCartPanel");
  if (panel) panel.classList.toggle("is-expanded", state.cartExpanded);
  const btn = $("#toggleCartDrawerBtn");
  if (btn) btn.setAttribute("aria-expanded", String(state.cartExpanded));
  const chev = $("#cartDockChevron");
  if (chev) chev.textContent = state.cartExpanded ? "Réduire ▼" : "Modifier ▲";
}

function setHasSearchResults(active) {
  $("#view-search")?.classList.toggle("has-results", Boolean(active));
}

function updateActiveBrandBadge() {
  const chip = $("#activeBrandChip");
  if (!chip) return;
  if (segState.brand) {
    chip.textContent = segState.brand;
    chip.style.display = "inline-flex";
  } else {
    chip.textContent = "";
    chip.style.display = "none";
  }
}

function updateSupplierPillsToggleLabel(completed, total, isDone = false) {
  const btn = $("#toggleSupplierPillsBtn");
  if (!btn) return;
  const pills = $$("#supplierPills .sup-pill");
  const warnCount = pills.filter((el) =>
    ["auth_required", "blocked", "timeout", "error"].includes(el.dataset.status)
  ).length;
  const t = Math.max(total || pills.length || 0, 0);
  const c = Math.min(completed || 0, t);
  if (!t) {
    btn.innerHTML = `Sources <span class="pill-caret" aria-hidden="true">▾</span>`;
    return;
  }
  const text = !isDone
    ? `Sources ${c}/${t}…`
    : warnCount > 0
    ? `Sources (${t}/${t} · ⚠ ${warnCount})`
    : `Sources (${t}/${t})`;
  btn.innerHTML = `${esc(text)} <span class="pill-caret" aria-hidden="true">▾</span>`;
}

function switchTab(tab) {
  state.activeTab = tab;
  $$(".nav-tab").forEach((btn) =>
    btn.classList.toggle("active", btn.dataset.tab === tab)
  );
  $$(".view-panel").forEach((p) =>
    p.classList.toggle("active", p.id === `view-${tab}`)
  );

  document.body.classList.toggle(
    "has-cart-dock",
    tab === "search" && (state.cart.length > 0 || state.cartForceOpen)
  );
  if (tab !== "search") setSessionsDrawerOpen(false);

  if (tab === "suppliers") loadSuppliers();
  if (tab === "pricing") {
    loadPricingRules();
    loadSettings();
  }
  if (tab === "history") loadHistoryAndCache();
}

function toggleClientMode(force) {
  const next =
    typeof force === "boolean"
      ? force
      : !document.body.classList.contains("client-mode");
  document.body.classList.toggle("client-mode", next);
  if (next && state.activeTab !== "search") {
    switchTab("search");
  }
  if (next) {
    setFiltersOpen(false);
    setSessionsDrawerOpen(false);
    setSupplierPillsOpen(false);
  }
  $("#clientModeBtn").classList.toggle("btn-dark", next);
}

/* ── Live SSE Search Engine ─────────────────────────────────────────────────── */

const refreshControl = { manual: false, until: 0, timer: null };

function refreshLocked() {
  return Boolean(state.eventSource || state.multiPartSource || performance.now() < refreshControl.until);
}

function updateRefreshButtons() {
  clearTimeout(refreshControl.timer);
  const busy = Boolean(state.eventSource || state.multiPartSource);
  const seconds = Math.max(0, Math.ceil((refreshControl.until - performance.now()) / 1000));
  for (const btn of $$("#forceRefreshBtn, #refreshMultiPartBtn, #inspectorRefreshLiveBtn")) {
    btn.disabled = busy || seconds > 0;
    btn.textContent = busy ? "Recherche…" : seconds ? `↻ Actualiser (${seconds} s)` : "↻ Actualiser";
    btn.title = busy ? "Recherche en cours" : seconds ? `Nouvelle recherche possible dans ${seconds} s`
      : "Relancer la recherche auprès des fournisseurs sans utiliser le cache";
  }
  if (seconds) refreshControl.timer = setTimeout(updateRefreshButtons, 100);
}

function finishRefresh() {
  if (refreshControl.manual) refreshControl.until = performance.now() + 5000;
  refreshControl.manual = false;
  updateRefreshButtons();
}

function searchOrigin(data) {
  if (data.fallback_history || data.fallback_from_history) return "Historique local";
  if (data.from_cache) return data.mode === "demo" ? "Cache démo" : "Cache";
  const fresh = data.mode === "demo" ? "Démo" : "Recherche en direct";
  return data.cached_at ? `Cache + ${fresh.toLowerCase()}` : fresh;
}

function showSearchOrigin(data) {
  const pill = $("#streamCachePill");
  const time = data.cached_at && !data.fallback_history
    ? new Date(data.cached_at * 1000).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" })
    : "";
  pill.style.display = "inline-flex";
  pill.className = `pill tech-only ${data.cached_at || data.fallback_history ? "pill-amber" : "pill-accent"}`;
  pill.textContent = searchOrigin(data) + (time ? ` · ${time}` : "");
  pill.title = time ? `Plus ancien résultat en cache du ${formatDateFr(data.cached_at)}` : "";
}

function closeActiveStream() {
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
    finishRefresh();
  }
}

function closeMultiPartStream() {
  if (state.multiPartSource) {
    state.multiPartSource.close();
    state.multiPartSource = null;
    finishRefresh();
  }
}

const IPAD_DISPLAY_PARTS = {
  vitre_tactile: "Vitre tactile",
  dalle_ipad: "Dalle LCD",
  bloc_ipad: "Bloc écran complet",
};

function renderIpadDisplayOptions(data) {
  const panel = $("#ipadDisplayOptions");
  panel.hidden = !data?.ipad_screen;
  if (panel.hidden) return;

  const separate = data.ipad_screen.separate;
  const choices = separate ? ["vitre_tactile", "dalle_ipad"] : ["bloc_ipad"];
  const guidance = separate
    ? "Image intacte et vitre fissurée ou tactile défaillant : vitre tactile. Image dégradée : vérifier la dalle LCD."
    : "Écran laminé : la dalle et le tactile se remplacent ensemble en intervention standard.";
  panel.innerHTML = choices.map((part) => `
    <button type="button" class="btn btn-sm ${data.part_category === part ? "btn-primary" : ""}"
      aria-pressed="${data.part_category === part}" data-ipad-part="${part}">${IPAD_DISPLAY_PARTS[part]}</button>
  `).join("") + `<p>${esc(guidance)}${/\bA\d{4}\b/i.test(data.device_model) ? "" : " Précisez le numéro Axxxx pour les variantes Wi-Fi et Cellular."}</p>`;
  panel.querySelectorAll("[data-ipad-part]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (btn.dataset.ipadPart !== data.part_category || data.query_issue) {
        startSearch(`${IPAD_DISPLAY_PARTS[btn.dataset.ipadPart]} ${data.device_model}`);
      }
    });
  });
}

function startSearch(query, { forceRefresh = false } = {}) {
  if (forceRefresh && refreshLocked()) return;
  const trimmed = (query || "").trim();
  const mode = $("#modeSelect").value || "auto";
  if (state.eventSource && state.currentQuery === trimmed && state.requestMode === mode) return;
  if (trimmed.length < 2) {
    toast("Saisissez au moins un modèle et une pièce (ex. écran iphone 14 plus)", "err");
    return;
  }

  closeActiveStream();
  closeMultiPartStream();
  renderIpadDisplayOptions(null);
  const mpSec = $("#multiPartSection");
  if (mpSec) mpSec.style.display = "none";
  state.currentQuery = trimmed;
  state.currentQueryKey = "";
  state.currentTiers = [];
  state.lastTierPrices = {};
  state.openTierDrawers.clear();
  state.selectedTierKey = null;
  state.inspectorShowAll = false;
  state.offerFilterInStock = false;
  state.offerFilterBrand = "";
  state.historyChartOpen = false;
  state.fromHistoryFallback = false;
  state.lastHistoryData = null;

  const histPanel = $("#priceHistoryPanel");
  if (histPanel) {
    histPanel.classList.add("is-collapsed");
    histPanel.style.display = "none";
  }
  const histBtn = $("#toggleHistoryChartBtn");
  if (histBtn) {
    histBtn.style.display = "none";
    histBtn.setAttribute("aria-expanded", "false");
  }

  updateClearButton();
  switchTab("search");
  setHasSearchResults(true);
  setFiltersOpen(false);
  setSessionsDrawerOpen(false);
  setSupplierPillsOpen(false);

  state.requestMode = mode;
  const url = `/api/search/stream?q=${encodeURIComponent(trimmed)}&refresh=${forceRefresh ? "1" : "0"}&mode=${encodeURIComponent(mode)}`;

  $("#streamBar").style.display = "block";
  $("#streamProgressFill").style.width = "8%";
  $("#streamQueryTitle").textContent = trimmed;
  $("#streamStatusPill").className = "pill pill-accent";
  $("#streamStatusPill").innerHTML = `<span class="spinner"></span>Recherche en cours…`;
  $("#streamCachePill").style.display = "none";
  $("#copyQuoteBtn").disabled = true;
  updateSupplierPillsToggleLabel(0, 0, false);

  const fbBanner = $("#fallbackHistoryBanner");
  if (fbBanner) {
    fbBanner.style.display = "none";
    fbBanner.innerHTML = "";
  }

  $("#resultsContainer").innerHTML = `
    <div class="empty-state compact-empty">
      <h2>Recherche des tarifs…</h2>
      <p>Les premiers prix s'affichent dès qu’un fournisseur répond.</p>
    </div>
  `;

  const es = new EventSource(url);
  state.eventSource = es;
  refreshControl.manual = forceRefresh;
  updateRefreshButtons();

  es.addEventListener("init", (ev) => {
    const data = JSON.parse(ev.data);
    state.currentPartLabel = data.part_label;
    state.currentDeviceModel = data.device_model;
    state.currentQueryKey = data.query_key || "";
    state.currentMode = data.mode;
    state.qualityOptions = data.quality_options || {};
    renderIpadDisplayOptions(data);

    $("#streamQueryTitle").textContent = `${data.part_label} — ${data.device_model.toUpperCase()}`;
    $("#demoNoticeBanner").style.display = data.mode === "demo" ? "flex" : "none";

    // Lancer en parallèle (non bloquant) la photo HD Face Avant/Arrière et l'historique indexé
    if (data.device_model && !data.query_issue) {
      loadDeviceVisual(data.device_model, false);
    }
    if (data.query_key && !data.query_issue) {
      loadPriceHistory(data.query_key);
    }

    const pillsHtml = data.suppliers
      .map(
        (s) => `
        <div class="sup-pill" id="sup-pill-${esc(s.id)}" data-status="loading">
          <span class="sup-pill-name">${esc(s.name)}</span>
          <span class="sup-pill-state mono"><span class="spinner"></span>En cours…</span>
        </div>
      `
      )
      .join("");
    $("#supplierPills").innerHTML = pillsHtml;
    updateSupplierPillsToggleLabel(0, data.suppliers.length, false);
  });

  es.addEventListener("cache_hit", (ev) => {
    const data = JSON.parse(ev.data);
    showSearchOrigin(data);
    if (data.tiers && data.tiers.length > 0) {
      renderTiers(data.tiers, { fromCache: true });
    }
  });

  es.addEventListener("supplier_update", (ev) => {
    const data = JSON.parse(ev.data);
    if ($("#streamCachePill").style.display === "none") showSearchOrigin({ mode: state.currentMode });
    const pct = Math.round((data.completed_suppliers / Math.max(1, data.total_suppliers)) * 100);
    $("#streamProgressFill").style.width = `${pct}%`;

    const pill = document.getElementById(`sup-pill-${data.supplier_id}`);
    if (pill) {
      pill.dataset.status = data.status;
      const stateEl = pill.querySelector(".sup-pill-state");
      if (data.status === "ok") {
        stateEl.textContent = `${data.offers_added} offre${data.offers_added > 1 ? "s" : ""}`;
      } else if (data.status === "blocked") {
        stateEl.textContent = "En pause";
      } else if (data.status === "auth_required") {
        stateEl.textContent = "Se connecter →";
        pill.style.cursor = "pointer";
        pill.onclick = () => {
          const sup = state.suppliers.find((s) => s.id === data.supplier_id);
          if (sup) openSessionModal(sup);
        };
      } else if (data.status === "timeout") {
        stateEl.textContent = "Timeout";
      } else if (data.status === "empty") {
        stateEl.textContent = "0 offre";
      } else {
        stateEl.textContent = "Erreur";
      }
      stateEl.textContent += data.from_cache ? " · cache" : data.source === "catalog" ? " · CSV" : ` · ${data.latency_ms} ms`;
      pill.title = data.message || "";
    }

    $("#streamStatusPill").className = "pill pill-accent";
    $("#streamStatusPill").innerHTML = `<span class="spinner"></span>${data.completed_suppliers}/${data.total_suppliers} fournisseurs · ${data.elapsed_ms} ms`;
    updateSupplierPillsToggleLabel(
      data.completed_suppliers,
      data.total_suppliers,
      data.completed_suppliers >= data.total_suppliers
    );

    if (data.tiers && data.tiers.length > 0) {
      renderTiers(data.tiers, { fromCache: false });
    }
  });

  es.addEventListener("done", (ev) => {
    const data = JSON.parse(ev.data);
    closeActiveStream();
    $("#streamProgressFill").style.width = "100%";
    if (data.query_issue) {
      $("#streamStatusPill").className = "pill pill-amber";
      $("#streamStatusPill").textContent = "Recherche à préciser";
      $("#resultsContainer").innerHTML = `<div class="empty-state"><h2>${esc(data.query_issue)}</h2></div>`;
      return;
    }
    loadSuppliers();
    loadQuickAccess();
    if (state.activeTab === "history") loadHistoryAndCache();

    const totalPills = $$("#supplierPills .sup-pill").length;
    updateSupplierPillsToggleLabel(totalPills, totalPills, true);

    const qKey = data.query_key || state.currentQueryKey;
    if (qKey) {
      state.currentQueryKey = qKey;
      loadPriceHistory(qKey);
    }

    const isFallback = Boolean(data.fallback_history && data.tiers && data.tiers.length > 0);
    const firstTxt = data.first_result_ms ? `1er prix en ${data.first_result_ms} ms · ` : "";
    $("#streamStatusPill").className = data.total_offers > 0 ? "pill pill-green" : "pill pill-amber";
    if (data.total_offers > 0) {
      $("#streamStatusPill").textContent = `Terminé · ${firstTxt}${data.total_offers} offres (${data.elapsed_ms} ms)`;
    } else if (isFallback) {
      $("#streamStatusPill").textContent = `0 offre live · Derniers prix connus (${formatDateFr(data.fallback_recorded_at)})`;
    } else {
      $("#streamStatusPill").textContent = `Terminé · Aucune offre tarifée (${data.elapsed_ms} ms)`;
    }

    showSearchOrigin(data);

    if (isFallback) {
      const fb = $("#fallbackHistoryBanner");
      if (fb) {
        fb.style.display = "flex";
        fb.innerHTML = `
          <div>
            <strong>Aucune offre fournisseur disponible en direct</strong> — affichage du <strong>dernier prix médian enregistré</strong> dans votre base locale (relevé du <strong>${esc(formatDateFr(data.fallback_recorded_at))}</strong>), recalculé avec vos règles de marge actuelles.
          </div>
          <span class="pill pill-amber">Base historique</span>
        `;
      }
      renderTiers(data.tiers, { fromCache: false, fromHistoryFallback: true });
    } else if (!data.tiers || data.tiers.length === 0) {
      $("#resultsContainer").innerHTML = `
        <div class="empty-state">
          <h2>Aucun tarif trouvé pour « ${esc(trimmed)} »</h2>
          <p>
            Vérifiez l'orthographe du modèle ou connectez vos comptes fournisseurs B2B dans l'onglet
            <strong>Fournisseurs</strong> (ou passez en <strong>Mode Démo</strong> pour tester l'interface).
          </p>
        </div>
      `;
    }
  });

  es.onerror = () => {
    closeActiveStream();
    $("#streamStatusPill").className = "pill pill-red";
    $("#streamStatusPill").textContent = "Connexion interrompue";
  };
}

function getOfferUrl(offer) {
  const supObj = state.suppliers.find((s) => s.id === offer.supplier_id);
  const fallbackSearch = supObj
    ? supObj.search_url.replace("{query}", encodeURIComponent(state.currentQuery || offer.product_title))
    : "";
  return offer.product_url || fallbackSearch || "#";
}

function selectInspectorTier(tierKey, { showAll = false } = {}) {
  state.inspectorShowAll = Boolean(showAll);
  if (!showAll && tierKey) {
    state.selectedTierKey = tierKey;
  }
  state.offerFilterBrand = "";

  $$("#resultsContainer .tier-card").forEach((card) => {
    const active = !state.inspectorShowAll && card.dataset.selectTier === state.selectedTierKey;
    card.classList.toggle("is-selected", active);
    const btn = card.querySelector(".tier-inspect-label");
    if (btn) btn.textContent = active ? "Affiché ✓" : "Voir offres →";
  });

  renderTierInspector(state.currentTiers, { fromHistoryFallback: state.fromHistoryFallback });
}

function showQualityDetails(offer) {
  const info = offer.quality_info;
  const dialog = $("#qualityDialog");
  const options = { ...state.qualityOptions };
  if (info.unspecified_panel) options.premier_prix = "Compatible premier prix";
  const query = state.currentQuery;
  const labels = {
    reference: "Référence fabricant", quality: "Qualité", condition: "État",
    supplier_ref: "Référence fournisseur", type: "Type de pièce", origin: "Origine",
    technology: "Technologie", frame: "Châssis", badge: "Badge fournisseur",
  };
  const canEdit = offer.raw_source !== "demo" && state.currentMode === "live";
  const facts = Object.entries(info.facts).map(([field, value]) =>
    `<dt>${esc(labels[field] || field)}</dt><dd>${esc(value)}</dd>`).join("");
  dialog.innerHTML = `
    <header>
      <h2 id="qualityHeading">Pourquoi ce classement ?</h2>
      <button type="button" class="btn btn-sm" data-close>Fermer</button>
    </header>
    <p class="quality-product"><strong>${esc(offer.supplier_name)}</strong> · ${esc(offer.product_title)}</p>
    <section>
      <strong>${esc(offer._tierLabel || offer.quality_label)}</strong>
      <span class="pill ${info.manual ? "pill-green" : canQuote(offer) ? "pill-accent" : "pill-amber"}">
        ${info.manual ? "Validé en atelier" : "Confiance " + esc(info.confidence.toLowerCase())}
      </span>
      <dl>
        <dt>Source</dt><dd>${esc(info.source)}</dd>
        ${info.manual ? `<dt>Classement automatique</dt><dd>${esc(options[info.automatic])}</dd>` : ""}
        ${facts}
        ${info.checked_at ? `<dt>Fiche consultée</dt><dd>${esc(formatDateFr(info.checked_at))}</dd>` : ""}
      </dl>
      <p>${esc(info.reason)}</p>
    </section>
    ${canEdit ? `<form>
      <label for="validatedTier">Qualité vérifiée par le technicien</label>
      <select class="input" id="validatedTier">
        ${Object.entries(options).map(([key, label]) => `<option value="${esc(key)}"
          ${offer.quality_tier === key ? "selected" : ""}>${esc(label)}</option>`).join("")}
      </select>
      <p>Cette décision reste valable jusqu’à la détection d’une modification de la fiche. Les devis déjà au panier restent inchangés.</p>
      <div role="alert"></div>
      <footer>
        ${info.manual ? '<button type="submit" class="btn btn-sm" data-reset>Revenir au classement automatique</button>' : ""}
        <button type="submit" class="btn btn-primary">Valider la qualité</button>
      </footer>
    </form>` : ""}`;
  dialog.querySelector("[data-close]").onclick = () => dialog.close();
  dialog.querySelector("form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const tier = event.submitter?.hasAttribute("data-reset") ? "" : $("#validatedTier").value;
    const buttons = form.querySelectorAll("button");
    buttons.forEach(btn => btn.disabled = true);
    try {
      if (state.eventSource || state.multiPartSource || state.currentQuery !== query) {
        throw new Error("Attendez la fin de la recherche pour valider cette offre.");
      }
      const data = await api("/api/offers/quality", {
        method: "POST",
        body: JSON.stringify({ query, supplier_id: offer.supplier_id, product_id: info.product_id,
                               version: info.version, tier }),
      });
      if (state.currentQuery !== query || state.eventSource || dialog.querySelector("form") !== form) return;
      dialog.close();
      state.selectedTierKey = tier || info.automatic;
      state.inspectorShowAll = false;
      state.offerFilterBrand = "";
      renderTiers(data.tiers, { fromCache: true });
      showSearchOrigin(data);
      $("#streamStatusPill").textContent = `Recalcul local · ${data.total_offers} offres`;
      toast(tier ? "Qualité validée" : "Classement automatique rétabli", "ok");
    } catch (error) {
      form.querySelector("[role=alert]").textContent = error.message;
    } finally {
      buttons.forEach(btn => btn.disabled = false);
    }
  });
  dialog.showModal();
}

function renderTierInspector(tiers, { fromHistoryFallback = false } = {}) {
  const mount = $("#tierInspector");
  if (!mount) return;
  if (!Array.isArray(tiers) || tiers.length === 0) {
    mount.innerHTML = "";
    mount.style.display = "none";
    return;
  }
  mount.style.display = "flex";

  if (!state.inspectorShowAll) {
    const valid = tiers.some((t) => t.quality_tier === state.selectedTierKey);
    if (!valid) state.selectedTierKey = tiers[0].quality_tier;
  }

  const activeTier = state.inspectorShowAll
    ? null
    : tiers.find((t) => t.quality_tier === state.selectedTierKey) || tiers[0];

  const totalOffersAll = tiers.reduce((acc, t) => acc + Number(t.offer_count || (t.offers || []).length || 0), 0);

  const tabsHtml = [
    ...tiers.map((t, idx) => {
      const active = !state.inspectorShowAll && t.quality_tier === activeTier?.quality_tier;
      const count = Number(t.offer_count || (t.offers || []).length || 0);
      return `
        <button type="button" class="inspector-tab ${active ? "active" : ""}" data-inspector-tier="${esc(t.quality_tier)}">
          <span class="kbd-num">${idx + 1}</span>
          <span>${esc(t.short_label || t.label)}</span>
          <span class="inspector-tab-count mono">${count}</span>
        </button>
      `;
    }),
    tiers.length > 1
      ? `<button type="button" class="inspector-tab ${state.inspectorShowAll ? "active" : ""}" data-inspector-all="1">
          <span>Toutes les offres</span>
          <span class="inspector-tab-count mono">${totalOffersAll}</span>
        </button>`
      : "",
  ].join("");

  let rawOffers = [];
  if (state.inspectorShowAll) {
    tiers.forEach((t) => {
      (t.offers || []).forEach((o) => {
        rawOffers.push({
          ...o,
          _tierLabel: t.short_label || t.label,
          _tierMedianTtc: Number(t.median_supplier_ttc || 0),
        });
      });
    });
  } else if (activeTier) {
    rawOffers = (activeTier.offers || []).map((o) => ({
      ...o,
      _tierLabel: activeTier.short_label || activeTier.label,
      _tierMedianTtc: Number(activeTier.median_supplier_ttc || 0),
    }));
  }

  // Brand chips computed from current tier(s) offers
  const brandCounts = new Map();
  let unknownBrandCount = 0;
  for (const o of rawOffers) {
    if (o.part_brand_known && o.part_brand) {
      brandCounts.set(o.part_brand, (brandCounts.get(o.part_brand) || 0) + 1);
    } else {
      unknownBrandCount += 1;
    }
  }
  const brandEntries = Array.from(brandCounts.entries()).sort((a, b) => b[1] - a[1]);
  const brandChipsHtml =
    rawOffers.length > 0 && (brandEntries.length > 0 || unknownBrandCount > 0)
      ? `<div class="inspector-brand-chips">
          <button type="button" class="brand-filter-chip ${!state.offerFilterBrand ? "active" : ""}" data-offer-brand="">Toutes marques</button>
          ${brandEntries
            .map(
              ([bName, cnt]) =>
                `<button type="button" class="brand-filter-chip ${state.offerFilterBrand === bName ? "active" : ""}" data-offer-brand="${esc(bName)}">${esc(bName)} ×${cnt}</button>`
            )
            .join("")}
          ${
            unknownBrandCount > 0
              ? `<button type="button" class="brand-filter-chip unknown ${state.offerFilterBrand === "__unknown__" ? "active" : ""}" data-offer-brand="__unknown__">⚠ Non précisée ×${unknownBrandCount}</button>`
              : ""
          }
        </div>`
      : "";

  // KPI strip for selected tier (or summary across all tiers)
  let metricsHtml = "";
  if (activeTier?.unavailable) {
    metricsHtml = '<span class="pill pill-amber">Gamme en rupture · hors devis</span>';
  } else if (activeTier?.quality_tier === "a_verifier") {
    metricsHtml = '<span class="pill pill-amber">Qualité non confirmée · hors devis</span>';
  } else if (activeTier) {
    const rangeTxt =
      activeTier.min_supplier_ttc === activeTier.max_supplier_ttc
        ? fmtEurExact(activeTier.min_supplier_ttc)
        : `${fmtEurExact(activeTier.min_supplier_ttc)}–${fmtEurExact(activeTier.max_supplier_ttc)}`;
    const netMargin =
      activeTier.net_margin_ttc !== undefined
        ? Number(activeTier.net_margin_ttc)
        : Number(activeTier.margin_ttc || 0);
    const netPct = Number(activeTier.net_margin_pct || 0);
    const netCls = netMargin < 0 ? "neg-margin" : netMargin < 15 ? "low-margin" : "";
    const shipTtc = Number(activeTier.shipping_ttc || 0);
    const savEur = Number(activeTier.warranty_reserve_eur || 0);
    const savPct = Number(activeTier.warranty_reserve_pct || 0);

    metricsHtml = `
      <div class="inspector-kpis">
        <span class="ikpi"><span class="ikpi-k">Médian TTC</span><span class="ikpi-v mono">${fmtEurExact(activeTier.median_supplier_ttc)}</span></span>
        <span class="ikpi"><span class="ikpi-k">Plage TTC</span><span class="ikpi-v mono">${rangeTxt}</span></span>
        ${activeTier.in_stock_supplier_count ? `<span class="ikpi">En stock chez ${activeTier.in_stock_supplier_count} fourn.</span>` : ""}
        <span class="ikpi"><span class="ikpi-k">Marge brute</span><span class="ikpi-v mono">+${fmtEurExact(activeTier.margin_ttc)}</span></span>
        <span class="ikpi"><span class="ikpi-k">Port / SAV</span><span class="ikpi-v mono">−${fmtEurExact(shipTtc)} / −${fmtEurExact(savEur)} (${savPct}%)</span></span>
        <span class="ikpi net ${netCls}" title="Marge nette réelle après port TTC et provision casse/SAV">
          <span class="ikpi-k">Marge nette</span>
          <span class="ikpi-v mono">${netMargin >= 0 ? "+" : ""}${fmtEurExact(netMargin)} (${netPct.toFixed(0)} %)</span>
        </span>
      </div>
    `;
  } else {
    metricsHtml = `
      <div class="inspector-kpis">
        <span class="ikpi"><span class="ikpi-k">Vue globale</span><span class="ikpi-v">${tiers.length} gammes · ${rawOffers.length} offres fournisseurs</span></span>
      </div>
    `;
  }

  // Apply stock & brand filters
  let filtered = rawOffers.filter((o) => {
    if (state.offerFilterInStock && !o.in_stock) return false;
    if (state.offerFilterBrand === "__unknown__" && o.part_brand_known) return false;
    if (state.offerFilterBrand && state.offerFilterBrand !== "__unknown__" && o.part_brand !== state.offerFilterBrand) {
      return false;
    }
    return true;
  });

  // Sort offers
  filtered.sort((a, b) => {
    if (state.offerSort === "stock_first") {
      if (Boolean(a.in_stock) !== Boolean(b.in_stock)) return a.in_stock ? -1 : 1;
      return Number(a.price_ttc || 0) - Number(b.price_ttc || 0);
    }
    if (state.offerSort === "supplier") {
      const cmp = String(a.supplier_name || "").localeCompare(String(b.supplier_name || ""), "fr");
      return cmp !== 0 ? cmp : Number(a.price_ttc || 0) - Number(b.price_ttc || 0);
    }
    return Number(a.price_ttc || 0) - Number(b.price_ttc || 0);
  });

  // Lowest in-stock price for "Meilleur prix" highlight
  const verifiedOffers = rawOffers.filter(canQuote);
  const inStockPrices = verifiedOffers.filter((o) => o.in_stock).map((o) => Number(o.price_ttc || Infinity));
  const bestInStockTtc = Math.min(...inStockPrices);

  const isFallbackTier = Boolean(fromHistoryFallback || (activeTier && activeTier.is_history_fallback));

  let bodyHtml = "";
  if (isFallbackTier && rawOffers.length === 0 && activeTier) {
    bodyHtml = `
      <div class="inspector-history-box">
        <div>
          <strong>Tarif issu de l'historique local (${esc(formatDayFr(activeTier.recorded_day))})</strong> — aucune offre fournisseur en direct n'est disponible pour cette gamme.
          Médian enregistré : <strong class="mono">${fmtEurExact(activeTier.median_supplier_ttc)} TTC</strong> (${activeTier.supplier_count} fourn.).
        </div>
        <button type="button" class="btn btn-sm btn-primary" id="inspectorRefreshLiveBtn">↻ Relancer en direct</button>
      </div>
    `;
  } else if (filtered.length === 0) {
    bodyHtml = `
      <div class="inspector-empty">
        Aucune offre ne correspond aux filtres actifs (${state.offerFilterInStock ? "En stock uniquement" : ""}${state.offerFilterBrand ? ` · ${state.offerFilterBrand === "__unknown__" ? "Non précisée" : esc(state.offerFilterBrand)}` : ""}).
        <button type="button" class="btn btn-sm" id="resetOfferFiltersBtn" style="margin-left:8px;">Réinitialiser les filtres</button>
      </div>
    `;
  } else {
    const rowsHtml = filtered
      .map((o, index) => {
        const href = getOfferUrl(o);
        const priceTtc = Number(o.price_ttc || 0);
        const isBest = canQuote(o) && Math.abs(priceTtc - bestInStockTtc) < 0.005 && o.in_stock;
        const medianTtc = canQuote(o) ? Number(o._tierMedianTtc || 0) : 0;
        const deltaTtc = medianTtc > 0 ? priceTtc - medianTtc : 0;
        let deltaHtml = "";
        if (medianTtc > 0) {
          if (deltaTtc <= -0.05) {
            deltaHtml = `<span class="delta-median cheaper">${fmtEurExact(deltaTtc)} vs méd.</span>`;
          } else if (deltaTtc >= 0.05) {
            deltaHtml = `<span class="delta-median pricier">+${fmtEurExact(deltaTtc)} vs méd.</span>`;
          } else {
            deltaHtml = `<span class="delta-median same">= médian</span>`;
          }
        }

        const brandName = o.part_brand || "Non précisée";
        const brandBadge = o.part_brand_known
          ? `<span class="offer-brand-badge known">${esc(brandName)}</span>`
          : `<span class="offer-brand-badge unknown" title="Marque non précisée dans l'annonce">⚠ ${esc(brandName)}</span>`;
        const specsBadge = o.part_specs
          ? `<span class="offer-spec-badge">${esc(o.part_specs)}</span>`
          : "";
        const refBadge = o.part_ref
          ? `<span class="offer-ref-badge mono">Réf. ${esc(o.part_ref)}</span>`
          : "";
        const tierTag = state.inspectorShowAll
          ? `<span class="offer-tier-tag">${esc(o._tierLabel)}</span>`
          : "";

        return `
          <tr class="${isBest ? "is-best" : ""} ${o.in_stock ? "" : "is-out"}" data-offer-href="${esc(href)}" tabindex="0" title="Cliquer pour ouvrir la fiche fournisseur">
            <td class="col-sup">
              <div class="sup-cell">
                <span class="sup-name-line">
                  <span class="stock-dot ${o.in_stock ? "in" : "out"}"></span>
                  <span>${esc(o.supplier_name)}</span>
                  ${o.from_cache ? '<span class="pill pill-amber">Cache</span>' : ""}
                </span>
                <span class="stock-pill ${o.in_stock ? "in" : "out"}">${o.in_stock ? "En stock" : "Rupture"}</span>
              </div>
            </td>
            <td class="col-brand">
              <div class="brand-cell">
                ${brandBadge}
                ${specsBadge}
                ${refBadge}
              </div>
            </td>
            <td class="col-title">
              <div class="title-cell">
                ${tierTag}
                <span class="offer-title-lg">${esc(o.product_title)}</span>
                ${o.matched_ref ? `<span class="pill pill-neutral">Trouvé par référence ${esc(o.matched_ref)}</span>` : ""}
                ${o.quality_info ? `<button type="button" class="quality-link" data-quality-index="${index}">
                  ${o.quality_info.manual ? "Validé en atelier" : esc(o.quality_info.source)} · Pourquoi ce classement ?
                </button>` : ""}
              </div>
            </td>
            <td class="col-price">
              <div class="price-cell-wrap">
                <span class="price-ht-lg mono">${fmtEurExact(priceTtc)} TTC</span>
                <span class="price-sub-badges">
                  ${isBest ? `<span class="best-price-pill">Meilleur prix</span>` : ""}
                  ${deltaHtml}
                </span>
              </div>
            </td>
            <td class="col-action">
              <a class="offer-open-btn" href="${esc(href)}" target="_blank" rel="noopener noreferrer">Ouvrir ↗</a>
            </td>
          </tr>
        `;
      })
      .join("");

    bodyHtml = `
      <div class="inspector-table-wrap">
        <table class="offers-table">
          <thead>
            <tr>
              <th>Fournisseur</th>
              <th>Marque &amp; Specs</th>
              <th>Désignation produit</th>
              <th class="col-price">Prix achat TTC</th>
              <th class="col-action">Lien</th>
            </tr>
          </thead>
          <tbody>
            ${rowsHtml}
          </tbody>
        </table>
      </div>
    `;
  }

  mount.innerHTML = `
    <div class="inspector-head">
      <div class="inspector-tier-tabs" role="tablist" aria-label="Gammes de qualité">
        ${tabsHtml}
      </div>
      <div class="inspector-controls">
        <button type="button" class="inspector-stock-btn ${state.offerFilterInStock ? "active" : ""}" id="toggleInStockFilterBtn" aria-pressed="${state.offerFilterInStock}">
          ${state.offerFilterInStock ? "✓ En stock uniquement" : "En stock uniquement"}
        </button>
        <select id="offerSortSelect" class="mode-select" style="min-height:30px; padding:4px 26px 4px 10px; font-size:12px;" aria-label="Trier les offres">
          <option value="price_asc" ${state.offerSort === "price_asc" ? "selected" : ""}>Prix TTC ↑</option>
          <option value="stock_first" ${state.offerSort === "stock_first" ? "selected" : ""}>En stock d'abord</option>
          <option value="supplier" ${state.offerSort === "supplier" ? "selected" : ""}>Fournisseur A–Z</option>
        </select>
      </div>
    </div>
    <div class="inspector-metrics-bar">
      ${metricsHtml}
      ${brandChipsHtml}
    </div>
    ${bodyHtml}
  `;

  mount.querySelectorAll("[data-inspector-tier]").forEach((btn) => {
    btn.addEventListener("click", () => selectInspectorTier(btn.dataset.inspectorTier, { showAll: false }));
  });
  mount.querySelector("[data-inspector-all]")?.addEventListener("click", () => {
    selectInspectorTier(null, { showAll: true });
  });
  mount.querySelector("#toggleInStockFilterBtn")?.addEventListener("click", () => {
    state.offerFilterInStock = !state.offerFilterInStock;
    renderTierInspector(state.currentTiers, { fromHistoryFallback: state.fromHistoryFallback });
  });
  mount.querySelector("#offerSortSelect")?.addEventListener("change", (e) => {
    state.offerSort = e.target.value || "price_asc";
    renderTierInspector(state.currentTiers, { fromHistoryFallback: state.fromHistoryFallback });
  });
  mount.querySelectorAll("[data-offer-brand]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const val = btn.dataset.offerBrand || "";
      state.offerFilterBrand = state.offerFilterBrand === val ? "" : val;
      renderTierInspector(state.currentTiers, { fromHistoryFallback: state.fromHistoryFallback });
    });
  });
  mount.querySelector("#resetOfferFiltersBtn")?.addEventListener("click", () => {
    state.offerFilterInStock = false;
    state.offerFilterBrand = "";
    renderTierInspector(state.currentTiers, { fromHistoryFallback: state.fromHistoryFallback });
  });
  mount.querySelector("#inspectorRefreshLiveBtn")?.addEventListener("click", () => {
    if (state.currentQuery) startSearch(state.currentQuery, { forceRefresh: true });
  });
  if (mount.querySelector("#inspectorRefreshLiveBtn")) updateRefreshButtons();
  mount.querySelectorAll("[data-quality-index]").forEach((button) => {
    button.onclick = () => showQualityDetails(filtered[Number(button.dataset.qualityIndex)]);
  });
  mount.querySelectorAll("tbody tr[data-offer-href]").forEach((row) => {
    row.addEventListener("click", (e) => {
      if (e.target.closest("a, button")) return;
      const href = row.dataset.offerHref;
      if (href && href !== "#") window.open(href, "_blank", "noopener,noreferrer");
    });
    row.addEventListener("keydown", (e) => {
      if (e.target !== row) return;
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        const href = row.dataset.offerHref;
        if (href && href !== "#") window.open(href, "_blank", "noopener,noreferrer");
      }
    });
  });
}

const MIN_REPAIR_TTC = 40;

function repairFloor(item) {
  return item.is_custom ? 0 : Math.max(MIN_REPAIR_TTC, Number(item.minimum_price_ttc || 0));
}

function tierBounds(tier) {
  const tiers = state.currentTiers.filter(canQuote);
  const i = tiers.indexOf(tier);
  const gap = Number(tier.tier_gap_ttc ?? 5);
  const lower = i > 0 ? tiers[i - 1].client_price_ttc + gap : 0;
  const upper = tiers[i + 1] ? tiers[i + 1].client_price_ttc - gap : Infinity;
  return [Math.max(repairFloor(tier), Math.round(lower * 100) / 100), Math.round(upper * 100) / 100];
}

// Keep the server's quality weights when a technician edits a price locally.
function refreshRecommendation(tiers) {
  const eligible = tiers.filter(t => canQuote(t) && t.in_stock_count > 0 &&
    !t.is_history_fallback && t.net_margin_ttc >= 0);
  const score = t => Math.round(t.client_price_ttc / t.quality_weight * 1e6);
  const winner = eligible.length > 1
    ? eligible.sort((a, b) => score(a) - score(b) || b.rank - a.rank)[0] : null;
  for (const t of tiers.filter(canQuote)) {
    t.recommended = t === winner;
    t.badge = t.recommended ? "Recommandé" : t.base_badge;
  }
}

function recommendationText(tiers) {
  const winner = tiers.find(t => t.recommended);
  if (!winner) return "";
  const available = tiers.filter(t => canQuote(t) && t.in_stock_count > 0 && t.net_margin_ttc >= 0);
  const i = available.indexOf(winner);
  const other = available[i - 1] || available[i + 1];
  if (!other) return "";
  const delta = winner.client_price_ttc - other.client_price_ttc;
  return `Meilleur rapport qualité-prix · ${winner.short_label} · ${fmtEur(Math.abs(delta))} de ${delta > 0 ? "plus" : "moins"} que la gamme « ${other.short_label} »`;
}

function overrideTierPrice(qualityTier, newPriceTtc) {
  const tier = state.currentTiers.find((t) => t.quality_tier === qualityTier);
  if (!tier || !canQuote(tier)) return;
  if (tier._auto_client_price_ttc === undefined) {
    tier._auto_client_price_ttc = Number(tier.client_price_ttc || 0);
  }
  const parsed = Number(newPriceTtc);
  if (!Number.isFinite(parsed)) return;
  const [min, max] = tierBounds(tier);
  const price = Math.round(parsed * 100) / 100;
  if (price < min || price > max) {
    state.editingTierPriceKey = null;
    const limit = price < min ? `Minimum de ${fmtEur(min)}` : `Maximum de ${fmtEur(max)}`;
    toast(`${limit} pour respecter la marge et l’écart entre gammes.`, "err");
    renderTiers(state.currentTiers, { fromCache: true, fromHistoryFallback: state.fromHistoryFallback });
    return;
  }
  const costTtc = Number(tier.cost_ttc || 0);
  const shipTtc = Number(tier.shipping_ttc || 0);
  const savEur = Number(tier.warranty_reserve_eur || 0);

  tier.client_price_ttc = price;
  tier._manual_override = Math.abs(price - tier._auto_client_price_ttc) > 0.005;
  tier.margin_ttc = Math.round((price - costTtc) * 100) / 100;
  tier.net_margin_ttc = Math.round((price - costTtc - shipTtc - savEur) * 100) / 100;
  tier.net_margin_pct = price > 0 ? Math.round((tier.net_margin_ttc / price) * 1000) / 10 : 0;
  refreshRecommendation(state.currentTiers);
  state.editingTierPriceKey = null;

  const qKey = state.currentQueryKey || `${state.currentPartLabel}:${state.currentDeviceModel}`;
  const cartMatch = state.cart.find((c) => c.query_key === qKey && c.quality_tier === qualityTier);
  if (cartMatch) {
    cartMatch.client_price_ttc = price;
    saveCartToStorage();
    renderRepairCart();
  }

  renderTiers(state.currentTiers, { fromCache: true, fromHistoryFallback: state.fromHistoryFallback });
  renderPrintQuoteSheet();
}

function canQuote(item) {
  return item.quality_tier !== "a_verifier" && !item.unavailable;
}

function renderTiers(tiers, { fromCache = false, fromHistoryFallback = false } = {}) {
  state.currentTiers = tiers;
  state.fromHistoryFallback = Boolean(fromHistoryFallback);
  $("#copyQuoteBtn").disabled = !tiers.some(canQuote);

  if (tiers.length > 0 && !state.inspectorShowAll) {
    const stillValid = tiers.some((t) => t.quality_tier === state.selectedTierKey);
    if (!stillValid) state.selectedTierKey = tiers[0].quality_tier;
  }

  const countCls = tiers.length <= 2 ? `tiers-count-${tiers.length}` : "";
  const recommendation = recommendationText(tiers);

  const html = `
    <div class="tiers-grid ${countCls}">
      ${tiers
        .map((tier, idx) => {
          if (!canQuote(tier)) {
            const active = !state.inspectorShowAll && tier.quality_tier === state.selectedTierKey;
            return `<article class="tier-card tech-only ${active ? "is-selected" : ""}" data-select-tier="${esc(tier.quality_tier)}">
              <h2 class="tier-title">${esc(tier.short_label)}</h2>
              <p>${tier.unavailable ? "Aucune offre en stock" : esc(tier.description)}</p>
              <div><span class="pill pill-amber">Hors devis</span> · Voir les offres (${tier.offer_count}) →</div>
            </article>`;
          }
          if (tier._auto_client_price_ttc === undefined) {
            tier._auto_client_price_ttc = Number(tier.client_price_ttc || 0);
          }
          const prev = state.lastTierPrices[tier.quality_tier];
          const changed =
            prev !== undefined &&
            (prev.client !== tier.client_price_ttc || prev.median !== tier.median_supplier_ttc);
          state.lastTierPrices[tier.quality_tier] = {
            client: tier.client_price_ttc,
            median: tier.median_supplier_ttc,
          };

          const isRecommended = tier.recommended;
          const adjusted = tier.price_adjustment_ttc && !tier._manual_override
            ? `<span class="tier-manual-tag tech-only" title="Règle initiale ${fmtEur(tier.rule_price_ttc)} · Minimum de 40 €, marge minimale et écart de 5 € entre gammes">Ajusté</span>`
            : "";
          const isFallbackTier = Boolean(tier.is_history_fallback || fromHistoryFallback);
          const isSelected = !state.inspectorShowAll && tier.quality_tier === state.selectedTierKey;
          const isEditingPrice = state.editingTierPriceKey === tier.quality_tier;
          const badgeClass =
            tier.badge === "Officiel"
              ? "pill-accent"
              : isRecommended
              ? "pill-green"
              : tier.badge === "Dalle origine"
              ? "pill-amber"
              : "pill-neutral";

          const trend = tier.price_trend;
          let trendHtml = "";
          if (trend && trend.baseline_ttc > 0) {
            const sign = trend.delta_pct > 0 ? "+" : "";
            const pctStr = `${sign}${Number(trend.delta_pct).toFixed(0)} %`;
            if (trend.direction === "down") {
              trendHtml = `<span class="price-trend-badge down tech-only" title="Baisse par rapport au ${esc(formatDayFr(trend.baseline_day))} (${fmtEurExact(trend.baseline_ttc)} TTC)">▼ ${pctStr}</span>`;
            } else if (trend.direction === "up") {
              trendHtml = `<span class="price-trend-badge up tech-only" title="Hausse par rapport au ${esc(formatDayFr(trend.baseline_day))} (${fmtEurExact(trend.baseline_ttc)} TTC)">▲ ${pctStr}</span>`;
            }
          }

          const netMargin =
            tier.net_margin_ttc !== undefined ? Number(tier.net_margin_ttc) : Number(tier.margin_ttc);
          const netPct = tier.net_margin_pct !== undefined ? Number(tier.net_margin_pct) : 0;
          const netCls = netMargin < 0 ? "neg-margin" : netMargin < 15 ? "low-margin" : "";
          const netWarn = netMargin < 15 ? " ⚠" : "";

          const inCart = state.cart.some(
            (c) => c.query_key === state.currentQueryKey && c.quality_tier === tier.quality_tier
          );

          const offerCount = Number(tier.offer_count || (tier.offers || []).length || 0);
          const supCount = Number(tier.supplier_count || 0);

          const priceDisplayHtml = isEditingPrice
            ? `<input type="number" class="tier-price-inline-input" data-tier-price-input="${esc(tier.quality_tier)}" value="${Number(tier.client_price_ttc)}" min="${tierBounds(tier)[0]}" step="0.01" aria-label="Prix client TTC" />`
            : `<div class="client-price-val mono">${fmtEur(tier.client_price_ttc)}</div>`;

          return `
            <article class="tier-card ${isRecommended ? "tier-recommended" : ""} ${isSelected ? "is-selected" : ""}" data-select-tier="${esc(tier.quality_tier)}">
              <div class="tier-head">
                <div style="min-width:0;">
                  <h2 class="tier-title">${esc(tier.label)}</h2>
                  <p class="tier-desc" title="${esc(tier.description)}">${esc(tier.description)}</p>
                </div>
                <div class="tier-head-badges">
                  <span class="pill ${badgeClass}">${esc(tier.badge)}</span>
                  ${trendHtml}
                </div>
              </div>

              <div class="tier-hero-band ${changed && !fromCache ? "price-updated" : ""}">
                <div class="tier-price-block">
                  <div class="tier-price-row">
                    ${priceDisplayHtml}
                    <div class="tier-price-edit-tools tech-only">
                      <button type="button" class="tier-nudge-btn" data-tier-nudge="${esc(tier.quality_tier)}" data-delta="-5" title="Baisser de 5 €">−5</button>
                      <button type="button" class="tier-nudge-btn" data-tier-edit="${esc(tier.quality_tier)}" title="Saisir un prix personnalisé">✎</button>
                      <button type="button" class="tier-nudge-btn" data-tier-nudge="${esc(tier.quality_tier)}" data-delta="5" title="Augmenter de 5 €">+5</button>
                      ${tier._manual_override ? `<button type="button" class="tier-nudge-btn" data-tier-reset="${esc(tier.quality_tier)}" title="Rétablir le prix calculé (${fmtEur(tier._auto_client_price_ttc)})">↺</button>` : ""}
                    </div>
                  </div>
                  <div class="tier-price-subrow">
                    <span class="client-price-label">${isFallbackTier ? "Historique TTC" : "TTC posé"}</span>
                    ${tier._manual_override ? `<span class="tier-manual-tag tech-only">Modifié</span>` : adjusted}
                  </div>
                </div>
                <div class="tier-quick-stats tech-only">
                  <span class="tier-net-pill ${netCls} mono" title="Marge nette réelle après port TTC et provision SAV">
                    ${netMargin >= 0 ? "+" : ""}${fmtEurExact(netMargin)} · ${netPct.toFixed(0)} %${netWarn}
                  </span>
                  <span class="tier-ht-sub mono">Méd. ${fmtEurExact(tier.median_supplier_ttc)} TTC</span>
                </div>
              </div>

              <div class="tier-card-foot">
                <button type="button" class="tier-inspect-btn tech-only" data-inspect-tier="${esc(tier.quality_tier)}">
                  <span class="kbd-num">${idx + 1}</span>
                  <span>${offerCount} offre${offerCount > 1 ? "s" : ""} · ${supCount} fourn.</span>
                  <span class="tier-inspect-label" style="margin-left:auto;">${isSelected ? "Affiché ✓" : "Voir offres →"}</span>
                </button>
                <button type="button" class="btn btn-sm tier-add-cart-btn ${inCart ? "in-cart" : ""}" data-add-cart="${esc(tier.quality_tier)}">
                  ${inCart ? "✓ Devis" : "+ Devis"}
                </button>
              </div>
            </article>
          `;
        })
        .join("")}
    </div>
    ${recommendation ? `<div class="quote-recommendation" title="Comparaison des gammes en stock selon le prix TTC et le niveau de qualité">${esc(recommendation)}</div>` : ""}
    <section id="tierInspector" class="tier-inspector tech-only" aria-label="Détail des offres fournisseurs"></section>
  `;

  $("#resultsContainer").innerHTML = html;

  $$("#resultsContainer .tier-card[data-select-tier]").forEach((card) => {
    card.addEventListener("click", (e) => {
      if (e.target.closest("[data-add-cart], .tier-price-edit-tools, [data-tier-price-input]")) return;
      if (document.body.classList.contains("client-mode")) return;
      selectInspectorTier(card.dataset.selectTier, { showAll: false });
    });
  });

  $$("[data-add-cart]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      addTierToCart(btn.dataset.addCart);
    });
  });

  $$("[data-tier-nudge]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const key = btn.dataset.tierNudge;
      const delta = Number(btn.dataset.delta || 0);
      const t = state.currentTiers.find((x) => x.quality_tier === key);
      if (t) overrideTierPrice(key, Number(t.client_price_ttc || 0) + delta);
    });
  });

  $$("[data-tier-reset]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const key = btn.dataset.tierReset;
      const t = state.currentTiers.find((x) => x.quality_tier === key);
      if (t && t._auto_client_price_ttc !== undefined) {
        overrideTierPrice(key, t._auto_client_price_ttc);
      }
    });
  });

  $$("[data-tier-edit]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      state.editingTierPriceKey = btn.dataset.tierEdit;
      renderTiers(state.currentTiers, { fromCache: true, fromHistoryFallback: state.fromHistoryFallback });
      const inp = $(`[data-tier-price-input="${state.editingTierPriceKey}"]`);
      if (inp) {
        inp.focus();
        inp.select();
      }
    });
  });

  $$("[data-tier-price-input]").forEach((inp) => {
    const key = inp.dataset.tierPriceInput;
    inp.addEventListener("click", (e) => e.stopPropagation());
    inp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        overrideTierPrice(key, inp.value);
      } else if (e.key === "Escape") {
        e.preventDefault();
        state.editingTierPriceKey = null;
        renderTiers(state.currentTiers, { fromCache: true, fromHistoryFallback: state.fromHistoryFallback });
      }
    });
    inp.addEventListener("blur", () => {
      if (state.editingTierPriceKey === key) {
        overrideTierPrice(key, inp.value);
      }
    });
  });

  renderTierInspector(tiers, { fromHistoryFallback });
}

function isOriginalQualityTier(itemOrTier) {
  return String(itemOrTier?.quality_tier || "").toLowerCase() === "original";
}

function buildWarrantyNoticeText(items = []) {
  const list = Array.isArray(items) ? items : [];
  const originalCount = list.filter((it) => isOriginalQualityTier(it)).length;
  if (list.length > 0 && originalCount === list.length) {
    return "Tarif indicatif TTC valable 7 jours — Garantie atelier Station M incluse (remplacement par pièce d'origine uniquement).";
  }
  if (originalCount > 0 && originalCount < list.length) {
    return "Tarif indicatif TTC valable 7 jours — Garantie atelier Station M applicable uniquement sur la/les pièce(s) d'origine (hors pièces compatibles).";
  }
  return "Tarif indicatif TTC valable 7 jours — Garantie atelier applicable uniquement en cas de remplacement par une pièce d'origine (non incluse sur pièce compatible).";
}

function copyCustomerQuote() {
  const quotable = state.currentTiers.filter(canQuote);
  if (!quotable.length) return;
  const shop = state.settings.shop_name || "STATION M";
  const lines = [
    `${shop} — Devis réparation (${state.currentPartLabel} ${state.currentDeviceModel.toUpperCase()}) :`,
    "",
    ...quotable.map(
      (t) => `• ${t.short_label} : ${fmtEur(t.client_price_ttc)} TTC (pose comprise)`
    ),
    "",
    "Tarif indicatif TTC valable 7 jours — Garantie atelier Station M applicable uniquement en cas de remplacement par une pièce d'origine.",
    "47 Rue du Maréchal Foch, 78250 Meulan-en-Yvelines · 01 86 10 14 83",
  ];
  navigator.clipboard
    .writeText(lines.join("\n"))
    .then(() => toast("Devis client copié dans le presse-papiers", "ok"))
    .catch(() => toast("Impossible de copier automatiquement", "err"));
}

/* ── Multi-Part Repair Cart (Panier Réparation + Remise Pack Auto) ──────────── */

const CART_STORAGE_KEY = "station_m_repair_cart_v1";

function loadCartFromStorage() {
  try {
    const raw = localStorage.getItem(CART_STORAGE_KEY);
    if (!raw) return;
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed.items)) {
      state.cart = parsed.items;
      let adjusted = false;
      for (const item of state.cart) {
        if (item.client_price_ttc < repairFloor(item)) {
          item.client_price_ttc = repairFloor(item);
          adjusted = true;
        }
      }
      if (adjusted) toast("Le minimum de réparation a été appliqué au panier restauré.");
    }
    if (typeof parsed.bundleEnabled === "boolean") state.cartBundleEnabled = parsed.bundleEnabled;
    if (typeof parsed.bundleDiscount === "number" && parsed.bundleDiscount >= 0) {
      state.cartBundleDiscount = parsed.bundleDiscount;
    }
    if (typeof parsed.manualDiscount === "number" && parsed.manualDiscount >= 0) {
      state.cartManualDiscount = parsed.manualDiscount;
    }
    if (typeof parsed.clientName === "string") state.cartClientName = parsed.clientName;
    if (typeof parsed.clientPhone === "string") state.cartClientPhone = parsed.clientPhone;
    if (typeof parsed.note === "string") state.cartNote = parsed.note;
  } catch {
    state.cart = [];
  }
}

function saveCartToStorage() {
  try {
    localStorage.setItem(
      CART_STORAGE_KEY,
      JSON.stringify({
        items: state.cart,
        bundleEnabled: state.cartBundleEnabled,
        bundleDiscount: state.cartBundleDiscount,
        manualDiscount: state.cartManualDiscount,
        clientName: state.cartClientName,
        clientPhone: state.cartClientPhone,
        note: state.cartNote,
      })
    );
  } catch {
    // ignore storage quota error
  }
}

function pulseRepairCartDock() {
  const panel = $("#repairCartPanel");
  if (!panel || !state.cart.length) return;
  panel.classList.remove("pulse");
  void panel.offsetWidth;
  panel.classList.add("pulse");
  setTimeout(() => panel.classList.remove("pulse"), 460);
}

function addTierToCart(qualityTier) {
  const tier = state.currentTiers.find((t) => t.quality_tier === qualityTier);
  if (!tier || !canQuote(tier)) return;

  const qKey = state.currentQueryKey || `${state.currentPartLabel}:${state.currentDeviceModel}`;
  const item = {
    id: `${qKey}::${tier.quality_tier}`,
    query_key: qKey,
    part_label: state.currentPartLabel || "Pièce",
    device_model: state.currentDeviceModel || state.currentQuery,
    quality_tier: tier.quality_tier,
    quality_label: tier.short_label || tier.label,
    client_price_ttc: Number(tier.client_price_ttc || 0),
    minimum_price_ttc: repairFloor(tier),
    original_price_ttc: Number(tier._auto_client_price_ttc ?? tier.client_price_ttc ?? 0),
    cost_ttc: Number(tier.cost_ttc || 0),
    shipping_ttc: Number(tier.shipping_ttc || 0),
    warranty_reserve_eur: Number(tier.warranty_reserve_eur || 0),
    median_ht: Number(tier.median_supplier_ht || 0),
  };

  // If the same part+model (query_key) is already in the cart, update its quality tier cleanly;
  // otherwise append as a new repair item (e.g. Écran + Batterie).
  const existingIdx = state.cart.findIndex((c) => c.query_key === qKey);
  if (existingIdx >= 0) {
    if (state.cart[existingIdx].quality_tier === tier.quality_tier) {
      state.cart.splice(existingIdx, 1);
      toast(`Retiré du panier : ${item.part_label} (${item.quality_label})`, "");
    } else {
      state.cart[existingIdx] = item;
      toast(`Gamme mise à jour dans le panier : ${item.quality_label}`, "ok");
    }
  } else {
    state.cart.push(item);
    toast(`Ajouté au panier : ${item.part_label} ${item.device_model.toUpperCase()}`, "ok");
  }

  saveCartToStorage();
  renderRepairCart();
  pulseRepairCartDock();
  if (state.currentTiers.length) {
    renderTiers(state.currentTiers, { fromCache: true });
  }
}

function addCustomCartLine({ title, model = "", qualityTier = "custom", qualityLabel = "Prestation atelier", priceTtc = 0 }) {
  const cleanTitle = String(title || "").trim();
  const cleanModel = String(model || "").trim() || state.currentDeviceModel || "";
  const cleanPrice = Math.max(0, Math.round((Number(priceTtc) || 0) * 100) / 100);
  if (!cleanTitle) {
    toast("Saisissez un libellé pour la prestation", "err");
    return;
  }
  const item = {
    id: `custom::${Date.now()}::${Math.random().toString(36).slice(2, 6)}`,
    query_key: `custom:${Date.now()}:${cleanTitle}`,
    part_label: cleanTitle,
    device_model: cleanModel,
    quality_tier: qualityTier || "custom",
    quality_label: qualityLabel || "Prestation atelier",
    client_price_ttc: cleanPrice,
    original_price_ttc: cleanPrice,
    cost_ttc: 0,
    shipping_ttc: 0,
    warranty_reserve_eur: 0,
    median_ht: 0,
    is_custom: true,
  };
  state.cart.push(item);
  state.cartForceOpen = true;
  state.cartExpanded = true;
  saveCartToStorage();
  renderRepairCart();
  pulseRepairCartDock();
  toast(`Ligne ajoutée au devis : ${cleanTitle} (${fmtEur(cleanPrice)})`, "ok");
}

function removeCartItem(index) {
  if (index < 0 || index >= state.cart.length) return;
  state.cart.splice(index, 1);
  saveCartToStorage();
  renderRepairCart();
  if (state.currentTiers.length) {
    renderTiers(state.currentTiers, { fromCache: true });
  }
  if (state.multiPartModel) {
    renderMultiPartGrid();
  }
}

function clearCart() {
  state.cart = [];
  state.cartManualDiscount = 0;
  state.cartForceOpen = false;
  if ($("#cartManualDiscount")) $("#cartManualDiscount").value = "0";
  saveCartToStorage();
  renderRepairCart();
  if (state.currentTiers.length) {
    renderTiers(state.currentTiers, { fromCache: true });
  }
  if (state.multiPartModel) {
    renderMultiPartGrid();
  }
}

function computeCartSummary() {
  const count = state.cart.length;
  const subtotalTtc = state.cart.reduce((s, it) => s + Number(it.client_price_ttc || 0), 0);
  const perExtra = state.cartBundleEnabled ? Math.max(0, Number(state.cartBundleDiscount || 0)) : 0;
  const rawBundle = count >= 2 ? perExtra * (count - 1) : 0;
  const floor = state.cart.reduce((sum, item) => sum + repairFloor(item), 0);
  const discountRoom = Math.max(0, Math.round((subtotalTtc - floor) * 100) / 100);
  const bundleDiscount = Math.min(rawBundle, discountRoom);
  const manualDiscount = Math.min(
    Math.max(0, Number(state.cartManualDiscount || 0)),
    Math.max(0, discountRoom - bundleDiscount)
  );
  const totalDiscount = Math.round((bundleDiscount + manualDiscount) * 100) / 100;
  const totalTtc = Math.max(0, Math.round((subtotalTtc - totalDiscount) * 100) / 100);

  const totalCostTtc = state.cart.reduce((s, it) => s + Number(it.cost_ttc || 0), 0);
  const totalSav = state.cart.reduce((s, it) => s + Number(it.warranty_reserve_eur || 0), 0);
  // Shared single supplier shipment across bundled parts (instead of charging shipping N times)
  const sharedShipping = count > 0 ? Math.max(...state.cart.map((it) => Number(it.shipping_ttc || 0))) : 0;
  const netMarginTtc = Math.round((totalTtc - totalCostTtc - sharedShipping - totalSav) * 100) / 100;
  const netMarginPct = totalTtc > 0 ? Math.round((netMarginTtc / totalTtc) * 1000) / 10 : 0;

  return {
    count,
    subtotalTtc,
    bundleDiscount,
    manualDiscount,
    totalDiscount,
    discountLimited: rawBundle + Number(state.cartManualDiscount || 0) > discountRoom + 0.005,
    totalTtc,
    totalCostTtc,
    sharedShipping,
    totalSav,
    netMarginTtc,
    netMarginPct,
  };
}

function updateCartTotalsAndDock() {
  const sum = computeCartSummary();
  const countPill = $("#cartCountPill");
  if (countPill) countPill.textContent = `${sum.count} pièce${sum.count > 1 ? "s" : ""}`;

  const dockTotal = $("#cartDockTotal");
  if (dockTotal) dockTotal.textContent = `${fmtEur(sum.totalTtc)} TTC`;

  const dockDisc = $("#cartDockDiscount");
  if (dockDisc) {
    if (sum.totalDiscount > 0) {
      dockDisc.textContent = `Remise −${fmtEur(sum.totalDiscount)}`;
      dockDisc.style.display = "inline-flex";
    } else {
      dockDisc.style.display = "none";
    }
  }

  const netPillClass = sum.netMarginTtc < 15 ? "pill-amber" : "pill-green";
  const dockMargin = $("#cartDockMargin");
  if (dockMargin) {
    dockMargin.className = `pill ${netPillClass} tech-only`;
    dockMargin.textContent = `Marge ${sum.netMarginTtc >= 0 ? "+" : ""}${fmtEurExact(sum.netMarginTtc)}`;
    dockMargin.style.display = sum.count > 0 ? "inline-flex" : "none";
  }

  const totalsEl = $("#repairCartTotals");
  if (totalsEl) {
    const discParts = [];
    if (sum.bundleDiscount > 0) discParts.push(`Pack −${fmtEur(sum.bundleDiscount)}`);
    if (sum.manualDiscount > 0) discParts.push(`Libre −${fmtEur(sum.manualDiscount)}`);
    totalsEl.innerHTML = `
      <div class="cart-totals-left">
        ${sum.discountLimited ? '<span class="pill pill-amber tech-only">Remise plafonnée au minimum des réparations</span>' : ""}
        ${sum.totalDiscount > 0 ? `<span>Sous-total : <strong class="mono">${fmtEur(sum.subtotalTtc)}</strong></span><span class="pill pill-green">Remise : ${esc(discParts.join(" · "))}</span>` : ""}
        <span class="tech-only">Achat pièces TTC : <strong class="mono">${fmtEurExact(sum.totalCostTtc)}</strong> (Port ${fmtEurExact(sum.sharedShipping)} · SAV ${fmtEurExact(sum.totalSav)})</span>
        <span class="pill ${netPillClass} tech-only">Marge nette réelle : ${sum.netMarginTtc >= 0 ? "+" : ""}${fmtEurExact(sum.netMarginTtc)} (${sum.netMarginPct.toFixed(0)} %)</span>
      </div>
      <div class="cart-totals-right">
        <span style="font-size:12px; font-weight:700; color:var(--ink-500); text-transform:uppercase;">Total Client TTC (pose comprise)</span>
        <span class="cart-grand-total mono">${fmtEur(sum.totalTtc)}</span>
      </div>
    `;
  }

  const hasItems = state.cart.length > 0;
  if ($("#copyCartQuoteBtn")) $("#copyCartQuoteBtn").disabled = !hasItems;
  if ($("#whatsappCartBtn")) $("#whatsappCartBtn").disabled = !hasItems;
  if ($("#printCartBtn")) $("#printCartBtn").disabled = !hasItems && !state.currentTiers.some(canQuote);

  renderPrintQuoteSheet();
}

function renderRepairCart() {
  const panel = $("#repairCartPanel");
  if (!panel) return;
  if (!state.cart.length && !state.cartForceOpen) {
    panel.style.display = "none";
    document.body.classList.remove("has-cart-dock");
    setCartExpanded(false);
    renderPrintQuoteSheet();
    return;
  }

  panel.style.display = "flex";
  document.body.classList.toggle("has-cart-dock", state.activeTab === "search");
  setCartExpanded(state.cartExpanded);

  const toggleEl = $("#cartBundleToggle");
  const amtEl = $("#cartBundleAmount");
  const manEl = $("#cartManualDiscount");
  const nameEl = $("#cartClientName");
  const phoneEl = $("#cartClientPhone");
  const noteEl = $("#cartNoteInput");
  if (toggleEl) toggleEl.checked = state.cartBundleEnabled;
  if (amtEl && document.activeElement !== amtEl) amtEl.value = String(state.cartBundleDiscount);
  if (manEl && document.activeElement !== manEl) manEl.value = String(state.cartManualDiscount || 0);
  if (nameEl && document.activeElement !== nameEl) nameEl.value = state.cartClientName || "";
  if (phoneEl && document.activeElement !== phoneEl) phoneEl.value = state.cartClientPhone || "";
  if (noteEl && document.activeElement !== noteEl) noteEl.value = state.cartNote || "";

  const itemsEl = $("#repairCartItems");
  if (itemsEl) {
    if (!state.cart.length) {
      itemsEl.innerHTML = `<div class="cart-empty-hint">Aucune pièce dans le devis pour l'instant — ajoutez une prestation libre ci-dessous ou cliquez sur <strong>+ Devis</strong> depuis une recherche.</div>`;
    } else {
      itemsEl.innerHTML = state.cart
        .map((it, idx) => {
          const isOrig = isOriginalQualityTier(it);
          const origPrice = it.original_price_ttc !== undefined ? Number(it.original_price_ttc) : Number(it.client_price_ttc || 0);
          const priceModified = Math.abs(Number(it.client_price_ttc || 0) - origPrice) > 0.005;
          const lineMargin = Math.round((Number(it.client_price_ttc || 0) - Number(it.cost_ttc || 0)) * 100) / 100;
          return `
            <div class="cart-item-row" data-cart-row="${idx}">
              <div class="cart-item-info">
                <div class="cart-item-edit-fields">
                  <input type="text" class="cart-inline-input" data-cart-field="part_label" data-cart-idx="${idx}" value="${esc(it.part_label || "")}" placeholder="Prestation" aria-label="Prestation" />
                  <input type="text" class="cart-inline-input" data-cart-field="device_model" data-cart-idx="${idx}" value="${esc(String(it.device_model || "").toUpperCase())}" placeholder="Appareil" aria-label="Appareil" />
                  <input type="text" class="cart-inline-input is-sub" data-cart-field="quality_label" data-cart-idx="${idx}" value="${esc(it.quality_label || "")}" placeholder="Qualité / détail" aria-label="Qualité" />
                  <button type="button" class="cart-warranty-toggle ${isOrig ? "is-original" : ""}" data-toggle-warranty="${idx}" title="Cliquer pour basculer la garantie atelier (Origine vs Compatible)">
                    ${isOrig ? "✓ Origine (garanti)" : "Compatible"}
                  </button>
                </div>
                <div class="cart-item-sub tech-only" data-cart-sub="${idx}">
                  ${it.is_custom ? "Ligne libre atelier" : `Achat médian TTC ${fmtEurExact(it.cost_ttc)}`}
                  · Marge ligne <strong class="mono">${lineMargin >= 0 ? "+" : ""}${fmtEurExact(lineMargin)}</strong>
                </div>
              </div>
              <div class="cart-item-right">
                <div class="cart-price-stepper">
                  <button type="button" class="cart-step-btn" data-cart-step="${idx}" data-delta="-5" title="−5 €">−5</button>
                  <input type="number" class="cart-price-input mono" data-cart-price="${idx}" value="${Number(it.client_price_ttc || 0)}" min="${repairFloor(it)}" step="0.01" aria-label="Prix TTC" />
                  <button type="button" class="cart-step-btn" data-cart-step="${idx}" data-delta="5" title="+5 €">+5</button>
                  ${priceModified ? `<button type="button" class="cart-reset-price-btn" data-cart-reset-price="${idx}" title="Rétablir ${fmtEur(origPrice)}">↺</button>` : ""}
                </div>
                <button type="button" class="cart-remove-btn" data-remove-cart="${idx}" title="Retirer cette pièce">×</button>
              </div>
            </div>
          `;
        })
        .join("");
    }
  }

  $$("[data-cart-field]").forEach((inp) => {
    inp.addEventListener("input", () => {
      const idx = Number(inp.dataset.cartIdx);
      const field = inp.dataset.cartField;
      if (!state.cart[idx] || !field) return;
      state.cart[idx][field] = inp.value;
      saveCartToStorage();
      renderPrintQuoteSheet();
    });
  });

  $$("[data-toggle-warranty]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.toggleWarranty);
      const item = state.cart[idx];
      if (!item) return;
      item.quality_tier = isOriginalQualityTier(item) ? "compatible" : "original";
      saveCartToStorage();
      renderRepairCart();
    });
  });

  $$("[data-cart-step]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.cartStep);
      const delta = Number(btn.dataset.delta || 0);
      const item = state.cart[idx];
      if (!item) return;
      const desired = Math.round((Number(item.client_price_ttc || 0) + delta) * 100) / 100;
      item.client_price_ttc = Math.max(repairFloor(item), desired);
      if (desired < repairFloor(item)) toast(`Prix minimum de cette réparation · ${fmtEur(repairFloor(item))}`, "err");
      saveCartToStorage();
      renderRepairCart();
    });
  });

  $$("[data-cart-price]").forEach((inp) => {
    inp.addEventListener("input", () => {
      const idx = Number(inp.dataset.cartPrice);
      const item = state.cart[idx];
      if (!item) return;
      const v = parseFloat(inp.value);
      if (!Number.isFinite(v)) return;
      item.client_price_ttc = Math.max(repairFloor(item), Math.round(v * 100) / 100);
      const lineMargin = Math.round((item.client_price_ttc - Number(item.cost_ttc || 0)) * 100) / 100;
      const subEl = $(`[data-cart-sub="${idx}"]`);
      if (subEl) {
        subEl.innerHTML = `${item.is_custom ? "Ligne libre atelier" : `Achat médian TTC ${fmtEurExact(item.cost_ttc)}`} · Marge ligne <strong class="mono">${lineMargin >= 0 ? "+" : ""}${fmtEurExact(lineMargin)}</strong>`;
      }
      saveCartToStorage();
      updateCartTotalsAndDock();
    });
    inp.addEventListener("blur", () => {
      if (Number(inp.value) < Number(inp.min)) toast(`Prix minimum de cette réparation · ${fmtEur(inp.min)}`, "err");
      renderRepairCart();
    });
  });

  $$("[data-cart-reset-price]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.cartResetPrice);
      const item = state.cart[idx];
      if (!item || item.original_price_ttc === undefined) return;
      item.client_price_ttc = Math.max(repairFloor(item), Number(item.original_price_ttc));
      saveCartToStorage();
      renderRepairCart();
    });
  });

  $$("[data-remove-cart]").forEach((btn) => {
    btn.addEventListener("click", () => removeCartItem(Number(btn.dataset.removeCart)));
  });

  updateCartTotalsAndDock();
}

function buildCartQuoteText() {
  const shop = state.settings.shop_name || "STATION M";
  const sum = computeCartSummary();
  const headerTitle =
    state.cart.length > 1
      ? `${shop} — Devis réparation multi-pièces :`
      : `${shop} — Devis réparation :`;
  const lines = [
    headerTitle,
    "",
    ...state.cart.map((it) => {
      const modelTxt = String(it.device_model || "").trim().toUpperCase();
      const modelPart = modelTxt ? ` ${modelTxt}` : "";
      const qualTxt = String(it.quality_label || "").trim();
      const qualPart = qualTxt ? ` (${qualTxt})` : "";
      return `• ${it.part_label}${modelPart}${qualPart} : ${fmtEur(it.client_price_ttc)} TTC`;
    }),
    "",
  ];
  if (sum.totalDiscount > 0) {
    lines.push(`Sous-total : ${fmtEur(sum.subtotalTtc)} TTC`);
    if (sum.bundleDiscount > 0) {
      lines.push(`Remise pack multi-pièces : -${fmtEur(sum.bundleDiscount)} TTC`);
    }
    if (sum.manualDiscount > 0) {
      lines.push(`Remise commerciale : -${fmtEur(sum.manualDiscount)} TTC`);
    }
  }
  lines.push(`TOTAL CLIENT TTC (pose comprise) : ${fmtEur(sum.totalTtc)}`);
  if (state.cartNote && state.cartNote.trim()) {
    lines.push(`Note : ${state.cartNote.trim()}`);
  }
  lines.push("");
  lines.push(buildWarrantyNoticeText(state.cart));
  lines.push("47 Rue du Maréchal Foch, 78250 Meulan-en-Yvelines · 01 86 10 14 83");
  return lines.join("\n");
}

function copyCartQuote() {
  if (!state.cart.length) return;
  navigator.clipboard
    .writeText(buildCartQuoteText())
    .then(() => toast("Devis multi-pièces copié dans le presse-papiers", "ok"))
    .catch(() => toast("Impossible de copier automatiquement", "err"));
}

function openCartWhatsApp() {
  if (!state.cart.length) return;
  const url = `https://wa.me/?text=${encodeURIComponent(buildCartQuoteText())}`;
  window.open(url, "_blank", "noopener,noreferrer");
}

function renderPrintQuoteSheet() {
  const sheet = $("#printQuoteSheet");
  if (!sheet) return;

  const hasCart = state.cart.length > 0;
  const quotable = state.currentTiers.filter(canQuote);
  const hasTiers = !hasCart && quotable.length > 0;
  if (!hasCart && !hasTiers) {
    sheet.innerHTML = "";
    return;
  }

  const now = new Date();
  const validUntil = new Date(now.getTime() + 7 * 86400 * 1000);
  const pad2 = (n) => String(n).padStart(2, "0");
  const quoteNum = `SM-${now.getFullYear()}${pad2(now.getMonth() + 1)}${pad2(now.getDate())}-${pad2(now.getHours())}${pad2(now.getMinutes())}`;
  const dateStr = `${pad2(now.getDate())}/${pad2(now.getMonth() + 1)}/${now.getFullYear()}`;
  const validStr = `${pad2(validUntil.getDate())}/${pad2(validUntil.getMonth() + 1)}/${validUntil.getFullYear()}`;
  const shopName = String(state.settings.shop_name || "STATION M").toUpperCase();
  const tvaRate = Number(state.settings.tva_rate || 20);
  const tvaFactor = 1 + tvaRate / 100;

  let modelsText = "";
  let interventionSub = "";
  let rowsHtml = "";
  let totalsHtml = "";
  let warrantyNotice = "";

  if (hasCart) {
    const sum = computeCartSummary();
    const totalTtc = sum.totalTtc;
    const totalHt = Math.round((totalTtc / tvaFactor) * 100) / 100;
    const tvaAmount = Math.round((totalTtc - totalHt) * 100) / 100;
    const models = [...new Set(state.cart.map((it) => String(it.device_model || "").trim().toUpperCase()).filter(Boolean))];
    modelsText = models.length ? models.join(" · ") : "Smartphone";
    interventionSub = `${sum.count} intervention${sum.count > 1 ? "s" : ""} · Main-d'œuvre et pose comprises`;

    rowsHtml = state.cart
      .map((it) => {
        const orig = isOriginalQualityTier(it);
        const wBadge = orig
          ? '<span class="pq-warranty-badge is-included">Incluse (origine)</span>'
          : '<span class="pq-warranty-badge is-excluded">Non incluse</span>';
        return `
          <tr>
            <td>
              <div class="pq-item-title">${esc(it.part_label)}${it.device_model ? ` — ${esc(String(it.device_model).toUpperCase())}` : ""}</div>
              <div class="pq-item-sub">Pose et main-d'œuvre atelier comprises</div>
            </td>
            <td>${esc(it.quality_label)}</td>
            <td>${wBadge}</td>
            <td class="pq-price-cell">${fmtEurExact(it.client_price_ttc)}</td>
          </tr>
        `;
      })
      .join("");

    totalsHtml = `
      <div class="pq-totals-wrap">
        <div class="pq-totals-box">
          ${sum.totalDiscount > 0 ? `<div class="pq-total-row"><span>Sous-total TTC</span><span>${fmtEurExact(sum.subtotalTtc)}</span></div>` : ""}
          ${sum.bundleDiscount > 0 ? `<div class="pq-total-row is-discount"><span>Remise pack multi-pièces</span><span>−${fmtEurExact(sum.bundleDiscount)}</span></div>` : ""}
          ${sum.manualDiscount > 0 ? `<div class="pq-total-row is-discount"><span>Remise commerciale</span><span>−${fmtEurExact(sum.manualDiscount)}</span></div>` : ""}
          <div class="pq-total-row"><span>Total HT</span><span>${fmtEurExact(totalHt)}</span></div>
          <div class="pq-total-row"><span>TVA (${tvaRate} %)</span><span>${fmtEurExact(tvaAmount)}</span></div>
          <div class="pq-grand-total"><span>TOTAL NET À PAYER TTC</span><span>${fmtEurExact(totalTtc)}</span></div>
        </div>
      </div>
    `;
    warrantyNotice = buildWarrantyNoticeText(state.cart);
  } else {
    modelsText = String(state.currentDeviceModel || "Smartphone").toUpperCase();
    interventionSub = `${state.currentPartLabel || "Réparation"} · Comparatif gammes (pose comprise)`;
    const minTtc = Math.min(...quotable.map((t) => Number(t.client_price_ttc || 0)));

    rowsHtml = quotable
      .map((t) => {
        const orig = isOriginalQualityTier(t);
        const wBadge = orig
          ? '<span class="pq-warranty-badge is-included">Incluse (origine)</span>'
          : '<span class="pq-warranty-badge is-excluded">Non incluse</span>';
        return `
          <tr>
            <td>
              <div class="pq-item-title">${esc(state.currentPartLabel || "Réparation")} — ${esc(modelsText)}</div>
              <div class="pq-item-sub">Pose et main-d'œuvre atelier comprises</div>
            </td>
            <td>${esc(t.short_label || t.label)}</td>
            <td>${wBadge}</td>
            <td class="pq-price-cell">${fmtEurExact(t.client_price_ttc)}</td>
          </tr>
        `;
      })
      .join("");

    totalsHtml = `
      <div class="pq-totals-wrap">
        <div class="pq-totals-box">
          <div class="pq-total-row"><span>Validité du devis</span><span>7 jours</span></div>
          <div class="pq-total-row"><span>TVA incluse</span><span>${tvaRate} %</span></div>
          <div class="pq-grand-total"><span>À PARTIR DE TTC</span><span>${fmtEurExact(minTtc)}</span></div>
        </div>
      </div>
    `;
    warrantyNotice =
      "Tarif indicatif TTC valable 7 jours — Garantie atelier Station M applicable uniquement en cas de remplacement par une pièce d'origine.";
  }

  sheet.innerHTML = `
    <div class="pq-top">
      <div class="pq-header">
        <div class="pq-brand">
          <svg class="pq-logo" viewBox="0 0 200 200" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
            <rect width="200" height="200" rx="52" fill="#0E2C63" />
            <path d="M48 134V62H68L100 105L132 62H152V134H132V92L100 132L68 92V134H48Z" fill="#FFFFFF" />
            <rect x="48" y="148" width="104" height="10" rx="5" fill="#F0B43C" />
          </svg>
          <div>
            <div class="pq-shop-name">${esc(shopName)}</div>
            <div class="pq-shop-sub">MOBILE &amp; TECHNOLOGIE</div>
            <div class="pq-shop-addr">
              47 Rue du Maréchal Foch, 78250 Meulan-en-Yvelines<br />
              Tél. 01 86 10 14 83 · contact@station-m.net · Lun–Dim 9h–21h
            </div>
          </div>
        </div>
        <div class="pq-doc-meta">
          <div class="pq-doc-title">DEVIS DE RÉPARATION</div>
          <div class="pq-meta-row">N° Devis : <strong>${esc(quoteNum)}</strong></div>
          <div class="pq-meta-row">Date : <strong>${esc(dateStr)}</strong></div>
          <div class="pq-meta-row">Valable jusqu'au : <strong>${esc(validStr)}</strong></div>
        </div>
      </div>

      <hr class="pq-divider" />

      <div class="pq-info-grid">
        <div class="pq-info-box">
          <div class="pq-box-label">Appareil(s) concerné(s)</div>
          <div class="pq-model-value">${esc(modelsText)}</div>
          <div class="pq-box-sub">${esc(interventionSub)}</div>
        </div>
        <div class="pq-info-box">
          <div class="pq-box-label">Client</div>
          <div class="pq-client-line">Nom / Prénom : ${state.cartClientName ? `<strong>${esc(state.cartClientName)}</strong>` : ""}</div>
          <div class="pq-client-line">Téléphone : ${state.cartClientPhone ? `<strong>${esc(state.cartClientPhone)}</strong>` : ""}</div>
        </div>
      </div>

      <table class="pq-table">
        <thead>
          <tr>
            <th>Prestation / Désignation</th>
            <th>Qualité de pièce</th>
            <th>Garantie atelier</th>
            <th>Montant TTC</th>
          </tr>
        </thead>
        <tbody>
          ${rowsHtml}
        </tbody>
      </table>

      ${totalsHtml}
    </div>

    <div class="pq-bottom">
      <div class="pq-conditions">
        <strong>Garantie atelier Station M : uniquement applicable en cas de remplacement par une pièce d'origine (Service Pack / Origine constructeur).</strong>
        <br />
        ${esc(warrantyNotice)}
        ${state.cartNote && state.cartNote.trim() ? `<br /><strong>Note atelier :</strong> ${esc(state.cartNote.trim())}` : ""}
        <br />
        <em>Sous réserve de disponibilité pièce et de diagnostic complet à l'ouverture de l'appareil. Hors casse, choc ou oxydation ultérieure. Merci de sauvegarder vos données avant toute intervention.</em>
      </div>

      <div class="pq-signatures">
        <div class="pq-sig-box">
          <div class="pq-sig-label">Cachet Atelier ${esc(shopName)}</div>
          <div class="pq-sig-hint">Établi le ${esc(dateStr)}</div>
        </div>
        <div class="pq-sig-box">
          <div class="pq-sig-label">Signature client</div>
          <div class="pq-sig-hint">Mention « Bon pour accord »</div>
        </div>
      </div>

      <div class="pq-footer">
        ${esc(shopName)} · 47 Rue du Maréchal Foch, 78250 Meulan-en-Yvelines · Tél. 01 86 10 14 83 · contact@station-m.net · Tarifs TTC pose comprise
      </div>
    </div>
  `;
}

function printCartQuote() {
  if (!state.cart.length && !state.currentTiers.some(canQuote)) return;
  renderPrintQuoteSheet();
  window.print();
}

/* ── HD Smartphone Visual Column (Front + Back Stacked + Enriched Specs) ────── */

function findCatalogModelInfo(modelName) {
  const catalog = window.STATION_M_MODELS || [];
  const normTarget = normMatch(modelName);
  if (!normTarget) return null;
  for (const item of catalog) {
    const nm = normMatch(item.model);
    const full = normMatch(`${item.brand} ${item.model}`);
    if (nm === normTarget || full === normTarget) return item;
  }
  for (const item of catalog) {
    const full = normMatch(`${item.brand} ${item.model}`);
    if (full.includes(normTarget) || normTarget.includes(normMatch(item.model))) return item;
  }
  return null;
}

function renderDeviceSpecs(specs) {
  const el = $("#visualSpecsCard");
  if (!el) return;
  if (!specs || (!specs.screen && !specs.port && !specs.dimensions && !(specs.quick_cues || []).length)) {
    el.style.display = "none";
    el.innerHTML = "";
    return;
  }

  const portCls = String(specs.port || "").toLowerCase().includes("lightning")
    ? "port-lightning"
    : "port-usbc";

  const cells = [];
  if (specs.screen) {
    cells.push(`
      <div class="vspec-item">
        <span class="vspec-k">Écran</span>
        <span class="vspec-v">${esc(specs.screen)}</span>
      </div>
    `);
  }
  if (specs.port) {
    cells.push(`
      <div class="vspec-item">
        <span class="vspec-k">Connecteur</span>
        <span class="vspec-v ${portCls}">${esc(specs.port)}${specs.year ? ` · ${esc(specs.year)}` : ""}</span>
      </div>
    `);
  }
  if (specs.dimensions) {
    cells.push(`
      <div class="vspec-item full">
        <span class="vspec-k">Dimensions (H × L × Ép)</span>
        <span class="vspec-v mono">${esc(specs.dimensions)}</span>
      </div>
    `);
  }

  const cues = Array.isArray(specs.quick_cues) ? specs.quick_cues : [];
  const cuesHtml = cues.length
    ? `<ul class="visual-cues-list">${cues.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>`
    : "";

  el.style.display = "flex";
  el.innerHTML = `
    ${cells.length ? `<div class="visual-specs-grid">${cells.join("")}</div>` : ""}
    ${cuesHtml}
  `;
}

async function loadDeviceVisual(deviceModel, forceRefresh = false) {
  const model = (deviceModel || "").trim();
  const ws = $("#resultsWorkspace");
  const aside = $("#deviceVisualAside");
  const stack = $("#visualFacesStack");
  if (!model || !ws || !aside || !stack) return;

  ws.classList.add("has-visual");
  ws.classList.toggle("visual-hidden", Boolean(state.visualAsideHidden));
  aside.style.display = "flex";
  const visBtn = $("#toggleVisualAsideBtn");
  if (visBtn) {
    visBtn.style.display = "inline-flex";
    visBtn.textContent = state.visualAsideHidden ? "Afficher photo" : "Masquer photo";
    visBtn.setAttribute("aria-expanded", String(!state.visualAsideHidden));
  }

  const catalogHit = findCatalogModelInfo(model);
  const niceTitle = catalogHit
    ? `${catalogHit.brand} ${catalogHit.model}`.replace(/^Apple iPhone/i, "iPhone").replace(/^Samsung Samsung/i, "Samsung")
    : model.toUpperCase();
  $("#visualModelTitle").textContent = niceTitle;

  const aliasesEl = $("#visualModelAliases");
  const codes = (catalogHit?.aliases || []).filter((a) => /^[A-Z0-9-]{4,}$/i.test(a.trim()));
  if (codes.length) {
    aliasesEl.style.display = "flex";
    aliasesEl.innerHTML = codes
      .slice(0, 4)
      .map((c) => `<span class="visual-alias-chip" title="Code modèle constructeur">${esc(c.toUpperCase())}</span>`)
      .join("");
  } else {
    aliasesEl.style.display = "none";
    aliasesEl.innerHTML = "";
  }

  renderDeviceSpecs(null);
  $("#visualSourceTag").textContent = "Chargement HD…";
  stack.innerHTML = `
    <div class="visual-skeleton" aria-label="Chargement Face Avant"></div>
    <div class="visual-skeleton" aria-label="Chargement Face Arrière"></div>
  `;

  // Jeton de requête dédié : seule la DERNIÈRE demande de visuel peut écrire dans le panneau.
  // (Avant : comparaison avec state.currentDeviceModel, non mis à jour par "Tout chiffrer"/USB
  //  → réponse jetée comme obsolète et squelette "Chargement HD…" bloqué à l'infini.)
  const reqId = (state.visualReqSeq = (state.visualReqSeq || 0) + 1);
  state.visualModel = model;
  if (state.visualAbort) {
    try { state.visualAbort.abort(); } catch { /* noop */ }
  }
  const ctrl = new AbortController();
  state.visualAbort = ctrl;
  const timer = setTimeout(() => ctrl.abort(), 15000);

  try {
    const res = await fetch(
      `/api/device-visual?model=${encodeURIComponent(model)}&refresh=${forceRefresh ? "1" : "0"}`,
      { signal: ctrl.signal, cache: "no-store" }
    );
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    if (reqId !== state.visualReqSeq) return; // une demande plus récente a pris la main
    state.currentVisual = { ...data, niceTitle };
    renderDeviceVisual(state.currentVisual);
  } catch {
    if (reqId !== state.visualReqSeq) return;
    state.currentVisual = { found: false, niceTitle, front_url: "", back_url: "", specs: null };
    renderDeviceVisual(state.currentVisual);
  } finally {
    clearTimeout(timer);
    if (state.visualAbort === ctrl) state.visualAbort = null;
  }
}

function renderDeviceVisual(data, bustCache = false) {
  renderDeviceSpecs(data.specs || null);
  const stack = $("#visualFacesStack");
  const sourceEl = $("#visualSourceTag");
  if (!stack) return;

  const q = bustCache ? `?t=${Date.now()}` : "";
  const frontUrl = data.front_url ? `${data.front_url}${q}` : "";
  const backUrl = data.back_url ? `${data.back_url}${q}` : "";

  if (!data.found || (!frontUrl && !backUrl)) {
    sourceEl.textContent = "Aucune photo auto";
    stack.innerHTML = `
      <div class="visual-empty-box">
        Photo HD non trouvée automatiquement pour <strong>${esc(data.niceTitle || state.visualModel || state.currentDeviceModel)}</strong>.<br />
        Utilisez <strong>+ Avant</strong> / <strong>+ Arrière</strong> ci-dessous pour enregistrer une photo locale définitive.
      </div>
    `;
    return;
  }

  sourceEl.textContent = data.cached
    ? `${data.source || "Studio HD"} · Cache local`
    : data.source || "Studio HD";

  const cards = [];
  if (frontUrl) {
    const frontLabel = !backUrl && data.combined ? "FACE AVANT & ARRIÈRE" : "FACE AVANT";
    cards.push(`
      <div class="visual-face-card" data-zoom-side="front" role="button" tabindex="0" title="Cliquer pour agrandir en plein écran HD">
        <div class="visual-face-bar">
          <span class="visual-face-label">${frontLabel}</span>
          <span class="visual-zoom-hint">Agrandir ⤢</span>
        </div>
        <img src="${esc(frontUrl)}" alt="${esc(data.niceTitle || "")} — ${frontLabel}" class="visual-face-img ${!backUrl ? "tall" : ""}" loading="eager" />
      </div>
    `);
  }
  if (backUrl) {
    cards.push(`
      <div class="visual-face-card" data-zoom-side="back" role="button" tabindex="0" title="Cliquer pour agrandir en plein écran HD">
        <div class="visual-face-bar">
          <span class="visual-face-label">FACE ARRIÈRE</span>
          <span class="visual-zoom-hint">Agrandir ⤢</span>
        </div>
        <img src="${esc(backUrl)}" alt="${esc(data.niceTitle || "")} — Face arrière" class="visual-face-img" loading="eager" />
      </div>
    `);
  }

  stack.innerHTML = cards.join("");

  stack.querySelectorAll("[data-zoom-side]").forEach((card) => {
    const open = () => openPhotoLightbox(card.dataset.zoomSide);
    card.addEventListener("click", open);
    card.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        open();
      }
    });
  });
}

function openPhotoLightbox(side = "front") {
  const v = state.currentVisual;
  if (!v || !v.found) return;

  const hasBoth = Boolean(v.front_url && v.back_url);
  const chosenSide = side === "back" && v.back_url ? "back" : "front";
  const imgUrl = chosenSide === "back" ? v.back_url : v.front_url || v.back_url;
  if (!imgUrl) return;

  $("#lightboxTitle").textContent = v.niceTitle || (state.visualModel || state.currentDeviceModel).toUpperCase();
  $("#lightboxSideLabel").textContent =
    chosenSide === "back"
      ? "FACE ARRIÈRE"
      : !hasBoth && v.combined
      ? "FACE AVANT & ARRIÈRE"
      : "FACE AVANT";
  $("#lightboxImg").src = imgUrl;

  const switcher = $("#lightboxSideSwitcher");
  if (switcher) {
    switcher.style.display = hasBoth ? "inline-flex" : "none";
    switcher.querySelectorAll("[data-lb-side]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.lbSide === chosenSide);
    });
  }

  $("#photoLightboxBackdrop").classList.add("open");
}

function handleVisualFileSelected(file) {
  const visualModel = state.visualModel || state.currentDeviceModel;
  if (!file || !visualModel) return;
  const side = state.pendingUploadSide || "front";
  const reader = new FileReader();
  reader.onload = async () => {
    try {
      const dataUrl = String(reader.result || "");
      const saved = await api("/api/device-visual/upload", {
        method: "POST",
        body: JSON.stringify({
          model: visualModel,
          side,
          image_data_url: dataUrl,
        }),
      });
      state.currentVisual = {
        ...saved,
        niceTitle: state.currentVisual?.niceTitle || visualModel.toUpperCase(),
      };
      renderDeviceVisual(state.currentVisual, true);
      toast(`Photo ${side === "back" ? "face arrière" : "face avant"} enregistrée en local`, "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  };
  reader.readAsDataURL(file);
}

/* ── Indexed Price History Evolution Chart (Native SVG · 1M / 3M / 1An) ─────── */

const TIER_CHART_COLORS = {
  premier_prix: "#0E2C63",
  oled_compatible: "#0F7A52",
  original_recond: "#D97706",
  original: "#2563EB",
  compatible: "#0E2C63",
  sans_message: "#0F7A52",
};

const FALLBACK_CHART_PALETTE = ["#0E2C63", "#0F7A52", "#D97706", "#2563EB", "#7C3AED", "#DC2626"];

function colorForSeries(qualityTier, idx) {
  return TIER_CHART_COLORS[qualityTier] || FALLBACK_CHART_PALETTE[idx % FALLBACK_CHART_PALETTE.length];
}

function setHistoryChartOpen(open) {
  state.historyChartOpen = Boolean(open);
  const panel = $("#priceHistoryPanel");
  const btn = $("#toggleHistoryChartBtn");
  if (panel) {
    panel.classList.toggle("is-collapsed", !state.historyChartOpen);
    panel.style.display = state.historyChartOpen ? "flex" : "none";
  }
  if (btn) {
    btn.setAttribute("aria-expanded", String(state.historyChartOpen));
    btn.classList.toggle("btn-primary", state.historyChartOpen);
  }
  if (state.historyChartOpen && state.lastHistoryData) {
    renderPriceHistoryChart(state.lastHistoryData);
  }
}

async function loadPriceHistory(queryKey) {
  const key = (queryKey || state.currentQueryKey || "").trim();
  const panel = $("#priceHistoryPanel");
  const toggleBtn = $("#toggleHistoryChartBtn");
  if (!key || !panel) return;

  try {
    const data = await api(
      `/api/price-history?query_key=${encodeURIComponent(key)}&range=${encodeURIComponent(state.historyRange)}`
    );
    if (state.currentQueryKey && key !== state.currentQueryKey) return;
    state.lastHistoryData = data;
    renderPriceHistoryChart(data);
  } catch {
    panel.classList.add("is-collapsed");
    panel.style.display = "none";
    if (toggleBtn) toggleBtn.style.display = "none";
  }
}

function renderPriceHistoryChart(data) {
  const panel = $("#priceHistoryPanel");
  const summaryEl = $("#priceHistorySummary");
  const mount = $("#priceChartMount");
  const toggleBtn = $("#toggleHistoryChartBtn");
  if (!panel || !summaryEl || !mount) return;

  if (!data || !data.series || data.series.length === 0) {
    panel.classList.add("is-collapsed");
    panel.style.display = "none";
    if (toggleBtn) toggleBtn.style.display = "none";
    return;
  }

  if (toggleBtn) {
    const ptsCount = Math.max(...data.series.map((s) => (s.points || []).length), 0);
    toggleBtn.style.display = "inline-flex";
    toggleBtn.textContent = ptsCount > 1 ? `Courbe prix (${ptsCount} j)` : "Courbe prix (1 relevé)";
    toggleBtn.setAttribute("aria-expanded", String(state.historyChartOpen));
  }

  panel.classList.toggle("is-collapsed", !state.historyChartOpen);
  panel.style.display = state.historyChartOpen ? "flex" : "none";
  if (!state.historyChartOpen) return;
  const isClient = state.historyMetric === "client";
  const metricName = isClient ? "Prix Client TTC" : "Prix Médian TTC";
  const rangeLabel = state.historyRange === "1M" ? "1 mois" : state.historyRange === "1Y" ? "1 an" : "3 mois";
  $("#priceHistoryTitle").textContent = `Évolution ${metricName} (${rangeLabel})`;

  // Sync segmented buttons
  $$("[data-history-range]").forEach((b) =>
    b.classList.toggle("active", b.dataset.historyRange === state.historyRange)
  );
  $$("[data-history-metric]").forEach((b) =>
    b.classList.toggle("active", b.dataset.historyMetric === state.historyMetric)
  );

  // Render summary pills per quality tier
  summaryEl.innerHTML = data.series
    .map((s, idx) => {
      const color = colorForSeries(s.quality_tier, idx);
      const latest = isClient ? s.latest_client : s.latest_ttc;
      const delta = isClient ? s.delta_client : s.delta_ttc;
      const deltaPct = isClient ? s.delta_client_pct : s.delta_ttc_pct;
      const dir = delta < -0.01 ? "down" : delta > 0.01 ? "up" : "flat";
      const sign = delta > 0 ? "+" : "";
      const deltaTxt =
        s.points.length <= 1
          ? "1er relevé"
          : `${sign}${fmtEurExact(delta)} (${sign}${Number(deltaPct).toFixed(1).replace(".", ",")} %)`;
      return `
        <div class="ph-series-pill">
          <span class="ph-swatch" style="background:${color};"></span>
          <strong>${esc(s.label)}</strong>
          <span class="mono">${isClient ? fmtEur(latest) : fmtEurExact(latest)}</span>
          <span class="ph-delta ${dir}">${esc(deltaTxt)}</span>
        </div>
      `;
    })
    .join("");

  // Collect all unique sorted days across series
  const allDaysSet = new Set();
  let minVal = Infinity;
  let maxVal = -Infinity;
  for (const s of data.series) {
    for (const pt of s.points) {
      allDaysSet.add(pt.day);
      const v = isClient ? pt.client_price_ttc : pt.median_ttc;
      if (v < minVal) minVal = v;
      if (v > maxVal) maxVal = v;
    }
  }
  const allDays = Array.from(allDaysSet).sort();
  if (!allDays.length) {
    mount.innerHTML = "";
    return;
  }

  // Pad Y domain cleanly
  if (minVal === maxVal) {
    const pad = Math.max(5, Math.round(minVal * 0.15));
    minVal = Math.max(0, minVal - pad);
    maxVal = maxVal + pad;
  } else {
    const span = maxVal - minVal;
    minVal = Math.max(0, Math.floor((minVal - span * 0.12) * 2) / 2);
    maxVal = Math.ceil((maxVal + span * 0.12) * 2) / 2;
  }

  const W = 760;
  const H = 185;
  const padL = 58;
  const padR = 22;
  const padT = 18;
  const padB = 34;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const dayToX = (day) => {
    if (allDays.length === 1) return padL + plotW / 2;
    const idx = allDays.indexOf(day);
    return padL + (idx / (allDays.length - 1)) * plotW;
  };
  const valToY = (v) => padT + (1 - (v - minVal) / Math.max(0.01, maxVal - minVal)) * plotH;

  // Horizontal Y gridlines (5 steps)
  const yTicks = 4;
  let gridSvg = "";
  for (let i = 0; i <= yTicks; i++) {
    const frac = i / yTicks;
    const val = minVal + (maxVal - minVal) * (1 - frac);
    const y = (padT + frac * plotH).toFixed(1);
    const labelVal = val >= 100 ? `${Math.round(val)} €` : `${val.toFixed(0)} €`;
    gridSvg += `
      <line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="#D8DFEE" stroke-dasharray="${i === yTicks ? "" : "4 4"}" stroke-width="1" />
      <text x="${padL - 8}" y="${Number(y) + 4}" text-anchor="end" fill="#5A6B89" font-family="Space Mono, monospace" font-size="11">${labelVal}</text>
    `;
  }

  // X-axis date ticks (up to 6 evenly spaced labels)
  const includeYear = state.historyRange === "1Y";
  const maxXTicks = Math.min(6, allDays.length);
  const xTickIndices = new Set();
  if (allDays.length === 1) {
    xTickIndices.add(0);
  } else {
    for (let i = 0; i < maxXTicks; i++) {
      xTickIndices.add(Math.round((i / (maxXTicks - 1)) * (allDays.length - 1)));
    }
  }
  let xLabelsSvg = "";
  for (const idx of xTickIndices) {
    const day = allDays[idx];
    const x = dayToX(day).toFixed(1);
    xLabelsSvg += `
      <text x="${x}" y="${H - 10}" text-anchor="middle" fill="#5A6B89" font-family="Space Mono, monospace" font-size="10.5">${esc(formatDayFr(day, includeYear))}</text>
    `;
  }

  // Series lines & interactive points
  let pathsSvg = "";
  let dotsSvg = "";
  const pointLookup = [];

  data.series.forEach((s, sIdx) => {
    const color = colorForSeries(s.quality_tier, sIdx);
    const coords = s.points.map((pt) => {
      const val = isClient ? pt.client_price_ttc : pt.median_ttc;
      return {
        x: dayToX(pt.day),
        y: valToY(val),
        val,
        pt,
        label: s.label,
        color,
      };
    });

    if (coords.length >= 2) {
      const dStr = coords
        .map((c, i) => `${i === 0 ? "M" : "L"}${c.x.toFixed(1)},${c.y.toFixed(1)}`)
        .join(" ");
      pathsSvg += `<path d="${dStr}" fill="none" stroke="${color}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" />`;
    }

    coords.forEach((c) => {
      const pIdx = pointLookup.length;
      pointLookup.push(c);
      const r = coords.length === 1 ? 6 : 4.2;
      dotsSvg += `
        <circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="${r}" fill="#FFFFFF" stroke="${color}" stroke-width="2.6" class="ph-dot" data-pt-idx="${pIdx}" style="cursor:pointer;" />
      `;
    });
  });

  const singleDayNote =
    allDays.length === 1
      ? `<p class="ph-note">1er relevé indexé pour cette pièce (${esc(formatDayFr(allDays[0]))}). La courbe d'évolution se tracera automatiquement au fil des prochains jours de recherche.</p>`
      : "";

  mount.innerHTML = `
    <div class="ph-svg-wrap">
      <svg class="ph-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Graphique d'évolution des prix">
        ${gridSvg}
        ${xLabelsSvg}
        ${pathsSvg}
        ${dotsSvg}
      </svg>
      <div class="ph-tooltip" id="phTooltip"></div>
    </div>
    ${singleDayNote}
  `;

  const wrap = mount.querySelector(".ph-svg-wrap");
  const tooltip = mount.querySelector("#phTooltip");

  mount.querySelectorAll(".ph-dot").forEach((dot) => {
    const show = () => {
      const info = pointLookup[Number(dot.dataset.ptIdx)];
      if (!info || !tooltip || !wrap) return;
      const p = info.pt;
      tooltip.innerHTML = `
        <div><strong>${esc(info.label)}</strong> · ${esc(formatDayFr(p.day))}</div>
        <div>Médian TTC : <span class="mono">${fmtEurExact(p.median_ttc)}</span> <span style="opacity:0.75;">(${fmtEurExact(p.min_ttc)}–${fmtEurExact(p.max_ttc)})</span></div>
        <div>Prix Client TTC : <span class="mono"><strong>${fmtEur(p.client_price_ttc)}</strong></span></div>
        <div style="opacity:0.8;">${p.supplier_count} fourn. · ${p.offer_count} offre${p.offer_count > 1 ? "s" : ""}</div>
      `;
      tooltip.style.display = "block";
      const wrapRect = wrap.getBoundingClientRect();
      const dotRect = dot.getBoundingClientRect();
      const left = Math.min(
        Math.max(8, dotRect.left - wrapRect.left - 80),
        Math.max(8, wrapRect.width - 195)
      );
      const top = Math.max(6, dotRect.top - wrapRect.top - 86);
      tooltip.style.left = `${left}px`;
      tooltip.style.top = `${top}px`;
    };
    const hide = () => {
      if (tooltip) tooltip.style.display = "none";
    };
    dot.addEventListener("mouseenter", show);
    dot.addEventListener("focus", show);
    dot.addEventListener("mouseleave", hide);
    dot.addEventListener("blur", hide);
  });
}

/* ── Suppliers Management ───────────────────────────────────────────────────── */

async function loadSuppliers() {
  try {
    state.suppliers = await api("/api/suppliers");
    renderSessionsBar();
    renderSuppliers();
    if (state.modalSupplier) {
      const fresh = state.suppliers.find((s) => s.id === state.modalSupplier.id);
      if (fresh) {
        state.modalSupplier = fresh;
        updateSessionControls(fresh);
      }
    }
  } catch (err) {
    toast(err.message, "err");
  }
}

function isSupplierActive(s) {
  return s.session_state === "active";
}

function isSupplierUnverified(s) {
  return ["unverified", "paused"].includes(s.session_state);
}

function formatSessionStatusLabel(s) {
  if (!s.enabled) return "Désactivé";
  if (s.session_state === "active") {
    return !s.requires_auth ? "Prix publics vérifiés" : "Session vérifiée";
  }
  if (s.session_state === "paused") {
    const until = new Date(s.pause_until * 1000).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" });
    return `En pause jusqu’au ${until}`;
  }
  if (s.session_state === "unverified") {
    return s.last_status === "session_error" ? "Vérification indisponible" : "À vérifier";
  }
  if (s.session_state === "expired") {
    return "Session expirée";
  }
  if (s.catalog_count > 0) return "Catalogue CSV";
  return "Non connecté";
}

function formatSessionTooltip(s) {
  const parts = [];
  if (s.last_message) parts.push(s.last_message);
  if (s.last_checked_at) parts.push(`Vérifié ${relativeTimeFr(s.last_checked_at)}`);
  if (!parts.length) {
    parts.push(
      s.session_state === "active"
        ? "Actif — cliquer pour gérer ou tester"
        : `Cliquer pour connecter ou tester ${s.name}`
    );
  }
  return parts.join(" · ");
}

function renderSessionsBar() {
  const chipsEl = $("#sessionsQuickChips");
  const summaryEl = $("#sessionsSummaryPill");
  if (!chipsEl || !summaryEl) return;

  const allSups = state.suppliers;
  const enabled = allSups.filter((s) => s.enabled);
  const disabledCount = allSups.length - enabled.length;
  const activeCount = enabled.filter((s) => isSupplierActive(s)).length;
  const unverifiedCount = enabled.filter((s) => isSupplierUnverified(s)).length;

  summaryEl.className =
    activeCount === enabled.length && enabled.length > 0
      ? "pill pill-green"
      : activeCount > 0 || unverifiedCount > 0
      ? "pill pill-amber"
      : "pill pill-red";
  summaryEl.textContent = unverifiedCount > 0
    ? `${activeCount}/${enabled.length} vérifié${activeCount > 1 ? "s" : ""} · ${unverifiedCount} en attente`
    : `${activeCount}/${enabled.length} vérifié${activeCount > 1 ? "s" : ""}`;

  const topDot = $("#sessionsTopDot");
  const topText = $("#sessionsTopText");
  if (topDot) {
    topDot.className =
      activeCount === enabled.length && enabled.length > 0
        ? "session-dot green"
        : activeCount > 0 || unverifiedCount > 0
        ? "session-dot amber"
        : "session-dot red";
  }
  if (topText) {
    topText.textContent =
      unverifiedCount > 0
        ? `${activeCount}/${enabled.length} · en attente`
        : `${activeCount}/${enabled.length} vérifiés`;
  }

  const enabledChipsHtml = enabled
    .map((s) => {
      const active = isSupplierActive(s);
      const unverified = isSupplierUnverified(s);
      const chipCls = active
        ? "is-active"
        : unverified
        ? "is-unverified"
        : "is-inactive";
      const dotCls = active ? "green" : unverified ? "amber" : "red";
      const statusText = formatSessionStatusLabel(s);
      const actionText = s.session_state === "paused" ? "Détails" : active ? "Gérer" : unverified ? "Tester" : "Connecter →";
      const tip = formatSessionTooltip(s);
      return `
        <button type="button" class="session-chip ${chipCls}" data-quick-connect="${esc(s.id)}" title="${esc(tip)}">
          <div class="session-tile-top">
            <span class="session-dot ${dotCls}"></span>
            <span class="session-tile-name">${esc(s.name)}</span>
          </div>
          <div class="session-tile-bottom">
            <span>${esc(statusText)}</span>
            <span class="session-chip-cta">${esc(actionText)}</span>
          </div>
        </button>
      `;
    })
    .join("");

  const disabledTileHtml =
    disabledCount > 0
      ? `
        <button type="button" class="session-chip is-disabled-summary" id="openDisabledSuppliersBtn" title="Ouvrir l'onglet Fournisseurs pour créer un compte et activer les grossistes en attente">
          <div class="session-tile-top">
            <span class="session-dot neutral"></span>
            <span class="session-tile-name">+ ${disabledCount} désactivé${disabledCount > 1 ? "s" : ""}</span>
          </div>
          <div class="session-tile-bottom">
            <span>Grossistes en attente</span>
            <span class="session-chip-cta">Gérer →</span>
          </div>
        </button>
      `
      : "";

  chipsEl.innerHTML = enabledChipsHtml + disabledTileHtml;

  $$("[data-quick-connect]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sup = state.suppliers.find((x) => x.id === btn.dataset.quickConnect);
      if (sup) openSessionModal(sup);
    });
  });

  const disabledBtn = $("#openDisabledSuppliersBtn");
  if (disabledBtn) {
    disabledBtn.addEventListener("click", () => {
      switchTab("suppliers");
    });
  }
}

let _sessionsCheckInFlight = false;

async function checkAllSessions({ quiet = false } = {}) {
  if (_sessionsCheckInFlight) return;
  _sessionsCheckInFlight = true;
  const btns = [$("#checkAllSessionsBtn"), $("#checkAllSessionsBtn2")].filter(Boolean);
  btns.forEach((b) => {
    b.disabled = true;
    b.textContent = "Vérification…";
  });
  try {
    const results = await api("/api/suppliers/check-sessions", { method: "POST" });
    await loadSuppliers();
    if (!quiet) {
      const okCount = results.filter((r) => r.active).length;
      toast(`Prix vérifiés pour ${okCount}/${results.length} fournisseur(s)`, okCount === results.length ? "ok" : "");
    }
  } catch (err) {
    if (!quiet) toast(err.message, "err");
  } finally {
    _sessionsCheckInFlight = false;
    btns.forEach((b) => {
      b.disabled = false;
      b.textContent = b.id === "checkAllSessionsBtn2" ? "Vérifier toutes les sessions" : "Vérifier les sessions";
    });
  }
}

function renderSuppliers() {
  const grid = $("#suppliersGrid");
  if (!grid) return;
  const sortedSuppliers = [...state.suppliers].sort((a, b) => {
    if (Boolean(a.enabled) !== Boolean(b.enabled)) {
      return a.enabled ? -1 : 1;
    }
    return (a.priority ?? 999) - (b.priority ?? 999);
  });
  {
    const sum = $("#suppliersSummary");
    if (sum) {
      const on = state.suppliers.filter((s) => s.enabled);
      const ok = on.filter((s) => isSupplierActive(s)).length;
      const bad = on.filter((s) => ["expired", "disconnected"].includes(s.session_state)).length;
      const waiting = on.length - ok - bad;
      sum.innerHTML = `<strong class="sum-ok">${ok} prêt${ok > 1 ? "s" : ""}</strong>` +
        (bad ? ` · <strong class="sum-bad">${bad} à connecter</strong>` : "") +
        (waiting ? ` · ${waiting} en attente` : "") +
        ` · ${state.suppliers.length - on.length} désactivé${state.suppliers.length - on.length > 1 ? "s" : ""}`;
    }
  }
  grid.innerHTML = sortedSuppliers
    .map((s) => {
      const active = isSupplierActive(s);
      const unverified = isSupplierUnverified(s);
      const disabled = !s.enabled;
      const dotCls = disabled ? "neutral" : active ? "green" : unverified ? "amber" : "red";
      const borderCol = disabled
        ? "var(--border)"
        : active
        ? "#6ee7b7"
        : unverified
        ? "#fcd34d"
        : "rgba(252,165,165,0.75)";
      const statusText = formatSessionStatusLabel(s);
      const pillCls = disabled ? "pill-neutral" : active ? "pill-green" : unverified ? "pill-amber" : "pill-red";
      const sessionPill = `<span class="pill ${pillCls}"><span class="session-dot ${dotCls}" style="width:7px;height:7px;box-shadow:none;"></span>${esc(statusText)}</span>`;
      const cardCls = disabled ? "supplier-card is-disabled-card" : "supplier-card";
      const loginHref = s.login_url || s.base_url;
      const accountLink = loginHref
        ? `<a class="btn btn-sm" href="${esc(loginHref)}" target="_blank" rel="noopener">Créer / Connexion ↗</a>`
        : "";

      const csvPill =
        s.catalog_count > 0
          ? `<span class="pill pill-accent">CSV (${s.catalog_count} réf.)</span>`
          : "";

      const latencyPill =
        s.last_latency_ms != null
          ? `<span class="pill pill-neutral mono">${s.last_latency_ms} ms</span>`
          : "";

      const diagLine = s.last_message
        ? `<div style="font-size:11.5px; color:${active ? "var(--green)" : "var(--red)"}; font-weight:600;">${esc(s.last_message)}${s.last_checked_at ? ` · ${esc(relativeTimeFr(s.last_checked_at))}` : ""}</div>`
        : "";

      return `
        <div class="${cardCls}" style="border-color:${borderCol};">
          <div class="supplier-card-top">
            <div style="display:flex; align-items:center; gap:9px;">
              <span class="session-dot ${dotCls}"></span>
              <div>
                <h3 class="supplier-card-title">${esc(s.name)}</h3>
                <a class="supplier-card-url" href="${esc(s.base_url)}" target="_blank" rel="noopener">${esc(s.base_url)}</a>
              </div>
            </div>
            <label class="switch" title="Activer / désactiver ce fournisseur">
              <input type="checkbox" ${s.enabled ? "checked" : ""} data-toggle-sup="${esc(s.id)}" />
              <span class="slider"></span>
            </label>
          </div>
          <div style="display:flex; gap:6px; flex-wrap:wrap; align-items:center;">
            ${sessionPill}
            ${csvPill}
            <span class="pill pill-neutral">${esc(s.platform.toUpperCase())}</span>
            <span class="pill pill-neutral">${esc(s.price_tax_type)}</span>
            ${latencyPill}
          </div>
          ${diagLine}
          <p class="supplier-card-notes">${esc(supplierNotes(s))}</p>
          <div class="supplier-card-actions">
            <button type="button" class="btn btn-sm ${active || disabled ? "" : "btn-primary"}" data-connect-sup="${esc(s.id)}">
              ${s.session_state === "paused" || !s.requires_auth || active ? "Gérer" : "Se connecter"}
            </button>
            ${accountLink}
            <button type="button" class="btn btn-sm" data-check-sup="${esc(s.id)}" ${s.session_state === "paused" ? "disabled" : ""}>Tester</button>
            <button type="button" class="btn btn-sm btn-danger" data-delete-sup="${esc(s.id)}">Supprimer</button>
          </div>
        </div>
      `;
    })
    .join("");

  $$("[data-toggle-sup]").forEach((cb) => {
    cb.addEventListener("change", async () => {
      try {
        await api(`/api/suppliers/${cb.dataset.toggleSup}`, {
          method: "PATCH",
          body: JSON.stringify({ enabled: cb.checked }),
        });
        toast(cb.checked ? "Fournisseur activé" : "Fournisseur désactivé", "ok");
        loadSuppliers();
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });

  $$("[data-connect-sup]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sup = state.suppliers.find((s) => s.id === btn.dataset.connectSup);
      if (sup) openSessionModal(sup);
    });
  });

  $$("[data-check-sup]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.checkSup;
      btn.disabled = true;
      btn.textContent = "Test…";
      try {
        const res = await api(`/api/suppliers/${id}/check-session`, { method: "POST" });
        toast(`${res.supplier_name} : ${res.message}`, res.active ? "ok" : "err");
        await loadSuppliers();
      } catch (err) {
        toast(err.message, "err");
      } finally {
        btn.disabled = false;
        btn.textContent = "Tester";
      }
    });
  });

  $$("[data-delete-sup]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm("Supprimer ce fournisseur de la liste ?")) return;
      try {
        await api(`/api/suppliers/${btn.dataset.deleteSup}`, { method: "DELETE" });
        toast("Fournisseur supprimé", "ok");
        loadSuppliers();
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });
}

const pendingSessionActions = new Map();

function updateSessionControls(sup) {
  const active = isSupplierActive(sup);
  const pill = $("#modalSessionStatusPill");
  const color = active ? "green" : isSupplierUnverified(sup) ? "amber" : "red";
  pill.className = `pill pill-${color}`;
  pill.textContent = formatSessionStatusLabel(sup);
  const pending = pendingSessionActions.get(sup.id);
  const busy = Boolean(pending);
  const paused = sup.session_state === "paused";
  $("#launchBrowserLoginBtn").disabled = busy || paused;
  $("#saveCookieSessionBtn").disabled = paused || (busy && pending.endpoint !== "browser-login");
  $("#disconnectSessionBtn").style.display = sup.has_session ? "inline-flex" : "none";
  $("#testSingleSessionBtn").disabled = busy || paused || Boolean(sup.requires_auth && !sup.has_session);
  $("#launchBrowserLoginBtn").textContent = sup.requires_auth ? "Ouvrir Chrome et me connecter" : "Connecter un compte facultatif";
}

function openSessionModal(sup) {
  state.modalSupplier = sup;
  $("#sessionModalTitle").textContent = sup.name;
  updateSessionControls(sup);
  $("#sessionFeedback").textContent = pendingSessionActions.get(sup.id)?.progress || (sup.session_state === "paused"
    ? formatSessionStatusLabel(sup) : sup.last_message || (sup.requires_auth ? "" : "Ce fournisseur affiche ses prix publiquement."));
  $("#cookieHeaderInput").value = "";
  $("#csvTextInput").value = "";
  switchModalPane("login");
  $("#sessionModalBackdrop").classList.add("open");
}

async function runSessionAction(endpoint, progress, payload) {
  const sup = state.modalSupplier;
  if (!sup || sup.session_state === "paused") return;
  const pending = pendingSessionActions.get(sup.id);
  if (pending && !(pending.endpoint === "browser-login" && endpoint === "session")) return;
  const action = { endpoint, progress };
  pendingSessionActions.set(sup.id, action);
  updateSessionControls(sup);
  $("#sessionFeedback").textContent = progress;
  try {
    const res = await api(`/api/suppliers/${sup.id}/${endpoint}`, {
      method: "POST", ...(payload ? { body: JSON.stringify(payload) } : {}),
    });
    if (pendingSessionActions.get(sup.id) !== action) return;
    await loadSuppliers();
    if (pendingSessionActions.get(sup.id) !== action || state.modalSupplier?.id !== sup.id) return;
    state.modalSupplier = state.suppliers.find((s) => s.id === sup.id) || sup;
    if (res.needs_cookie_paste) switchModalPane("cookie");
    $("#sessionFeedback").textContent = res.message;
    if (res.active) toast(`${sup.name} · ${res.message}`, "ok");
  } catch (err) {
    if (pendingSessionActions.get(sup.id) === action && state.modalSupplier?.id === sup.id) {
      $("#sessionFeedback").textContent = err.message;
    }
  } finally {
    if (pendingSessionActions.get(sup.id) === action) {
      pendingSessionActions.delete(sup.id);
      if (state.modalSupplier?.id === sup.id) updateSessionControls(state.modalSupplier);
    }
  }
}

function switchModalPane(pane) {
  $("#modalPaneLogin").style.display = pane === "login" ? "flex" : "none";
  $("#modalPaneCookie").style.display = pane === "cookie" ? "block" : "none";
  $("#modalPaneCsv").style.display = pane === "csv" ? "block" : "none";
  $$("[data-modal-pane]").forEach((b) => {
    b.classList.toggle("btn-primary", b.dataset.modalPane === pane);
  });
}

/* ── Pricing Rules & Simulator ──────────────────────────────────────────────── */

async function loadSettings() {
  try {
    state.settings = await api("/api/settings");
    $("#shopNameHeader").textContent = state.settings.shop_name || "STATION M";
    $("#settingShopName").value = state.settings.shop_name || "STATION M";
    $("#settingTva").value = state.settings.tva_rate || "20";
    $("#settingCacheTtl").value = state.settings.cache_ttl_hours || "1";
    $("#settingTimeout").value = state.settings.supplier_timeout_sec || "6";
    if ($("#settingShippingHt")) $("#settingShippingHt").value = state.settings.shipping_fee_ht ?? "5.0";
    if ($("#settingWarrantyPct")) $("#settingWarrantyPct").value = state.settings.warranty_reserve_pct ?? "5";
    if ($("#settingBundleDiscount")) $("#settingBundleDiscount").value = state.settings.bundle_discount_eur ?? "15";

    const cfgBundle = parseFloat(state.settings.bundle_discount_eur);
    if (!Number.isNaN(cfgBundle) && cfgBundle >= 0 && !localStorage.getItem(CART_STORAGE_KEY)) {
      state.cartBundleDiscount = cfgBundle;
    }

    const modeVal = state.settings.demo_mode === "demo" || state.settings.demo_mode === "on" ? "demo" : "off";
    $("#modeSelect").value = modeVal;
    state.usbAutoSearch = state.settings.usb_auto_search === "on";
    renderUsbBanner();
  } catch (err) {
    toast(err.message, "err");
  }
}

async function loadPricingRules() {
  try {
    state.rules = await api("/api/pricing/rules");
    renderPricingRules();
    runSimulator();
  } catch (err) {
    toast(err.message, "err");
  }
}

const ROUNDING_LABELS = {
  nearest_5: "5 € proche",
  ceil_5: "5 € sup.",
  end_9: "Finition 9 €",
  none: "Exact",
};

function supplierNotes(supplier) {
  return String(supplier.notes || supplier.search_url || "")
    .replace("convertis automatiquement en HT pour la médiane.", "utilisés directement pour la médiane TTC.")
    .replace(", convertis automatiquement en HT si activé.", ".");
}

function ruleDisplayName(label) {
  // The two original screen rule names included a fixed HT bracket.
  // Show the actual TTC bracket in its own column and preserve custom labels.
  return String(label || "").replace(/^(Écran — (?:Original \/ Service Pack|Haut de gamme)) \((?:0 – |>\s*)180 € HT\)$/, "$1");
}

function renderPricingRules() {
  $("#rulesTableBody").innerHTML = state.rules
    .map(
      (r) => `
      <tr>
        <td><strong>${esc(ruleDisplayName(r.label))}</strong></td>
        <td><span class="pill pill-neutral">${esc(r.part_category)}</span></td>
        <td><span class="pill pill-accent">${esc(r.quality_tier)}</span></td>
        <td class="mono">${fmtEurExact(bracketTtc(r.min_ht))} – ${r.max_ht >= 9000 ? "∞" : fmtEurExact(bracketTtc(r.max_ht))}</td>
        <td class="mono">×${Number(r.multiplier).toFixed(2)}</td>
        <td class="mono">+${fmtEur(r.fixed_labor)}</td>
        <td>${ROUNDING_LABELS[r.rounding_mode] || r.rounding_mode}</td>
        <td style="white-space:nowrap; text-align:right;">
          <button type="button" class="btn btn-sm" data-edit-rule="${r.id}">Modifier</button>
          <button type="button" class="btn btn-sm btn-danger" data-del-rule="${r.id}">×</button>
        </td>
      </tr>
    `
    )
    .join("");

  $$("[data-edit-rule]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const rule = state.rules.find((x) => x.id === Number(btn.dataset.editRule));
      if (rule) openRuleModal(rule);
    });
  });

  $$("[data-del-rule]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!confirm("Supprimer cette règle de tarification ?")) return;
      try {
        await api(`/api/pricing/rules/${btn.dataset.delRule}`, { method: "DELETE" });
        toast("Règle supprimée", "ok");
        loadPricingRules();
      } catch (err) {
        toast(err.message, "err");
      }
    });
  });
}

// Legacy rules persist their brackets in HT. The editor and simulator use TTC.
function vatFactor() {
  return 1 + Number(state.settings?.tva_rate ?? 20) / 100;
}

function bracketTtc(ht) {
  return Math.round((ht * vatFactor() + Number.EPSILON) * 100) / 100;
}

function openRuleModal(rule = null) {
  $("#ruleModalTitle").textContent = rule ? "Modifier la règle" : "Nouvelle règle de tarification";
  $("#ruleIdInput").value = rule ? rule.id : "";
  $("#ruleLabelInput").value = rule ? ruleDisplayName(rule.label) : "";
  $("#ruleCatInput").value = rule ? rule.part_category : "ecran";
  $("#ruleQualityInput").value = rule ? rule.quality_tier : "all";
  $("#ruleMinTtcInput").value = rule ? bracketTtc(rule.min_ht) : 0;
  $("#ruleMaxTtcInput").value = bracketTtc(rule ? rule.max_ht : 9999);
  $("#ruleMultiplierInput").value = rule ? rule.multiplier : 1.0;
  $("#ruleLaborInput").value = rule ? rule.fixed_labor : 30;
  $("#ruleMinMarginInput").value = rule ? rule.min_margin_eur : 20;
  $("#ruleRoundingInput").value = rule ? rule.rounding_mode : "nearest_5";
  $("#ruleModalBackdrop").classList.add("open");
}

async function runSimulator() {
  const ttc = parseFloat($("#simPriceTtc").value);
  if (!ttc || ttc <= 0) return;
  try {
    const res = await api("/api/pricing/simulate", {
      method: "POST",
      body: JSON.stringify({
        supplier_ttc: ttc,
        part_category: $("#simPartCat").value,
        quality_tier: $("#simQuality").value,
      }),
    });
    const netVal = res.net_margin_ttc !== undefined ? res.net_margin_ttc : res.margin_ttc;
    const netColor = netVal < 15 ? "color:var(--amber);" : "color:var(--green);";
    $("#simOutput").innerHTML = `
      <div class="metric-cell">
        <span class="metric-k">Achat TTC (${res.tva_rate}%)</span>
        <span class="metric-v mono">${fmtEurExact(res.cost_ttc)}</span>
      </div>
      <div class="metric-cell" style="border-color:#9dc6e2; background:var(--accent-soft);">
        <span class="metric-k" style="color:var(--accent);">Prix Client TTC</span>
        <span class="metric-v mono" style="color:var(--accent); font-size:19px;">${fmtEur(res.client_price_ttc)}</span>
      </div>
      <div class="metric-cell">
        <span class="metric-k">Marge brute</span>
        <span class="metric-v mono margin">+${fmtEurExact(res.margin_ttc)}</span>
      </div>
      <div class="metric-cell" style="border-color:#86efac; background:#f0fdf4;">
        <span class="metric-k">Marge nette réelle</span>
        <span class="metric-v mono" style="${netColor}">${netVal >= 0 ? "+" : ""}${fmtEurExact(netVal)} (${Number(res.net_margin_pct || 0).toFixed(0)} %)</span>
      </div>
      <div class="metric-cell" style="grid-column: 1 / -1;">
        <span class="metric-k">Règle appliquée · Déductions réelles</span>
        <span class="metric-v" style="font-size:12.5px;">${esc(ruleDisplayName(res.rule_label))} · Port −${fmtEurExact(res.shipping_ttc || 0)} · SAV (${res.warranty_reserve_pct || 0}%) −${fmtEurExact(res.warranty_reserve_eur || 0)}</span>
      </div>
    `;
  } catch (err) {
    $("#simOutput").innerHTML = `<span style="color:var(--red);">${esc(err.message)}</span>`;
  }
}

/* ── History & Cache ────────────────────────────────────────────────────────── */

const HISTORY_PART_LABELS = {
  ...IPAD_DISPLAY_PARTS,
  ecran: "Écran",
  batterie: "Batterie",
  connecteur: "Connecteur de charge",
  vitre_arriere: "Vitre arrière",
  camera: "Module caméras",
  autre: "Autre pièce",
};

async function loadHistoryAndCache() {
  const statsEl = $("#cacheStatsRow");
  const historyBodyEl = $("#historyTableBody");
  if (historyBodyEl && !historyBodyEl.children.length) {
    historyBodyEl.innerHTML = `
      <tr><td colspan="6" style="text-align:center; color:var(--ink-400); padding:24px;">Chargement de l'historique…</td></tr>
    `;
  }

  const [statsRes, historyRes] = await Promise.allSettled([
    api("/api/cache/stats", { timeoutMs: 8000 }),
    api("/api/history?limit=30", { timeoutMs: 8000 }),
  ]);

  if (statsEl) {
    if (statsRes.status === "fulfilled" && statsRes.value) {
      const stats = statsRes.value;
      statsEl.innerHTML = `
        <div class="metric-cell">
          <span class="metric-k">Offres en cache</span>
          <span class="metric-v mono">${stats.total_cached_offers ?? 0}</span>
        </div>
        <div class="metric-cell">
          <span class="metric-k">Modèles mémorisés</span>
          <span class="metric-v mono">${stats.distinct_queries ?? 0}</span>
        </div>
        <div class="metric-cell">
          <span class="metric-k">Courbes indexées</span>
          <span class="metric-v mono">${stats.price_history_points || 0} pts (${stats.price_history_parts || 0} pièces)</span>
        </div>
        <div class="metric-cell">
          <span class="metric-k">Références CSV</span>
          <span class="metric-v mono">${stats.catalog_items_total ?? 0}</span>
        </div>
        <div class="metric-cell">
          <span class="metric-k">Dernière MÀJ cache</span>
          <span class="metric-v">${relativeTimeFr(stats.last_cached_at)}</span>
        </div>
      `;
    } else {
      const msg = statsRes.reason?.message || "Impossible de charger les statistiques du cache.";
      statsEl.innerHTML = `
        <div class="metric-cell" style="grid-column: 1 / -1; color: var(--red);">
          <span class="metric-k">Statistiques indisponibles</span>
          <span class="metric-v" style="color: var(--red); font-size:13px;">${esc(msg)}</span>
        </div>
      `;
    }
  }

  if (!historyBodyEl) return;

  if (historyRes.status === "rejected") {
    const errMsg = historyRes.reason?.message || "Impossible de charger l'historique des recherches.";
    toast(errMsg, "err");
    historyBodyEl.innerHTML = `
      <tr>
        <td colspan="6" style="text-align:center; color:var(--red); padding:24px;">
          <div style="margin-bottom:10px;">Erreur lors du chargement de l'historique : ${esc(errMsg)}</div>
          <button type="button" class="btn btn-sm btn-primary" id="retryHistoryBtn">Réessayer</button>
        </td>
      </tr>
    `;
    $("#retryHistoryBtn")?.addEventListener("click", () => loadHistoryAndCache());
    return;
  }

  const history = Array.isArray(historyRes.value) ? historyRes.value : [];
  if (!history.length) {
    historyBodyEl.innerHTML = `
      <tr><td colspan="6" style="text-align:center; color:var(--ink-400); padding:24px;">Aucune recherche enregistrée pour le moment.</td></tr>
    `;
    return;
  }

  const HISTORY_CAT_TO_PART = {
    vitre_tactile: "écran",
    dalle_ipad: "écran",
    bloc_ipad: "écran",
    ecran: "écran",
    vitre_arriere: "vitre arrière",
    batterie: "batterie",
    camera: "module caméras",
    connecteur: "connecteur de charge",
    autre: "autre",
  };

  historyBodyEl.innerHTML = history
    .map(
      (h) => `
      <tr>
        <td><strong>${esc(h.raw_query)}</strong></td>
        <td><span class="pill pill-neutral">${esc(HISTORY_PART_LABELS[h.part_category] || h.part_category)}</span></td>
        <td class="mono">${h.offers_count}</td>
        <td class="mono"><strong>${fmtEur(h.best_client_price)}</strong></td>
        <td style="color:var(--ink-400);">${relativeTimeFr(h.searched_at)}</td>
        <td style="text-align:right;">
          <button type="button" class="btn btn-sm btn-primary" data-rerun="${esc(h.raw_query)}" data-rerun-part="${esc(h.part_category || "")}" data-rerun-model="${esc(h.device_model || "")}">Relancer</button>
        </td>
      </tr>
    `
    )
    .join("");

  $$("[data-rerun]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const partCat = btn.dataset.rerunPart || "";
      const mappedPart = HISTORY_CAT_TO_PART[partCat];
      if (mappedPart) setSelectedPart(mappedPart);
      if (btn.dataset.rerunModel) {
        $("#searchInput").value = btn.dataset.rerunModel;
        updateClearButton();
      }
      startSearch(btn.dataset.rerun);
    });
  });
}

/* ── 3-Step Segmented Input & 0 ms Model Autocomplete ───────────────────────── */

const segState = {
  part: "écran",
  brand: "",
  acItems: [],
  acIndex: -1,
};

function normMatch(s) {
  return String(s || "")
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

function getSelectedPartText() {
  if (segState.part === "autre") {
    return ($("#customPartInput").value || "").trim();
  }
  return segState.part;
}

function setSelectedPart(partVal) {
  const known = ["écran", "vitre arrière", "batterie", "module caméras", "connecteur de charge", "autre"];
  const target = known.includes(partVal) ? partVal : "autre";
  segState.part = target;
  $$("#partRadios input[type='radio']").forEach((r) => {
    const isMatch = r.value === target;
    r.checked = isMatch;
    r.closest(".part-radio-label")?.classList.toggle("checked", isMatch);
  });
  const wrap = $("#customPartWrap");
  if (target === "autre") {
    wrap.classList.add("visible");
    if (!known.includes(partVal) && partVal) {
      $("#customPartInput").value = partVal;
    }
  } else {
    wrap.classList.remove("visible");
  }
  syncUsbPartButtons();
}

function syncUsbPartButtons() {
  $$("#usbDeviceBanner [data-usb-part]").forEach((btn) => {
    btn.classList.toggle("primary", btn.dataset.usbPart === segState.part);
  });
}

function setSelectedBrand(brandVal) {
  segState.brand = brandVal || "";
  $$("#brandPills .brand-pill").forEach((b) => {
    b.classList.toggle("active", (b.dataset.brand || "") === segState.brand);
  });
  updateActiveBrandBadge();
}

function buildSegmentedQuery() {
  const partTxt = getSelectedPartText();
  const modelTxt = ($("#searchInput").value || "").trim();
  if (!modelTxt) return "";
  // If user typed full phrase including a part word anyway, don't duplicate it
  const lowModel = normMatch(modelTxt);
  const alreadyHasPart = /^(ecran|batterie|vitre arriere|vitre tactile|dalle|bloc ecran|tactile|digitizer|module camera|connecteur|camera)\b/.test(lowModel);
  if (alreadyHasPart) return modelTxt;

  const brandNeeded =
    segState.brand &&
    !lowModel.includes(normMatch(segState.brand)) &&
    !(segState.brand === "Apple" && lowModel.startsWith("iphone")) &&
    !(segState.brand === "Apple" && lowModel.startsWith("ipad")) &&
    !(segState.brand === "Google" && lowModel.startsWith("pixel")) &&
    !(segState.brand === "Xiaomi" && /^(redmi|poco|mi)\b/.test(lowModel));

  const fullModel = brandNeeded ? `${segState.brand} ${modelTxt}` : modelTxt;
  return partTxt ? `${partTxt} ${fullModel}` : fullModel;
}

function submitSegmentedSearch() {
  closeAutocomplete();
  if (segState.part === "autre" && !getSelectedPartText()) {
    toast("Précisez le nom de la pièce dans le champ « Autre »", "err");
    $("#customPartInput").focus();
    return;
  }
  const q = buildSegmentedQuery();
  if (q.length < 2) {
    toast("Choisissez ou saisissez un modèle de téléphone (ex. iPhone 14 Plus)", "err");
    $("#searchInput").focus();
    return;
  }
  startSearch(q);
}

let ipadCatalog = [];

async function loadIpadCatalog() {
  try {
    const meta = await api("/api/meta");
    ipadCatalog = meta.ipad_models || [];
  } catch {
    // Keep the built-in model catalog available offline.
  }
}

function filterCatalogModels(rawInput) {
  const builtIn = window.STATION_M_MODELS || [];
  const catalog = ipadCatalog.length ? [...builtIn.filter((item) => !/^ipad\b/i.test(item.model)), ...ipadCatalog] : builtIn;
  const normQ = normMatch(rawInput);
  const tokens = normQ ? normQ.split(" ").filter(Boolean) : [];

  const scored = [];
  for (const item of catalog) {
    if (segState.brand && item.brand !== segState.brand) continue;
    if (!tokens.length) {
      scored.push({ item, score: 1 });
      continue;
    }
    const hay = normMatch(`${item.brand} ${item.model} ${(item.aliases || []).join(" ")}`);
    const allMatch = tokens.every((t) => hay.includes(t));
    if (!allMatch) continue;
    const modelNorm = normMatch(item.model);
    let score = 10;
    if (modelNorm === normQ) score = 100;
    else if (modelNorm.startsWith(normQ)) score = 80;
    else if (modelNorm.includes(normQ)) score = 60;
    scored.push({ item, score });
  }
  scored.sort((a, b) => b.score - a.score);
  return scored.slice(0, 10).map((s) => s.item);
}

function closeAutocomplete() {
  const list = $("#modelAutocomplete");
  if (!list) return;
  list.classList.remove("open");
  segState.acItems = [];
  segState.acIndex = -1;
}

let _hwResolveTimer = null;

function renderAutocomplete(openIfEmpty = false) {
  const list = $("#modelAutocomplete");
  if (!list) return;
  const val = $("#searchInput").value;
  if (!val.trim() && !openIfEmpty && !segState.brand) {
    closeAutocomplete();
    return;
  }

  const matches = filterCatalogModels(val);
  segState.acItems = matches;
  segState.acIndex = matches.length ? 0 : -1;

  if (!matches.length) {
    const trimmedVal = val.trim();
    list.innerHTML = `<div class="ac-empty">Appuyez sur <strong>Entrée</strong> pour rechercher « ${esc(trimmedVal)} » directement</div>`;
    list.classList.add("open");
    if (trimmedVal.length >= 4) {
      clearTimeout(_hwResolveTimer);
      _hwResolveTimer = setTimeout(async () => {
        try {
          const res = await api(`/api/resolve-model?q=${encodeURIComponent(trimmedVal)}`);
          if (!res || !res.resolved || $("#searchInput").value.trim() !== trimmedVal) return;
          const resolvedItem = {
            brand: res.brand,
            model: res.full_name || res.model,
            aliases: [res.matched_code],
          };
          segState.acItems = [resolvedItem];
          segState.acIndex = 0;
          list.innerHTML = `
            <div class="ac-item active" role="option" data-ac-idx="0">
              <div class="ac-item-left">
                <span class="ac-brand">${esc(resolvedItem.brand)}</span>
                <span class="ac-model">${esc(resolvedItem.model)}</span>
              </div>
              <span class="ac-alias mono">Code ${esc(res.matched_code)}</span>
            </div>
          `;
          list.querySelector(".ac-item")?.addEventListener("mousedown", (e) => {
            e.preventDefault();
            pickAutocompleteItem(0);
          });
        } catch {
          // ignore offline/transient lookup errors
        }
      }, 150);
    }
    return;
  }

  list.innerHTML = matches
    .map(
      (item, idx) => `
      <div class="ac-item ${idx === 0 ? "active" : ""}" role="option" data-ac-idx="${idx}">
        <div class="ac-item-left">
          <span class="ac-brand">${esc(item.brand)}</span>
          <span class="ac-model">${esc(item.model)}</span>
        </div>
        <span class="ac-alias">${esc((item.aliases || []).slice(0, 2).join(" · "))}</span>
      </div>
    `
    )
    .join("");
  list.classList.add("open");

  list.querySelectorAll(".ac-item").forEach((el) => {
    el.addEventListener("mousedown", (e) => {
      e.preventDefault();
      pickAutocompleteItem(Number(el.dataset.acIdx));
    });
  });
}

function updateAutocompleteHighlight() {
  const list = $("#modelAutocomplete");
  if (!list) return;
  list.querySelectorAll(".ac-item").forEach((el, idx) => {
    const active = idx === segState.acIndex;
    el.classList.toggle("active", active);
    if (active) el.scrollIntoView({ block: "nearest" });
  });
}

function pickAutocompleteItem(idx) {
  const item = segState.acItems[idx];
  if (!item) return;
  setSelectedBrand(item.brand);
  const entered = $("#searchInput").value.trim();
  const ipadCode = /^ipad\b/i.test(item.model) && /^a\d{4}$/i.test(entered) ? entered.toUpperCase() : "";
  $("#searchInput").value = ipadCode ? `${item.model} ${ipadCode}` : item.model;
  updateClearButton();
  closeAutocomplete();
  submitSegmentedSearch();
}

function updateClearButton() {
  $("#clearSearchBtn").classList.toggle("visible", $("#searchInput").value.length > 0);
}

function wireEvents() {
  $$(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("#brandHomeLink").addEventListener("click", (e) => {
    e.preventDefault();
    switchTab("search");
  });

  $("#clientModeBtn").addEventListener("click", () => toggleClientMode());
  $("#exitClientModeBtn").addEventListener("click", () => toggleClientMode(false));

  $("#goConnectSuppliersBtn").addEventListener("click", () => switchTab("suppliers"));

  $("#modeSelect").addEventListener("change", async () => {
    try {
      await api("/api/settings", {
        method: "PATCH",
        body: JSON.stringify({ demo_mode: $("#modeSelect").value }),
      });
      if (state.currentQuery) startSearch(state.currentQuery);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Step 1: Part radio buttons
  $$("#partRadios input[type='radio']").forEach((radio) => {
    radio.addEventListener("change", () => {
      setSelectedPart(radio.value);
      if (radio.value === "autre") {
        $("#customPartInput").focus();
      } else if ($("#searchInput").value.trim().length >= 2) {
        // Counter speed trick: switching part on an already-selected model re-quotes immediately!
        submitSegmentedSearch();
      } else {
        $("#searchInput").focus();
      }
    });
  });

  // Step 2: Brand pills
  $$("#brandPills .brand-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      setSelectedBrand(btn.dataset.brand || "");
      $("#searchInput").focus();
      renderAutocomplete(true);
    });
  });

  // Step 3: Model autocomplete & keyboard navigation
  $("#searchForm").addEventListener("submit", (e) => {
    e.preventDefault();
    submitSegmentedSearch();
  });

  $("#searchInput").addEventListener("input", () => {
    if ($("#searchInput").value.trim() === "" && segState.brand) {
      setSelectedBrand("");
    }
    updateClearButton();
    renderAutocomplete(false);
  });

  $("#searchInput").addEventListener("focus", () => {
    if ($("#searchInput").value.trim() || segState.brand) {
      renderAutocomplete(true);
    }
  });

  $("#searchInput").addEventListener("keydown", (e) => {
    const list = $("#modelAutocomplete");
    const isOpen = list && list.classList.contains("open") && segState.acItems.length > 0;
    if (!isOpen) return;

    if (e.key === "ArrowDown") {
      e.preventDefault();
      segState.acIndex = (segState.acIndex + 1) % segState.acItems.length;
      updateAutocompleteHighlight();
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      segState.acIndex = (segState.acIndex - 1 + segState.acItems.length) % segState.acItems.length;
      updateAutocompleteHighlight();
    } else if (e.key === "Enter" && segState.acIndex >= 0) {
      e.preventDefault();
      pickAutocompleteItem(segState.acIndex);
    } else if (e.key === "Escape") {
      closeAutocomplete();
    }
  });

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".autocomplete-wrap") && !e.target.closest("#brandPills")) {
      closeAutocomplete();
    }
    if (
      state.sessionsDrawerOpen &&
      !e.target.closest("#sessionsStatusBar") &&
      !e.target.closest("#sessionsToggleBtn")
    ) {
      setSessionsDrawerOpen(false);
    }
  });

  $("#toggleFiltersBtn")?.addEventListener("click", () => {
    setFiltersOpen(!state.filtersOpen);
  });

  $("#closeFiltersDrawerBtn")?.addEventListener("click", () => {
    setFiltersOpen(false);
  });

  $("#sessionsToggleBtn")?.addEventListener("click", () => {
    setSessionsDrawerOpen(!state.sessionsDrawerOpen);
  });

  $("#closeSessionsDrawerBtn")?.addEventListener("click", () => {
    setSessionsDrawerOpen(false);
  });

  $("#clearSearchBtn").addEventListener("click", () => {
    $("#searchInput").value = "";
    setSelectedBrand("");
    updateClearButton();
    $("#searchInput").focus();
    closeAutocomplete();
  });

  $("#forceRefreshBtn").addEventListener("click", () => {
    if (state.currentQuery) startSearch(state.currentQuery, { forceRefresh: true });
  });

  $("#copyQuoteBtn").addEventListener("click", copyCustomerQuote);

  $("#checkAllSessionsBtn")?.addEventListener("click", checkAllSessions);
  $("#checkAllSessionsBtn2")?.addEventListener("click", checkAllSessions);

  // Session modal
  $("#closeSessionModalBtn").addEventListener("click", () => {
    state.modalSupplier = null;
    $("#cookieHeaderInput").value = "";
    $("#sessionModalBackdrop").classList.remove("open");
  });
  $$("[data-modal-pane]").forEach((btn) => {
    btn.addEventListener("click", () => switchModalPane(btn.dataset.modalPane));
  });

  $("#testSingleSessionBtn").addEventListener("click", () =>
    runSessionAction("check-session", "Vérification des prix en cours…")
  );
  $("#cookieSessionForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const raw = $("#cookieHeaderInput").value.trim();
    if (!raw) return toast("Collez votre Cookie ou JSON cookies", "err");
    $("#cookieHeaderInput").value = "";
    runSessionAction("session", "Vérification de la session importée…",
      raw.startsWith("[") ? { cookies_json: raw } : { cookie_header: raw });
  });

  $("#disconnectSessionBtn").addEventListener("click", async () => {
    if (!state.modalSupplier) return;
    try {
      const sup = state.modalSupplier;
      await api(`/api/suppliers/${sup.id}/session`, { method: "DELETE" });
      toast(`Session ${sup.name} supprimée`, "ok");
      if (state.modalSupplier?.id === sup.id) {
        state.modalSupplier = null;
        $("#sessionModalBackdrop").classList.remove("open");
      }
      loadSuppliers();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("#launchBrowserLoginBtn").addEventListener("click", () =>
    runSessionAction("browser-login", "Connectez-vous dans Chrome, affichez vos tarifs puis fermez la fenêtre.")
  );

  $("#csvFileInput").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    $("#csvTextInput").value = await file.text();
  });

  $("#csvCatalogForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.modalSupplier) return;
    try {
      const res = await api(`/api/suppliers/${state.modalSupplier.id}/catalog-csv`, {
        method: "POST",
        body: JSON.stringify({ csv_text: $("#csvTextInput").value }),
      });
      toast(`${res.imported} références importées pour ${state.modalSupplier.name}`, "ok");
      $("#sessionModalBackdrop").classList.remove("open");
      loadSuppliers();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Add supplier modal
  $("#openAddSupplierBtn").addEventListener("click", () =>
    $("#addSupplierModalBackdrop").classList.add("open")
  );
  $("#closeAddSupplierModalBtn").addEventListener("click", () =>
    $("#addSupplierModalBackdrop").classList.remove("open")
  );
  $("#addSupplierForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/suppliers", {
        method: "POST",
        body: JSON.stringify({
          name: $("#supNameInput").value.trim(),
          platform: $("#supPlatformInput").value,
          base_url: $("#supBaseUrlInput").value.trim(),
          search_url: $("#supSearchUrlInput").value.trim(),
          login_url: $("#supLoginUrlInput").value.trim(),
        }),
      });
      toast("Fournisseur ajouté", "ok");
      $("#addSupplierForm").reset();
      $("#addSupplierModalBackdrop").classList.remove("open");
      loadSuppliers();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Pricing settings, simulator & rules modal
  $("#settingsForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/settings", {
        method: "PATCH",
        body: JSON.stringify({
          shop_name: $("#settingShopName").value.trim() || "STATION M",
          tva_rate: $("#settingTva").value,
          cache_ttl_hours: $("#settingCacheTtl").value,
          supplier_timeout_sec: $("#settingTimeout").value,
          shipping_fee_ht: $("#settingShippingHt")?.value ?? "5.0",
          warranty_reserve_pct: $("#settingWarrantyPct")?.value ?? "5",
          bundle_discount_eur: $("#settingBundleDiscount")?.value ?? "15",
        }),
      });
      const newDisc = parseFloat($("#settingBundleDiscount")?.value);
      if (!Number.isNaN(newDisc) && newDisc >= 0) {
        state.cartBundleDiscount = newDisc;
        saveCartToStorage();
        renderRepairCart();
      }
      toast("Paramètres enregistrés", "ok");
      await loadSettings();
      renderPricingRules();
      runSimulator();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Multi-Part Repair Cart controls
  $("#cartBundleToggle")?.addEventListener("change", (e) => {
    state.cartBundleEnabled = Boolean(e.target.checked);
    saveCartToStorage();
    renderRepairCart();
  });

  $("#cartBundleAmount")?.addEventListener("input", (e) => {
    const v = parseFloat(e.target.value);
    state.cartBundleDiscount = Number.isNaN(v) || v < 0 ? 0 : v;
    saveCartToStorage();
    renderRepairCart();
  });

  $("#cartManualDiscount")?.addEventListener("input", (e) => {
    const v = parseFloat(e.target.value);
    state.cartManualDiscount = Number.isNaN(v) || v < 0 ? 0 : v;
    saveCartToStorage();
    updateCartTotalsAndDock();
  });

  $("#cartClientName")?.addEventListener("input", (e) => {
    state.cartClientName = e.target.value;
    saveCartToStorage();
    renderPrintQuoteSheet();
  });

  $("#cartClientPhone")?.addEventListener("input", (e) => {
    state.cartClientPhone = e.target.value;
    saveCartToStorage();
    renderPrintQuoteSheet();
  });

  $("#cartNoteInput")?.addEventListener("input", (e) => {
    state.cartNote = e.target.value;
    saveCartToStorage();
    renderPrintQuoteSheet();
  });

  $("#cartCustomLineForm")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const sel = $("#customLineQuality");
    const qualityTier = sel ? sel.value : "custom";
    const qualityLabel = sel ? sel.options[sel.selectedIndex]?.textContent || "Prestation atelier" : "Prestation atelier";
    addCustomCartLine({
      title: $("#customLineTitle")?.value,
      model: $("#customLineModel")?.value,
      qualityTier,
      qualityLabel,
      priceTtc: $("#customLinePrice")?.value,
    });
    if ($("#customLineTitle")) $("#customLineTitle").value = "";
    if ($("#customLineModel")) $("#customLineModel").value = "";
    if ($("#customLinePrice")) $("#customLinePrice").value = "";
    $("#customLineTitle")?.focus();
  });

  $$(".cart-quick-preset").forEach((btn) => {
    btn.addEventListener("click", () => {
      addCustomCartLine({
        title: btn.dataset.presetTitle,
        qualityTier: btn.dataset.presetQuality || "custom",
        qualityLabel: btn.dataset.presetLabel || "Prestation atelier",
        priceTtc: btn.dataset.presetPrice || 0,
      });
    });
  });

  $("#openManualQuoteBtn")?.addEventListener("click", () => {
    switchTab("search");
    state.cartForceOpen = true;
    state.cartExpanded = true;
    renderRepairCart();
    setTimeout(() => $("#customLineTitle")?.focus(), 40);
  });

  $("#copyCartQuoteBtn")?.addEventListener("click", copyCartQuote);
  $("#whatsappCartBtn")?.addEventListener("click", openCartWhatsApp);
  $("#printCartBtn")?.addEventListener("click", printCartQuote);
  $("#clearCartBtn")?.addEventListener("click", clearCart);
  window.addEventListener("beforeprint", renderPrintQuoteSheet);

  ["#simPriceTtc", "#simPartCat", "#simQuality"].forEach((id) => {
    $(id).addEventListener("input", runSimulator);
    $(id).addEventListener("change", runSimulator);
  });

  $("#openAddRuleBtn").addEventListener("click", () => openRuleModal(null));
  $("#closeRuleModalBtn").addEventListener("click", () =>
    $("#ruleModalBackdrop").classList.remove("open")
  );

  $("#ruleForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = $("#ruleIdInput").value;
    const payload = {
      label: $("#ruleLabelInput").value.trim(),
      part_category: $("#ruleCatInput").value,
      quality_tier: $("#ruleQualityInput").value,
      min_ht: parseFloat($("#ruleMinTtcInput").value) / vatFactor() || 0,
      max_ht: parseFloat($("#ruleMaxTtcInput").value) / vatFactor() || 9999,
      multiplier: parseFloat($("#ruleMultiplierInput").value) || 1.0,
      fixed_labor: parseFloat($("#ruleLaborInput").value) || 0,
      min_margin_eur: parseFloat($("#ruleMinMarginInput").value) || 0,
      rounding_mode: $("#ruleRoundingInput").value,
      apply_tva: true,
    };
    try {
      if (id) {
        await api(`/api/pricing/rules/${id}`, {
          method: "PUT",
          body: JSON.stringify(payload),
        });
      } else {
        await api("/api/pricing/rules", {
          method: "POST",
          body: JSON.stringify(payload),
        });
      }
      toast("Règle enregistrée", "ok");
      $("#ruleModalBackdrop").classList.remove("open");
      loadPricingRules();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("#resetRulesBtn").addEventListener("click", async () => {
    if (!confirm("Réinitialiser toutes les règles aux valeurs calibrées par défaut ?")) return;
    try {
      await api("/api/pricing/rules/reset", { method: "POST" });
      toast("Règles réinitialisées", "ok");
      loadPricingRules();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("#refreshHistoryBtn")?.addEventListener("click", () => {
    loadHistoryAndCache();
  });

  $("#clearCacheBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/cache", { method: "DELETE" });
      toast(`Cache vidé (${res.removed} entrées supprimées)`, "ok");
      loadHistoryAndCache();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Price history chart controls (1M / 3M / 1An & Médian TTC ↔ Prix Client TTC)
  $$("[data-history-range]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.historyRange = btn.dataset.historyRange || "3M";
      if (state.currentQueryKey) {
        loadPriceHistory(state.currentQueryKey);
      }
    });
  });

  $$("[data-history-metric]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.historyMetric = btn.dataset.historyMetric || "ttc";
      if (state.lastHistoryData) {
        renderPriceHistoryChart(state.lastHistoryData);
      }
    });
  });

  // HD Device Visual controls (refresh, custom local upload, fullscreen Lightbox)
  $("#refreshVisualBtn")?.addEventListener("click", () => {
    const visualModel = state.visualModel || state.currentDeviceModel;
    if (visualModel) {
      loadDeviceVisual(visualModel, true);
    }
  });

  $$("[data-upload-side]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.pendingUploadSide = btn.dataset.uploadSide || "front";
      const input = $("#visualFileInput");
      if (input) {
        input.value = "";
        input.click();
      }
    });
  });

  $("#visualFileInput")?.addEventListener("change", (e) => {
    const file = e.target.files && e.target.files[0];
    if (file) handleVisualFileSelected(file);
  });

  $("#closeLightboxBtn")?.addEventListener("click", () => {
    $("#photoLightboxBackdrop")?.classList.remove("open");
  });

  $("#photoLightboxBackdrop")?.addEventListener("click", (e) => {
    if (e.target === $("#photoLightboxBackdrop")) {
      $("#photoLightboxBackdrop").classList.remove("open");
    }
  });

  $$("[data-lb-side]").forEach((btn) => {
    btn.addEventListener("click", () => openPhotoLightbox(btn.dataset.lbSide));
  });

  $("#toggleSupplierPillsBtn")?.addEventListener("click", () => {
    setSupplierPillsOpen(!state.supplierPillsOpen);
  });

  $("#toggleHistoryChartBtn")?.addEventListener("click", () => {
    setHistoryChartOpen(!state.historyChartOpen);
  });

  $("#closeHistoryChartBtn")?.addEventListener("click", () => {
    setHistoryChartOpen(false);
  });

  $("#toggleVisualAsideBtn")?.addEventListener("click", () => {
    state.visualAsideHidden = !state.visualAsideHidden;
    const ws = $("#resultsWorkspace");
    if (ws) ws.classList.toggle("visual-hidden", state.visualAsideHidden);
    const btn = $("#toggleVisualAsideBtn");
    if (btn) {
      btn.textContent = state.visualAsideHidden ? "Afficher photo" : "Masquer photo";
      btn.setAttribute("aria-expanded", String(!state.visualAsideHidden));
    }
  });

  $("#toggleCartDrawerBtn")?.addEventListener("click", () => {
    const next = !state.cartExpanded;
    if (!next && state.cart.length === 0) {
      state.cartForceOpen = false;
      renderRepairCart();
      return;
    }
    setCartExpanded(next);
  });

  $("#usbDetectBtn")?.addEventListener("click", () => triggerManualUsbScan());
  $("#refreshMultiPartBtn")?.addEventListener("click", () => {
    if (state.multiPartModel) {
      startMultiPartQuote(state.multiPartModel, segState.brand || state.selectedBrand || "", true);
    }
  });
  $("#closeMultiPartBtn")?.addEventListener("click", () => {
    closeMultiPartStream();
    const sec = $("#multiPartSection");
    if (sec) sec.style.display = "none";
    state.multiPartModel = "";
    if (!$("#resultsContainer")?.querySelector(".tier-card")) {
      setHasSearchResults(false);
    }
  });

  // Global counter keyboard shortcuts: "/" focuses search, "C" toggles client display mode, "Esc" closes modals & drawers
  document.addEventListener("keydown", (e) => {
    if ($("#qualityDialog")?.open) return;
    const tag = (e.target && e.target.tagName) || "";
    const inInput = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";

    if (e.key === "Escape") {
      const openModals = $$(".modal-backdrop.open");
      if (openModals.length > 0) {
        openModals.forEach((m) => m.classList.remove("open"));
        return;
      }
      if (state.cartExpanded) {
        setCartExpanded(false);
        return;
      }
      if (state.filtersOpen) {
        setFiltersOpen(false);
        return;
      }
      if (state.sessionsDrawerOpen) {
        setSessionsDrawerOpen(false);
        return;
      }
      if (document.body.classList.contains("client-mode")) toggleClientMode(false);
      return;
    }

    if (inInput) return;

    if (e.key === "/") {
      e.preventDefault();
      switchTab("search");
      $("#searchInput").focus();
      $("#searchInput").select();
    } else if (e.key.toLowerCase() === "c") {
      e.preventDefault();
      toggleClientMode();
    } else if (
      ["1", "2", "3", "4", "5"].includes(e.key) &&
      state.activeTab === "search" &&
      !document.body.classList.contains("client-mode") &&
      state.currentTiers.length > 0
    ) {
      const idx = Number(e.key) - 1;
      if (state.currentTiers[idx]) {
        e.preventDefault();
        selectInspectorTier(state.currentTiers[idx].quality_tier, { showAll: false });
      }
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      releaseUsbLeader();
    } else {
      connectUsbStream();
    }
  });
  window.addEventListener("pagehide", () => {
    releaseUsbLeader();
    closeActiveStream();
    closeMultiPartStream();
  });
  window.addEventListener("beforeunload", () => {
    releaseUsbLeader();
    closeActiveStream();
    closeMultiPartStream();
  });
}

/* ── USB Auto-Detection Controller (SSE + Option A Banner + Multi-Part Quote) ── */

const USB_METHOD_LABELS = {
  apple_usbmuxd: "USB Apple (sans Trust)",
  apple_recovery: "Apple Récupération (CPID)",
  samsung_at_modem: "Modem USB Samsung",
  windows_wpd_mtp: "USB Windows (MTP)",
  android_fastboot: "Android Fastboot",
  usb_vid_only: "USB détecté (verrouillé)",
};

function _brandPillValue(rawBrand) {
  const b = (rawBrand || "").toLowerCase();
  if (b.includes("apple") || b.includes("iphone")) return "Apple";
  if (b.includes("samsung")) return "Samsung";
  if (b.includes("xiaomi") || b.includes("redmi") || b.includes("poco")) return "Xiaomi";
  if (b.includes("google") || b.includes("pixel")) return "Google";
  if (b.includes("honor") || b.includes("huawei")) return "Honor";
  if (b.includes("oppo")) return "Oppo";
  if (b.includes("motorola") || b.includes("moto")) return "Motorola";
  if (b.includes("oneplus")) return "OnePlus";
  return "";
}

function updateUsbTopButton() {
  const btn = $("#usbDetectBtn");
  const txt = $("#usbStatusText");
  if (!btn || !txt) return;

  const devs = state.usbDevices || [];
  const exactCount = devs.filter((d) => d.confidence === "exact").length;
  btn.classList.remove("connected", "brand-only");

  if (exactCount > 0) {
    btn.classList.add("connected");
    txt.textContent = exactCount === 1 ? `USB : ${devs[0].model}` : `${devs.length} tél. USB`;
  } else if (devs.length > 0) {
    btn.classList.add("brand-only");
    txt.textContent = `USB : ${devs[0].brand} (verrouillé)`;
  } else {
    txt.textContent = "Détecter USB";
  }

  const diag = state.usbDiagnostics || {};
  const muxInfo =
    diag.apple_usbmuxd === "ok"
      ? "Apple usbmuxd : actif"
      : diag.apple_usbmuxd === "unavailable"
      ? "Apple usbmuxd : absent (iTunes bureau requis pour iPhone)"
      : "Scanner USB prêt";
  btn.title = `Cliquer pour re-scanner les téléphones USB (${muxInfo})`;
}

function launchUsbPartQuote(device, partValue) {
  if (!device || !device.model) return;
  switchTab("search");
  setSelectedBrand(_brandPillValue(device.brand));
  setSelectedPart(partValue);
  $("#searchInput").value = device.model;
  updateClearButton();
  submitSegmentedSearch();
}

function renderUsbBanner() {
  updateUsbTopButton();
  const banner = $("#usbDeviceBanner");
  if (!banner) return;

  const visible = (state.usbDevices || []).filter((d) => !state.usbDismissedKeys.has(d.device_key));
  if (!visible.length) {
    banner.style.display = "none";
    banner.innerHTML = "";
    return;
  }

  const active = visible.find((d) => d.device_key === state.usbSelectedKey) || visible[0];
  state.usbSelectedKey = active.device_key;

  const isExact = active.confidence === "exact";
  banner.classList.toggle("brand-only", !isExact);
  banner.style.display = "flex";

  const methodLabel = USB_METHOD_LABELS[active.connection_method] || "USB";
  const codePill = active.raw_code ? `<span class="usb-method-pill mono">${esc(active.raw_code)}</span>` : "";
  const osPill = active.os_version ? `<span class="usb-method-pill">${esc(active.os_version)}</span>` : "";
  const speedPill = active.probe_ms > 0 ? `<span class="usb-method-pill mono">${active.probe_ms} ms</span>` : "";

  const tabsHtml =
    visible.length > 1
      ? `<div class="usb-device-tabs">${visible
          .map(
            (d) =>
              `<button type="button" class="usb-device-tab ${d.device_key === active.device_key ? "active" : ""}" data-usb-select="${esc(d.device_key)}">${esc(d.model)}</button>`
          )
          .join("")}</div>`
      : "";

  const actionsHtml = isExact
    ? `
      <div class="usb-banner-actions">
        <button type="button" class="usb-quick-part-btn ${segState.part === "écran" ? "primary" : ""}" data-usb-part="écran">Écran</button>
        <button type="button" class="usb-quick-part-btn ${segState.part === "batterie" ? "primary" : ""}" data-usb-part="batterie">Batterie</button>
        <button type="button" class="usb-quick-part-btn ${segState.part === "connecteur de charge" ? "primary" : ""}" data-usb-part="connecteur de charge">Connecteur</button>
        <button type="button" class="usb-quick-part-btn ${segState.part === "vitre arrière" ? "primary" : ""}" data-usb-part="vitre arrière">Vitre arrière</button>
        <button type="button" class="usb-quick-part-btn gold" id="usbMultiPartBtn">⚡ Tout chiffrer (4 pièces)</button>
      </div>
    `
    : `
      ${active.hint_fr ? `<div class="usb-hint-box">${esc(active.hint_fr)}</div>` : ""}
      <div class="usb-banner-actions">
        <button type="button" class="usb-quick-part-btn primary" id="usbFilterBrandBtn">Filtrer sur ${esc(active.brand)}</button>
        <button type="button" class="usb-quick-part-btn" id="usbRescanInlineBtn">↻ Re-scanner après déverrouillage</button>
      </div>
    `;

  banner.innerHTML = `
    ${tabsHtml}
    <div class="usb-banner-top">
      <div class="usb-banner-id">
        <span class="usb-banner-icon" aria-hidden="true">${isExact ? "📱" : "🔒"}</span>
        <div>
          <div class="usb-banner-title">${isExact ? `Détecté par USB : ${esc(active.model)}` : `Appareil ${esc(active.brand)} branché`}</div>
          <div class="usb-banner-meta">
            <span class="usb-method-pill">${esc(methodLabel)}</span>
            ${codePill}
            ${osPill}
            ${speedPill}
          </div>
        </div>
      </div>
      <div class="usb-banner-right">
        <label class="usb-auto-toggle" title="Si activé, lance automatiquement le devis Écran dès qu'un téléphone est branché">
          <input type="checkbox" id="usbAutoSearchToggle" ${state.usbAutoSearch ? "checked" : ""} />
          <span>Auto-lancer Écran</span>
        </label>
        <button type="button" class="btn btn-sm" id="usbRescanBtn" title="Forcer une nouvelle lecture USB">↻</button>
        <button type="button" class="btn btn-sm" id="usbDismissBtn" title="Masquer ce bandeau">×</button>
      </div>
    </div>
    ${actionsHtml}
  `;

  banner.querySelectorAll("[data-usb-select]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.usbSelectedKey = btn.dataset.usbSelect;
      renderUsbBanner();
    });
  });

  banner.querySelectorAll("[data-usb-part]").forEach((btn) => {
    btn.addEventListener("click", () => launchUsbPartQuote(active, btn.dataset.usbPart));
  });

  banner.querySelector("#usbMultiPartBtn")?.addEventListener("click", () => {
    startMultiPartQuote(active.model, active.brand);
  });

  banner.querySelector("#usbFilterBrandBtn")?.addEventListener("click", () => {
    const bp = _brandPillValue(active.brand);
    if (bp) setSelectedBrand(bp);
    $("#searchInput").value = "";
    $("#searchInput").focus();
    renderAutocomplete(true);
  });

  banner.querySelector("#usbRescanBtn")?.addEventListener("click", () => triggerManualUsbScan());
  banner.querySelector("#usbRescanInlineBtn")?.addEventListener("click", () => triggerManualUsbScan());
  banner.querySelector("#usbDismissBtn")?.addEventListener("click", () => {
    state.usbDismissedKeys.add(active.device_key);
    renderUsbBanner();
  });

  banner.querySelector("#usbAutoSearchToggle")?.addEventListener("change", async (e) => {
    state.usbAutoSearch = Boolean(e.target.checked);
    try {
      await api("/api/settings", {
        method: "PATCH",
        body: JSON.stringify({ usb_auto_search: state.usbAutoSearch ? "on" : "off" }),
      });
      toast(
        state.usbAutoSearch
          ? "Auto-lancement Écran activé au branchement USB"
          : "Mode bandeau 1 clic (Option A) activé",
        "ok"
      );
    } catch {
      // keep local state even if PATCH fails
    }
  });
}

function handleUsbPayload(payload) {
  if (!payload || !Array.isArray(payload.devices)) return;
  const prevKeys = new Set((state.usbDevices || []).map((d) => d.device_key));
  const currentKeys = new Set(payload.devices.map((d) => d.device_key));

  for (const k of Array.from(state.usbDismissedKeys)) {
    if (!currentKeys.has(k)) state.usbDismissedKeys.delete(k);
  }
  if (state.usbLastAutoLaunchedKey && !currentKeys.has(state.usbLastAutoLaunchedKey)) {
    state.usbLastAutoLaunchedKey = null;
  }

  state.usbDevices = payload.devices;
  state.usbDiagnostics = payload.diagnostics || {};
  renderUsbBanner();

  const newlyExact = payload.devices.find(
    (d) =>
      d.confidence === "exact" &&
      (payload.change === "attached" || payload.change === "updated") &&
      (!prevKeys.has(d.device_key) || d.device_key !== state.usbLastAutoLaunchedKey)
  );
  if (newlyExact && (payload.change === "attached" || payload.change === "updated")) {
    if (state.usbAutoSearch && state.usbLastAutoLaunchedKey !== newlyExact.device_key) {
      state.usbLastAutoLaunchedKey = newlyExact.device_key;
      toast(`📱 ${newlyExact.model} détecté — lancement du devis…`, "ok");
      launchUsbPartQuote(newlyExact, "écran");
    } else if (!prevKeys.has(newlyExact.device_key)) {
      toast(`📱 Téléphone détecté : ${newlyExact.model}`, "ok");
    }
  }
}

let usbChannel = null;
let usbChannelWired = false;
let usbReconnectTimer = null;
let usbLeaderRelease = null;
let usbLockQueued = false;
let usbLockWanted = false;

function ensureUsbChannel() {
  if (!usbChannel && typeof BroadcastChannel !== "undefined") {
    try {
      usbChannel = new BroadcastChannel("station_m_usb_v1");
    } catch {
      usbChannel = null;
    }
  }
  if (usbChannel && !usbChannelWired) {
    usbChannelWired = true;
    usbChannel.onmessage = (ev) => {
      if (ev.data && ev.data.type === "usb_devices" && ev.data.payload) {
        handleUsbPayload(ev.data.payload);
      }
    };
  }
  return usbChannel;
}

function broadcastUsbPayload(payload) {
  const ch = ensureUsbChannel();
  if (ch && payload) {
    try {
      ch.postMessage({ type: "usb_devices", payload });
    } catch {
      // ignore closed channel
    }
  }
}

function closeUsbEventSource() {
  if (usbReconnectTimer) {
    clearTimeout(usbReconnectTimer);
    usbReconnectTimer = null;
  }
  if (state.usbEventSource) {
    state.usbEventSource.close();
    state.usbEventSource = null;
  }
}

function releaseUsbLeader() {
  usbLockWanted = false;
  closeUsbEventSource();
  if (usbLeaderRelease) {
    const rel = usbLeaderRelease;
    usbLeaderRelease = null;
    rel();
  }
}

async function fetchUsbSnapshotOnce() {
  try {
    const snap = await api("/api/usb/devices", { timeoutMs: 4000 });
    if (snap) handleUsbPayload(snap);
  } catch {
    // non-fatal initial snapshot miss
  }
}

function openDirectUsbEventSource({ asLeader = false } = {}) {
  closeUsbEventSource();
  if (document.hidden) return;
  try {
    const es = new EventSource("/api/usb/stream");
    state.usbEventSource = es;
    es.addEventListener("usb_devices", (ev) => {
      try {
        const parsed = JSON.parse(ev.data);
        handleUsbPayload(parsed);
        broadcastUsbPayload(parsed);
      } catch {
        // ignore malformed chunk
      }
    });
    es.onerror = () => {
      es.close();
      if (state.usbEventSource === es) state.usbEventSource = null;
      if (!document.hidden && (!asLeader || usbLeaderRelease)) {
        usbReconnectTimer = setTimeout(() => {
          usbReconnectTimer = null;
          if (!document.hidden && (!asLeader || usbLeaderRelease)) {
            openDirectUsbEventSource({ asLeader });
          }
        }, 4500);
      }
    };
  } catch {
    // EventSource unavailable
  }
}

function connectUsbStream() {
  ensureUsbChannel();
  if (document.hidden) {
    releaseUsbLeader();
    return;
  }
  usbLockWanted = true;
  if (typeof navigator !== "undefined" && navigator.locks && typeof navigator.locks.request === "function") {
    fetchUsbSnapshotOnce();
    if (usbLockQueued || state.usbEventSource) return;
    usbLockQueued = true;
    navigator.locks
      .request("station_m_usb_sse_leader_v1", async () => {
        try {
          if (!usbLockWanted || document.hidden) return;
          await new Promise((resolve) => {
            usbLeaderRelease = resolve;
            openDirectUsbEventSource({ asLeader: true });
          });
        } finally {
          usbLeaderRelease = null;
          usbLockQueued = false;
        }
      })
      .catch(() => {
        usbLeaderRelease = null;
        usbLockQueued = false;
      });
    return;
  }
  openDirectUsbEventSource({ asLeader: false });
}

async function triggerManualUsbScan() {
  const btn = $("#usbDetectBtn");
  if (btn) btn.classList.add("scanning");
  state.usbDismissedKeys.clear();
  try {
    const res = await api("/api/usb/scan", { method: "POST", timeoutMs: 8000 });
    handleUsbPayload(res);
    broadcastUsbPayload(res);
    const devs = res.devices || [];
    if (!devs.length) {
      toast("Aucun smartphone détecté en USB (vérifiez le câble data)", "");
    } else if (devs[0].confidence === "exact") {
      toast(`📱 Détecté : ${devs[0].model} (${devs[0].probe_ms || 0} ms)`, "ok");
    } else {
      toast(`🔒 ${devs[0].brand} détecté — déverrouillez ou utilisez le mode Récupération / Fastboot`, "");
    }
  } catch (err) {
    toast(err.message || "Erreur lors du scan USB", "err");
  } finally {
    if (btn) btn.classList.remove("scanning");
  }
}

/* ── 4-Part "Tout chiffrer" Multi-Tier Overview Controller ──────────────────── */

function toggleMultiPartTierInCart(partCat, qualityTier) {
  const partData = state.multiPartData[partCat];
  if (!partData || !Array.isArray(partData.tiers)) return;
  const tier = partData.tiers.find((t) => t.quality_tier === qualityTier);
  if (!tier || !canQuote(tier)) return;

  const qKey = partData.query_key || `${partData.part_label}:${partData.device_model}`;
  const item = {
    id: `${qKey}::${tier.quality_tier}`,
    query_key: qKey,
    part_label: partData.part_label || "Pièce",
    device_model: partData.device_model || state.multiPartModel,
    quality_tier: tier.quality_tier,
    quality_label: tier.short_label || tier.label,
    client_price_ttc: Number(tier.client_price_ttc || 0),
    minimum_price_ttc: repairFloor(tier),
    original_price_ttc: Number(tier._auto_client_price_ttc ?? tier.client_price_ttc ?? 0),
    cost_ttc: Number(tier.cost_ttc || 0),
    shipping_ttc: Number(tier.shipping_ttc || 0),
    warranty_reserve_eur: Number(tier.warranty_reserve_eur || 0),
    median_ht: Number(tier.median_supplier_ht || 0),
  };

  const existingIdx = state.cart.findIndex((c) => c.query_key === qKey);
  if (existingIdx >= 0) {
    if (state.cart[existingIdx].quality_tier === tier.quality_tier) {
      state.cart.splice(existingIdx, 1);
      toast(`Retiré du panier : ${item.part_label} (${item.quality_label})`, "");
    } else {
      state.cart[existingIdx] = item;
      toast(`Gamme mise à jour : ${item.part_label} (${item.quality_label})`, "ok");
    }
  } else {
    state.cart.push(item);
    toast(`Ajouté au panier : ${item.part_label} (${item.quality_label})`, "ok");
  }

  saveCartToStorage();
  renderRepairCart();
  pulseRepairCartDock();
  renderMultiPartGrid();
}

function renderMultiPartGrid() {
  const grid = $("#multiPartGrid");
  if (!grid) return;

  const order = Object.keys(state.multiPartData);
  const labels = {
    ecran: "Écran",
    batterie: "Batterie",
    connecteur: "Connecteur de charge",
    vitre_arriere: "Vitre arrière",
  };

  grid.innerHTML = order
    .map((cat) => {
      const p = state.multiPartData[cat];
      const title = (p && p.part_label) || labels[cat];
      const tiers = (p && Array.isArray(p.tiers) ? p.tiers : []).slice().sort((a, b) => (a.rank || 9) - (b.rank || 9));
      const isDone = Boolean(p && p.done);
      const compSup = Number((p && p.completed_suppliers) || 0);
      const totSup = Number((p && p.total_suppliers) || 0);
      const statusBadge = !p
        ? `<span class="pill pill-neutral">En attente…</span>`
        : !isDone
        ? `<span class="pill pill-accent">${totSup > 0 ? `Fournisseurs ${compSup}/${totSup}…` : "Recherche…"}</span>`
        : tiers.length
        ? `<span class="pill pill-green">${tiers.length} gamme${tiers.length > 1 ? "s" : ""}</span>`
        : `<span class="pill pill-neutral">0 offre</span>`;

      let bodyHtml = "";
      if (!p || (!isDone && !tiers.length)) {
        bodyHtml = `<div class="mp-empty">${
          totSup > 0 ? `Interrogation des fournisseurs (${compSup}/${totSup})…` : "Interrogation des fournisseurs B2B…"
        }</div>`;
      } else if (!tiers.length) {
        bodyHtml = `<div class="mp-empty">Aucune offre disponible pour cette pièce.</div>`;
      } else {
        bodyHtml = `<div class="mp-tiers-list">${tiers
          .map((t) => {
            if (t.unavailable) return `<div class="mp-tier-row tech-only">${esc(t.short_label)} · rupture · hors devis</div>`;
            if (!canQuote(t)) return '<div class="mp-tier-row tech-only">Qualité à vérifier · hors devis</div>';
            const isRec = t.recommended;
            const badgeCls =
              isRec
                ? "pill-gold"
                : t.badge === "Officiel"
                ? "pill-green"
                : t.badge === "Dalle origine"
                ? "pill-accent"
                : "pill-neutral";
            const netVal = t.net_margin_ttc !== undefined ? Number(t.net_margin_ttc) : Number(t.margin_ttc || 0);
            const lowCls = netVal < 15 ? "low" : "";
            const inCart = state.cart.some(
              (c) => c.query_key === p.query_key && c.quality_tier === t.quality_tier
            );
            return `
              <div class="mp-tier-row ${isRec ? "recommended" : ""}">
                <div class="mp-tier-info">
                  <div class="mp-tier-name">
                    <span>${esc(t.short_label || t.label)}</span>
                    <span class="pill ${badgeCls}" style="font-size:10px; padding:1px 6px;">${esc(t.badge)}</span>
                  </div>
                  <div class="mp-tier-margin tech-only ${lowCls}">
                    Net : ${netVal >= 0 ? "+" : ""}${fmtEurExact(netVal)} · Méd. TTC ${fmtEurExact(t.median_supplier_ttc)}
                  </div>
                </div>
                <div class="mp-tier-right">
                  <span class="mp-tier-price mono">${fmtEur(t.client_price_ttc)}</span>
                  <button type="button" class="mp-cart-btn ${inCart ? "in-cart" : ""}" data-mp-cart-cat="${esc(cat)}" data-mp-cart-tier="${esc(t.quality_tier)}" title="${inCart ? "Retirer du panier" : "Ajouter au panier multi-pièces"}">
                    ${inCart ? "✓" : "+ Panier"}
                  </button>
                </div>
              </div>
            `;
          })
          .join("")}</div>`;
      }

      const detailBtn =
        p && p.query
          ? `<button type="button" class="btn btn-sm" data-mp-detail="${esc(p.query)}" data-mp-part="${esc(cat)}">Détails ↗</button>`
          : "";

      return `
        <article class="mp-card">
          <div class="mp-card-head">
            <span class="mp-card-title">${esc(title)}</span>
            <div style="display:flex; align-items:center; gap:6px;">
              ${isDone ? `<span class="pill pill-neutral tech-only">${esc(searchOrigin(p))}</span>` : ""}
              ${statusBadge}
              ${detailBtn}
            </div>
          </div>
          ${bodyHtml}
        </article>
      `;
    })
    .join("");

  grid.querySelectorAll("[data-mp-cart-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      toggleMultiPartTierInCart(btn.dataset.mpCartCat, btn.dataset.mpCartTier);
    });
  });

  grid.querySelectorAll("[data-mp-detail]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const partMap = {
        ecran: "écran",
        batterie: "batterie",
        connecteur: "connecteur de charge",
        vitre_arriere: "vitre arrière",
      };
      setSelectedPart(partMap[btn.dataset.mpPart] || "écran");
      startSearch(btn.dataset.mpDetail);
    });
  });
}

function startMultiPartQuote(modelName, brandHint = "", forceRefresh = false) {
  if (forceRefresh && refreshLocked()) return;
  const clean = (modelName || "").trim();
  if (clean.length < 2) return;

  switchTab("search");
  closeActiveStream();
  closeMultiPartStream();
  renderIpadDisplayOptions(null);
  setHasSearchResults(true);
  setFiltersOpen(false);
  setSessionsDrawerOpen(false);

  if (brandHint) setSelectedBrand(_brandPillValue(brandHint));
  $("#searchInput").value = clean;
  updateClearButton();
  loadDeviceVisual(clean);

  state.multiPartModel = clean;
  state.multiPartData = {};
  $("#streamBar").style.display = "none";
  $("#resultsContainer").innerHTML = "";
  const sec = $("#multiPartSection");
  if (sec) {
    sec.style.display = "block";
    setTimeout(() => {
      const top = sec.getBoundingClientRect().top;
      if (top < 0 || top > window.innerHeight - 160) {
        sec.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    }, 60);
  }
  $("#multiPartTitle").textContent = clean.toUpperCase();
  $("#multiPartStatusPill").textContent = "Recherche des pièces en cours…";
  $("#multiPartStatusPill").className = "pill pill-accent";
  renderMultiPartGrid();

  const modeParam = $("#modeSelect").value || "auto";
  const url = `/api/search/multi-part/stream?model=${encodeURIComponent(clean)}&mode=${encodeURIComponent(modeParam)}&refresh=${forceRefresh ? "true" : "false"}`;
  const es = new EventSource(url);
  state.multiPartSource = es;
  refreshControl.manual = forceRefresh;
  updateRefreshButtons();

  es.addEventListener("multi_meta", (ev) => {
    const data = JSON.parse(ev.data);
    if (data.model) {
      state.multiPartModel = data.model;
      $("#multiPartTitle").textContent = data.model.toUpperCase();
    }
    (data.parts || []).forEach((p) => {
      state.multiPartData[p.part_category] = {
        ...p,
        tiers: [],
        done: false,
      };
    });
    renderMultiPartGrid();
    if (data.query_issue) $("#multiPartGrid").textContent = data.query_issue;
  });

  es.addEventListener("part_update", (ev) => {
    const data = JSON.parse(ev.data);
    state.multiPartData[data.part_category] = data;
    const parts = Object.values(state.multiPartData);
    const doneCnt = parts.filter((part) => part.done).length;
    $("#multiPartStatusPill").textContent = `${doneCnt}/${parts.length} pièces analysées`;
    renderMultiPartGrid();
  });

  es.addEventListener("multi_done", () => {
    const parts = Object.keys(state.multiPartData).length;
    const origins = new Set(Object.values(state.multiPartData).map(searchOrigin));
    const origin = origins.size === 1 ? [...origins][0] : "Sources mixtes";
    $("#multiPartStatusPill").textContent = parts ? `${parts}/${parts} pièces prêtes · ${origin}` : "Recherche à préciser";
    $("#multiPartStatusPill").className = parts ? "pill pill-green" : "pill pill-amber";
    closeMultiPartStream();
    loadSuppliers();
    loadQuickAccess();
    if (state.activeTab === "history") loadHistoryAndCache();
  });

  es.onerror = () => {
    $("#multiPartStatusPill").textContent = "Analyse terminée";
    closeMultiPartStream();
  };
}

async function loadQuickAccess() {
  const row = $("#quickAccessRow");
  if (!row) return;
  try {
    const items = await api("/api/quick-access?days=90&limit=5");
    if (!Array.isArray(items) || items.length === 0) return;

    const hasRealStats = items.some((it) => !it.is_default && it.search_count > 0);
    const labelText = hasRealStats ? "Recherches fréquentes" : "Accès rapide";
    row.innerHTML =
      `<span class="chip-label">${labelText}</span>` +
      items
        .map((it) => {
          const badge =
            !it.is_default && it.search_count > 0
              ? `<span class="chip-count" title="${it.search_count} recherche${it.search_count > 1 ? "s" : ""} sur les 90 derniers jours">×${it.search_count}</span>`
              : "";
          return `
            <button type="button" class="chip chip-example"
              data-part="${esc(it.part_value || "écran")}"
              data-brand="${esc(it.brand || "")}"
              data-model="${esc(it.device_model || "")}"
              data-query="${esc(it.raw_query || "")}">
              ${esc(it.label)}${badge}
            </button>
          `;
        })
        .join("");

    row.querySelectorAll(".chip-example").forEach((btn) => {
      btn.addEventListener("click", () => {
        const partVal = btn.dataset.part || "écran";
        if (partVal === "autre") {
          setSelectedPart("autre");
          $("#customPartInput").value = "";
        } else {
          setSelectedPart(partVal);
        }
        setSelectedBrand(btn.dataset.brand || "");
        if (btn.dataset.model) {
          $("#searchInput").value = btn.dataset.model;
          updateClearButton();
          if (Object.values(IPAD_DISPLAY_PARTS).some((label) => normMatch(label) === normMatch(partVal))) {
            startSearch(btn.dataset.query);
          } else {
            submitSegmentedSearch();
          }
        } else if (btn.dataset.query) {
          startSearch(btn.dataset.query);
        }
      });
    });
  } catch {
    // Non-fatal on offline/startup glitch
  }
}

(async function init() {
  loadCartFromStorage();
  wireEvents();
  await Promise.all([loadSettings(), loadSuppliers(), loadQuickAccess(), loadIpadCatalog()]);
  renderRepairCart();
  connectUsbStream();
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") loadSuppliers();
  });
  setInterval(() => {
    if (document.visibilityState === "visible") loadSuppliers();
  }, 60000);
})();
