/**
 * ╔══════════════════════════════════════════════════════════════════╗
 * ║  tcl-route-card — Calculateur d'itinéraire TCL (Lyon)   v4.0.2   ║
 * ╚══════════════════════════════════════════════════════════════════╝
 *
 * Affiche l'heure d'arrivée estimée à une destination TCL si l'on part
 * Maintenant ou dans +X minutes (+5, +10, +15, +30, +1 h, ou curseur libre
 * jusqu'à +2 h via le service local `tcl.plan_route`).
 *
 * Design natif Home Assistant (clair & sombre), police Inter,
 * pictogrammes officiels TCL (tcl.fr) avec repli pastille colorée.
 */

"use strict";

const ROUTE_CARD_VERSION = "4.0.3";
console.info(
  `%c TCL-ROUTE-CARD %c v${ROUTE_CARD_VERSION} `,
  "background:#E2001A;color:#fff;font-weight:700;border-radius:3px 0 0 3px",
  "background:#1f2328;color:#fff;font-weight:600;border-radius:0 3px 3px 0"
);

/* Chargement unique et discret de la police Inter */
function ensureInterFont() {
  if (typeof document === "undefined" || !document.head) return;
  if (document.getElementById("tcl-inter-font")) return;
  const link = document.createElement("link");
  link.id = "tcl-inter-font";
  link.rel = "stylesheet";
  link.href =
    "https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap";
  document.head.appendChild(link);
}
ensureInterFont();

const ROUTE_FALLBACK_COLORS = {
  A: "#E03389", B: "#0075BC", C: "#F59B00", D: "#009E49",
  F1: "#8AB927", F2: "#8AB927",
  T1: "#8C368C", T2: "#8C368C", T3: "#8C368C", T4: "#8C368C",
  T5: "#8C368C", T6: "#8C368C", T7: "#8C368C", T8: "#8C368C",
  T9: "#8C368C", T10: "#8C368C", RX: "#B61B29",
};

const ROUTE_ICON_URL = (code) =>
  `https://www.tcl.fr/themes/custom/sytral_theme/img/lignes/${encodeURIComponent(
    String(code || "").toUpperCase()
  )}.svg`;

const ROUTE_DEFAULTS = {
  title: "",
  compact: false,
  line_icon: "official", // official | badge
  default_offset: 0,
  offsets: [0, 5, 10, 15, 30, 60],
  show_offsets: true,
  show_slider: true,
  show_steps: true,
  show_alternatives: true,
  show_alerts: true,
  show_refresh: true,
};

const rEsc = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
  );

const rHhmm = (isoOrDate) => {
  const d = isoOrDate instanceof Date ? isoOrDate : new Date(isoOrDate);
  if (Number.isNaN(d.getTime())) return "--:--";
  return d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
};

const rLineColor = (code, explicit) =>
  explicit || ROUTE_FALLBACK_COLORS[String(code || "").toUpperCase()] || "#5c6670";

const rFormatOffset = (m) => {
  if (!m) return "Maintenant";
  if (m < 60) return `+${m} min`;
  const h = Math.floor(m / 60);
  const rem = m % 60;
  return rem ? `+${h}h${String(rem).padStart(2, "0")}` : `+${h}h`;
};

const rAlertLevel = (a) => {
  const t = String(a?.type || "").trim().toLowerCase();
  if (t.includes("majeure")) return 3;
  if (t.startsWith("perturbation")) return 2;
  if (t.startsWith("information")) return 0;
  return 1;
};

/** Pictogramme officiel TCL (SVG tcl.fr) avec repli pastille colorée. */
function routeLineIconHtml(mode, code, color, size = "md") {
  if (!code) return "";
  const cls = size === "sm" ? "sm" : "";
  const badge = `<span class="lbadge ${cls}" style="background:${rEsc(color)}${
    mode === "official" ? ";display:none" : ""
  }">${rEsc(code)}</span>`;
  if (mode !== "official") return badge;
  return `<img class="licon ${cls}" alt="${rEsc(code)}" referrerpolicy="no-referrer"
      src="${rEsc(ROUTE_ICON_URL(code))}"
      onerror="this.style.display='none';this.nextElementSibling.style.display='inline-flex'"
    >${badge}`;
}

const ICON_WALK = `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor"
  d="M13.5 5.5a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM9.8 8.9 7 23h2.1l1.8-8 2.1 2v6h2v-7.5l-2.1-2 .6-3C14.8 12 16.8 13 19 13v-2c-1.9 0-3.5-1-4.3-2.4l-1-1.6a2.1 2.1 0 0 0-1.7-1c-.3 0-.5.1-.8.1L6 8.3V13h2V9.6l1.8-.7Z"/></svg>`;

const ICON_REFRESH = `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor"
  d="M17.65 6.35A7.95 7.95 0 0 0 12 4a8 8 0 1 0 7.75 10h-2.1A6 6 0 1 1 12 6c1.66 0 3.14.69 4.22 1.78L13 11h7V4l-2.35 2.35Z"/></svg>`;

const ICON_ALERT = `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor"
  d="M12 2 1 21h22L12 2Zm1 15h-2v2h2v-2Zm0-7h-2v5h2v-5Z"/></svg>`;

const ICON_CHEVRON = `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor"
  d="M7.41 8.59 12 13.17l4.59-4.58L18 10l-6 6-6-6 1.41-1.41Z"/></svg>`;

const ICON_RT = `<svg class="rt-icon" viewBox="0 0 16 16" aria-label="Temps réel"><path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"
  d="M3 13 A10 10 0 0 1 13 3 M3 8.4 A5.4 5.4 0 0 1 8.4 3"/><circle cx="3.6" cy="12.4" r="1.8" fill="currentColor"/></svg>`;

/* ────────────────────────── La carte itinéraire ────────────────────────── */

class TclRouteCard extends HTMLElement {
  static getConfigElement() {
    return document.createElement("tcl-route-card-editor");
  }

  static getStubConfig(hass) {
    const first = Object.values(hass?.states || {}).find(
      (s) => s.attributes?.tcl_route === true
    );
    return first ? { entities: [first.entity_id] } : {};
  }

  constructor() {
    super();
    this._trackedStates = new Map();
    this._selectedEntityId = null;
    this._offsetMin = 0;
    this._selectedAltIdx = 0;
    this._viewingDirect = false;
    this._customResult = null;
    this._customKey = null;
    this._loadingCustom = false;
    this._alertsOpen = false;
    this._stepsExpanded = false;
    this._refreshing = false;
    this._raf = null;
    this._planDeb = null;
    this._tickTimer = null;
    this._onVis = () => {
      if (document.hidden) {
        clearInterval(this._tickTimer);
        this._tickTimer = null;
      } else {
        this._startTick();
        this._scheduleRender();
      }
    };
  }

  _startTick() {
    if (this._tickTimer || (typeof document !== "undefined" && document.hidden)) return;
    this._tickTimer = setInterval(() => this._scheduleRender(), 15000);
  }

  setConfig(config) {
    this._config = { ...ROUTE_DEFAULTS, ...config };
    this._offsetMin = Math.max(0, Number(this._config.default_offset) || 0);
    this._selectedAltIdx = 0;
    this._customResult = null;
    this._customKey = null;
    this._trackedStates.clear();
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    if (this._hass) this._scheduleRender();
  }

  set hass(hass) {
    const prev = this._hass;
    this._hass = hass;
    if (!prev || this._hasRelevantStateChange(hass)) {
      this._scheduleRender();
    }
  }

  connectedCallback() {
    ensureInterFont();
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    document.addEventListener("visibilitychange", this._onVis);
    this._startTick();
    this._scheduleRender();
  }

  disconnectedCallback() {
    document.removeEventListener("visibilitychange", this._onVis);
    clearInterval(this._tickTimer);
    this._tickTimer = null;
    if (this._raf) cancelAnimationFrame(this._raf);
    clearTimeout(this._planDeb);
  }

  getCardSize() {
    return this._config?.compact ? 4 : 6;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  _scheduleRender() {
    if (this._raf) return;
    this._raf = requestAnimationFrame(() => {
      this._raf = null;
      this._render();
    });
  }

  _hasRelevantStateChange(hass) {
    if (!this._config || !hass?.states) return true;
    const explicit = this._config.entities
      ? this._config.entities
      : this._config.entity
        ? [this._config.entity]
        : null;

    if (explicit) {
      let changed = this._trackedStates.size !== explicit.length;
      for (const id of explicit) {
        const st = hass.states[id];
        if (this._trackedStates.get(id) !== st) {
          this._trackedStates.set(id, st);
          changed = true;
        }
      }
      return changed;
    }

    let count = 0;
    let changed = false;
    for (const id in hass.states) {
      if (!id.startsWith("sensor.")) continue;
      const st = hass.states[id];
      if (st?.attributes?.tcl_route !== true) continue;
      count++;
      if (this._trackedStates.get(id) !== st) changed = true;
    }
    if (changed || count !== this._trackedStates.size) {
      this._trackedStates.clear();
      for (const id in hass.states) {
        if (!id.startsWith("sensor.")) continue;
        const st = hass.states[id];
        if (st?.attributes?.tcl_route === true) {
          this._trackedStates.set(id, st);
        }
      }
      return true;
    }
    return false;
  }

  _entities() {
    if (!this._hass) return [];
    const ids = this._config.entities
      ? this._config.entities
      : this._config.entity
        ? [this._config.entity]
        : null;
    if (ids) return ids.map((id) => this._hass.states[id]).filter(Boolean);
    return Object.values(this._hass.states).filter(
      (s) => s.entity_id.startsWith("sensor.") && s.attributes?.tcl_route === true
    );
  }

  _isCatchableNow(journey, walkOriginMin, nowMs) {
    if (!journey) return false;
    const firstLeg = (journey.etapes || []).find((e) => e.type === "transit");
    if (firstLeg?.heure_depart) {
      const depMs = new Date(firstLeg.heure_depart).getTime();
      if (!Number.isNaN(depMs)) {
        const minWalkMs = Math.max(0, Number(walkOriginMin) || 0) * 60000;
        // Tolérance de 20 s pour éviter un basculement trop brusque à la seconde
        if (depMs < nowMs + minWalkMs - 20000) return false;
      }
    }
    if (journey.depart_conseille) {
      const leaveMs = new Date(journey.depart_conseille).getTime();
      if (!Number.isNaN(leaveMs) && leaveMs < nowMs - 20000) return false;
    }
    return true;
  }

  _firstTransitDepartureMs(journey) {
    const leg = (journey?.etapes || []).find((e) => e.type === "transit");
    if (!leg?.heure_depart) return null;
    const ms = new Date(leg.heure_depart).getTime();
    return Number.isNaN(ms) ? null : ms;
  }

  _resolveView(entity, nowMs = Date.now()) {
    const attrs = entity.attributes || {};
    const itineraries = attrs.itineraires || [];
    const scenarios = attrs.scenarios || [];
    const walkOrigin = Number(attrs.marche_depart) || 0;
    const offset = this._offsetMin;

    if (offset === 0) {
      // Filtre côté client les trajets dont le départ conseillé est désormais dépassé
      const catchable = [];
      let missedDirect = null;
      for (const it of itineraries) {
        if (this._isCatchableNow(it, walkOrigin, nowMs)) {
          catchable.push(it);
        } else if (!missedDirect) {
          const depMs = this._firstTransitDepartureMs(it);
          if (depMs && depMs > nowMs + 30000) missedDirect = it;
        }
      }
      const list = catchable.length ? catchable : itineraries;

      // Prochain départ direct depuis la station (si plus tôt que le trajet réaliste)
      let directStation = attrs.prochain_direct || missedDirect || null;
      if (directStation) {
        const dMs = this._firstTransitDepartureMs(directStation);
        const rMs = this._firstTransitDepartureMs(list[0]);
        if (!dMs || dMs <= nowMs + 30000 || (rMs && dMs >= rMs)) {
          directStation = null;
        }
      }

      if (this._viewingDirect && directStation) {
        return {
          journey: directStation,
          alternatives: list,
          selectedIdx: -1,
          directStation,
          viewingDirect: true,
          source: "direct",
        };
      }

      const idx = Math.min(this._selectedAltIdx, Math.max(0, list.length - 1));
      return {
        journey: list[idx] || null,
        alternatives: list,
        selectedIdx: idx,
        directStation,
        viewingDirect: false,
        source: "cached",
      };
    }

    const exactScenario = scenarios.find((s) => Number(s.offset_min) === offset);
    if (exactScenario) {
      return {
        journey: exactScenario,
        alternatives: [],
        selectedIdx: 0,
        directStation: null,
        viewingDirect: false,
        source: "scenario",
      };
    }

    const key = `${entity.entity_id}|${offset}`;
    if (this._customKey === key && this._customResult) {
      const list = this._customResult.itineraires || [];
      const idx = Math.min(this._selectedAltIdx, Math.max(0, list.length - 1));
      return {
        journey: list[idx] || null,
        alternatives: list,
        selectedIdx: idx,
        directStation: null,
        viewingDirect: false,
        source: "live",
      };
    }

    const nearest = scenarios.reduce(
      (best, sc) =>
        !best ||
        Math.abs(sc.offset_min - offset) < Math.abs(best.offset_min - offset)
          ? sc
          : best,
      null
    );
    return {
      journey: nearest || itineraries[0] || null,
      alternatives: [],
      selectedIdx: 0,
      directStation: null,
      viewingDirect: false,
      source: "pending",
    };
  }

  _setOffset(minutes) {
    const val = Math.max(0, Math.min(180, Math.round(Number(minutes) || 0)));
    if (val === this._offsetMin) return;
    this._offsetMin = val;
    this._selectedAltIdx = 0;

    const entity = this._currentEntity();
    if (!entity) {
      this._scheduleRender();
      return;
    }

    const scenarios = entity.attributes?.scenarios || [];
    const hasPrecomputed =
      val === 0 || scenarios.some((s) => Number(s.offset_min) === val);
    if (hasPrecomputed) {
      clearTimeout(this._planDeb);
      this._loadingCustom = false;
      this._scheduleRender();
      return;
    }

    this._loadingCustom = true;
    this._scheduleRender();
    clearTimeout(this._planDeb);
    this._planDeb = setTimeout(() => this._fetchCustomOffset(entity, val), 220);
  }

  async _fetchCustomOffset(entity, offsetMin) {
    if (!this._hass) return;
    const attrs = entity.attributes || {};
    const key = `${entity.entity_id}|${offsetMin}`;
    try {
      const resp = await this._hass.callWS({
        type: "call_service",
        domain: "tcl",
        service: "plan_route",
        service_data: {
          origin: attrs.depart,
          destination: attrs.arrivee_station,
          depart_in_minutes: offsetMin,
          walk_origin: Number(attrs.marche_depart) || 0,
          walk_destination: Number(attrs.marche_arrivee) || 0,
          max_transfers: Number(attrs.correspondances_max ?? 3),
          count: 3,
        },
        return_response: true,
      });
      if (this._offsetMin === offsetMin) {
        this._customKey = key;
        this._customResult = resp?.response || resp || null;
      }
    } catch (_err) {
      // Conserve l'estimation la plus proche
    } finally {
      this._loadingCustom = false;
      this._scheduleRender();
    }
  }

  async _triggerRefresh(ev) {
    if (ev) ev.stopPropagation();
    if (!this._hass || this._refreshing) return;
    const entity = this._currentEntity();
    if (!entity) return;
    this._refreshing = true;
    this._customResult = null;
    this._scheduleRender();
    try {
      await this._hass.callService("tcl", "refresh", {
        entity_id: [entity.entity_id],
      });
    } catch (_err) {
      // Silencieux
    } finally {
      setTimeout(() => {
        this._refreshing = false;
        this._scheduleRender();
      }, 650);
    }
  }

  _currentEntity() {
    const entities = this._entities();
    if (!entities.length) return null;
    const found = entities.find((e) => e.entity_id === this._selectedEntityId);
    return found || entities[0];
  }

  _moreInfo(entityId) {
    if (!entityId) return;
    this.dispatchEvent(
      new CustomEvent("hass-more-info", {
        detail: { entityId },
        bubbles: true,
        composed: true,
      })
    );
  }

  /* ---------- rendu ---------- */

  _render() {
    if (!this._hass || !this.shadowRoot || !this._config) return;
    const c = this._config;
    const entities = this._entities();

    if (!entities.length) {
      this.shadowRoot.innerHTML = `<style>${ROUTE_CSS}</style>
        <ha-card><div class="empty">Aucun itinéraire TCL configuré.<br>
        Ajoutez une entrée <b>Itinéraire (A → B)</b> dans Paramètres → Appareils et services → TCL Lyon.</div></ha-card>`;
      return;
    }

    const entity = this._currentEntity();
    this._selectedEntityId = entity.entity_id;
    const attrs = entity.attributes || {};
    const view = this._resolveView(entity);
    const j = view.journey;
    const alerts = c.show_alerts ? attrs.alertes || [] : [];
    const iconMode = c.line_icon || "official";

    const destTabs =
      entities.length > 1
        ? `<div class="dest-tabs">${entities
            .map((e) => {
              const lbl =
                e.attributes?.nom ||
                `${e.attributes?.depart || ""} → ${e.attributes?.arrivee_station || e.entity_id}`;
              return `<button type="button" class="dtab ${
                e.entity_id === entity.entity_id ? "active" : ""
              }" data-ent="${rEsc(e.entity_id)}">${rEsc(lbl)}</button>`;
            })
            .join("")}</div>`
        : "";

    const routeName =
      attrs.nom || `${attrs.depart || "?"} → ${attrs.arrivee_station || "?"}`;
    const routeSub = `${attrs.depart || "?"} → ${attrs.arrivee_station || "?"}`;

    // Bloc principal (arrivée + durée + chaîne des lignes)
    let heroHtml = "";
    if (!attrs.pret && !j) {
      heroHtml = `<div class="status-box">Préparation des horaires TCL en cours…</div>`;
    } else if (attrs.erreur) {
      heroHtml = `<div class="status-box err">${rEsc(attrs.erreur)}</div>`;
    } else if (!j) {
      heroHtml = `<div class="status-box">Aucun itinéraire disponible pour cet horaire.</div>`;
    } else {
      const arrivalStr = rHhmm(j.arrivee);
      const leaveStr = rHhmm(j.depart_conseille);
      const reqStr = rHhmm(j.depart_demande);

      const transfersLbl =
        j.correspondances === 0
          ? "Direct"
          : j.correspondances === 1
            ? "1 correspondance"
            : `${j.correspondances} correspondances`;

      const delayBadge =
        Number(j.retard) >= 2
          ? `<span class="delay-tag">+${Number(j.retard)} min</span>`
          : "";
      const rtTag = j.temps_reel
        ? `<span class="rt-tag" title="Recoupé avec le temps réel TCL">${ICON_RT}</span>`
        : "";

      let leaveLine = "";
      const walkOrigin = Number(attrs.marche_depart) || 0;
      if (view.viewingDirect) {
        const depMs = this._firstTransitDepartureMs(j);
        const inMin = depMs ? Math.max(0, Math.floor((depMs - Date.now()) / 60000)) : 0;
        leaveLine = `<span class="direct-warn">Départ direct station dans ${inMin} min</span> <span class="muted">(trop juste avec ${walkOrigin} min de marche)</span>`;
      } else if (this._offsetMin === 0) {
        const leaveMs = j.depart_conseille ? new Date(j.depart_conseille).getTime() : NaN;
        const liveWait = Number.isNaN(leaveMs)
          ? j.attente_min
          : Math.max(0, Math.round((leaveMs - Date.now()) / 60000));
        leaveLine =
          liveWait > 0
            ? `Départ conseillé <b>${leaveStr}</b> <span class="muted">· dans ${liveWait} min</span>`
            : `<span class="leave-now">Partir maintenant</span> <span class="muted">(${leaveStr})</span>`;
      } else {
        leaveLine = `Départ <b>${reqStr}</b> <span class="muted">(${rFormatOffset(this._offsetMin)})</span> · conseillé <b>${leaveStr}</b>`;
      }

      // Chaîne visuelle des étapes clés (pictos officiels TCL + marche)
      const chainParts = [];
      for (const st of j.etapes || []) {
        if (st.type === "transit") {
          chainParts.push(
            routeLineIconHtml(iconMode, st.ligne, rLineColor(st.ligne, st.couleur))
          );
        } else if (st.type === "walk" && (st.duree_min || 0) > 0) {
          chainParts.push(
            `<span class="walk-chip" title="${rEsc(st.depart)} → ${rEsc(st.arrivee)}">${ICON_WALK}<span>${st.duree_min}</span></span>`
          );
        }
      }
      const chainHtml = chainParts.length
        ? `<div class="chain">${chainParts.join('<span class="chain-sep">›</span>')}</div>`
        : "";

      let directNoticeHtml = "";
      if (view.directStation) {
        const ds = view.directStation;
        const dMs = this._firstTransitDepartureMs(ds);
        const inMin = dMs ? Math.max(0, Math.floor((dMs - Date.now()) / 60000)) : 0;
        const dLeg = (ds.etapes || []).find((e) => e.type === "transit");
        const dTime = dLeg?.heure_depart ? rHhmm(dLeg.heure_depart) : rHhmm(ds.depart_conseille);
        if (view.viewingDirect) {
          directNoticeHtml = `<button type="button" class="direct-bar active">
            <span>Affichage sans temps de marche · <b>Revenir au trajet réaliste</b></span>
          </button>`;
        } else {
          directNoticeHtml = `<button type="button" class="direct-bar">
            <span>Départ plus tôt à la station : <b>${dTime}</b> (dans ${inMin} min → arrivée ${rHhmm(ds.arrivee)})</span>
          </button>`;
        }
      }

      heroHtml = `
        <div class="hero">
          <div class="hero-main">
            <div class="hero-label">Arrivée estimée${this._loadingCustom ? ' <span class="calc-tag">calcul…</span>' : ""}</div>
            <div class="hero-arrival">
              <span class="arrival-time">${arrivalStr}</span>
              ${rtTag}
              ${delayBadge}
            </div>
            <div class="hero-leave">${leaveLine}</div>
          </div>
          <div class="hero-meta">
            <div class="duration">${j.duree_min}<span> min</span></div>
            <div class="transfers">${transfersLbl}</div>
          </div>
        </div>
        ${chainHtml}
        ${directNoticeHtml}`;
    }

    // Barre « Si je pars... »
    const offsets =
      Array.isArray(c.offsets) && c.offsets.length
        ? c.offsets.map((n) => Number(n)).filter((n) => Number.isFinite(n) && n >= 0)
        : ROUTE_DEFAULTS.offsets;
    const pillsHtml = c.show_offsets
      ? `<div class="offset-track">${offsets
          .map(
            (m) =>
              `<button type="button" class="opill ${
                this._offsetMin === m ? "active" : ""
              }" data-off="${m}">${rEsc(rFormatOffset(m))}</button>`
          )
          .join("")}</div>`
      : "";

    const targetClock = rHhmm(new Date(Date.now() + this._offsetMin * 60000));
    const sliderHtml = c.show_slider
      ? `<div class="slider-row">
          <button type="button" class="step-btn" data-delta="-5" aria-label="Moins 5 minutes">−5</button>
          <input type="range" class="offset-slider" min="0" max="120" step="5" value="${Math.min(120, this._offsetMin)}" aria-label="Décalage de départ en minutes">
          <button type="button" class="step-btn" data-delta="5" aria-label="Plus 5 minutes">+5</button>
          <span class="slider-readout">${
            this._offsetMin === 0 ? "Maintenant" : `${targetClock} (+${this._offsetMin}m)`
          }</span>
        </div>`
      : "";

    // Timeline verticale des étapes
    const showSteps = c.show_steps && (!c.compact || this._stepsExpanded);
    const stepsHtml =
      j && (j.etapes || []).length
        ? showSteps
          ? `<div class="timeline">${j.etapes
              .map((st) => {
                if (st.type === "walk") {
                  const dist = st.distance_m ? ` · ${st.distance_m} m` : "";
                  return `<div class="leg walk">
                    <div class="leg-times"><span>${rHhmm(st.heure_depart)}</span></div>
                    <div class="leg-rail"><span class="rail-dot walk"></span><span class="rail-bar walk"></span></div>
                    <div class="leg-body">
                      <div class="leg-head">
                        <span class="walk-inline">${ICON_WALK}</span>
                        <span class="leg-title">Marche ${st.duree_min} min${dist}</span>
                      </div>
                      <div class="leg-sub">${rEsc(st.depart)} → ${rEsc(st.arrivee)}</div>
                    </div>
                  </div>`;
                }
                const color = rLineColor(st.ligne, st.couleur);
                const stopWord = st.arrets > 1 ? "arrêts" : "arrêt";
                const ret =
                  Number(st.retard) >= 2
                    ? `<span class="delay-tag sm">+${Number(st.retard)}</span>`
                    : "";
                return `<div class="leg transit" style="--leg-color:${rEsc(color)}">
                  <div class="leg-times">
                    <b>${rHhmm(st.heure_depart)}</b>
                    <span>${rHhmm(st.heure_arrivee)}</span>
                  </div>
                  <div class="leg-rail">
                    <span class="rail-dot"></span>
                    <span class="rail-bar"></span>
                    <span class="rail-dot end"></span>
                  </div>
                  <div class="leg-body">
                    <div class="leg-head">
                      ${routeLineIconHtml(iconMode, st.ligne, color, "sm")}
                      <span class="leg-title">${rEsc(st.depart)} → ${rEsc(st.arrivee)}</span>
                      ${ret}
                    </div>
                    <div class="leg-sub">Direction ${rEsc(st.direction)} · ${st.arrets} ${stopWord} · ${st.duree_min} min</div>
                  </div>
                </div>`;
              })
              .join("")}</div>`
          : `<button type="button" class="toggle-steps">Voir les ${j.etapes.length} étapes ${ICON_CHEVRON}</button>`
        : "";

    // Départs suivants
    const altsHtml =
      c.show_alternatives && view.alternatives.length > 1
        ? `<div class="alts">
            <div class="alts-title">Départs suivants</div>
            <div class="alts-row">${view.alternatives
              .slice(0, 4)
              .map(
                (alt, idx) => `<button type="button" class="alt-btn ${
                  idx === view.selectedIdx ? "active" : ""
                }" data-alt="${idx}">
                  <span class="alt-times">${rHhmm(alt.depart_conseille)} → ${rHhmm(alt.arrivee)}</span>
                  <span class="alt-dur">${alt.duree_min} min</span>
                </button>`
              )
              .join("")}</div>
          </div>`
        : "";

    // Alertes trafic sur les lignes du trajet
    let alertsHtml = "";
    if (alerts.length) {
      const maxLvl = Math.max(...alerts.map(rAlertLevel));
      alertsHtml = `<div class="r-alerts sev-${maxLvl} ${this._alertsOpen ? "open" : ""}" role="button" tabindex="0">
          <span class="ra-icon">${ICON_ALERT}</span>
          <span class="ra-text">${alerts.length > 1 ? `${alerts.length} alertes · ` : ""}<b>${rEsc(alerts[0].titre)}</b></span>
          <span class="ra-chev">${ICON_CHEVRON}</span>
        </div>
        ${
          this._alertsOpen
            ? `<div class="r-alert-list">${alerts
                .map(
                  (a) => `<div class="ra-item sev-${rAlertLevel(a)}">
                    <div class="ra-head">
                      ${(a.lignes || [])
                        .map((l) => routeLineIconHtml(iconMode, l, rLineColor(l), "sm"))
                        .join("")}
                      <span class="ra-title">${rEsc(a.titre)}</span>
                    </div>
                    ${a.message && a.message !== a.titre ? `<div class="ra-msg">${rEsc(a.message)}</div>` : ""}
                  </div>`
                )
                .join("")}</div>`
            : ""
        }`;
    }

    this.shadowRoot.innerHTML = `
      <style>${ROUTE_CSS}</style>
      <ha-card class="${c.compact ? "is-compact" : ""}">
        ${c.title ? `<div class="card-title">${rEsc(c.title)}</div>` : ""}
        ${destTabs}
        <div class="r-header">
          <div class="r-titles" title="Afficher les détails de l'entité">
            <div class="r-name">${rEsc(routeName)}</div>
            ${routeName !== routeSub ? `<div class="r-sub">${rEsc(routeSub)}</div>` : ""}
          </div>
          ${
            c.show_refresh
              ? `<button type="button" class="r-refresh ${
                  this._refreshing ? "spinning" : ""
                }" title="Recalculer maintenant" aria-label="Rafraîchir">${ICON_REFRESH}</button>`
              : ""
          }
        </div>
        ${heroHtml}
        ${pillsHtml || sliderHtml ? `<div class="controls">${pillsHtml}${sliderHtml}</div>` : ""}
        ${stepsHtml}
        ${altsHtml}
        ${alertsHtml}
      </ha-card>`;

    this._bindEvents(entity.entity_id);
  }

  _bindEvents(entityId) {
    const root = this.shadowRoot;
    root.querySelector(".r-titles")?.addEventListener("click", () =>
      this._moreInfo(entityId)
    );
    root.querySelector(".r-refresh")?.addEventListener("click", (ev) =>
      this._triggerRefresh(ev)
    );
    root.querySelectorAll(".dtab").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._selectedEntityId = btn.dataset.ent;
        this._selectedAltIdx = 0;
        this._customResult = null;
        this._customKey = null;
        this._scheduleRender();
      });
    });
    root.querySelectorAll(".opill").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._viewingDirect = false;
        this._setOffset(Number(btn.dataset.off));
      });
    });
    root.querySelector(".direct-bar")?.addEventListener("click", () => {
      this._viewingDirect = !this._viewingDirect;
      this._scheduleRender();
    });
    root.querySelectorAll(".step-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._viewingDirect = false;
        this._setOffset(this._offsetMin + Number(btn.dataset.delta));
      });
    });
    const slider = root.querySelector(".offset-slider");
    if (slider) {
      slider.addEventListener("input", () => {
        this._viewingDirect = false;
        this._setOffset(Number(slider.value));
      });
    }
    root.querySelectorAll(".alt-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._viewingDirect = false;
        this._selectedAltIdx = Number(btn.dataset.alt) || 0;
        this._scheduleRender();
      });
    });
    root.querySelector(".toggle-steps")?.addEventListener("click", () => {
      this._stepsExpanded = !this._stepsExpanded;
      this._scheduleRender();
    });
    root.querySelector(".r-alerts")?.addEventListener("click", () => {
      this._alertsOpen = !this._alertsOpen;
      this._scheduleRender();
    });
  }
}

/* ────────────────────────── Styles (Clair & Sombre natif HA) ────────────────────────── */

const ROUTE_CSS = `
  :host {
    display: block;
    --tcl-font: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    --tcl-ink: var(--primary-text-color, #1c1e21);
    --tcl-muted: var(--secondary-text-color, #656d76);
    --tcl-border: var(--divider-color, rgba(127, 127, 127, .2));
    --tcl-surface: color-mix(in srgb, var(--tcl-ink) 5%, transparent);
    --tcl-surface-hover: color-mix(in srgb, var(--tcl-ink) 9%, transparent);
    --tcl-accent: var(--primary-color, #0075BC);
    --tcl-brand: #E2001A;
  }

  ha-card {
    overflow: hidden;
    font-family: var(--tcl-font);
    color: var(--tcl-ink);
    font-variant-numeric: tabular-nums;
    -webkit-font-smoothing: antialiased;
    container-type: inline-size;
    container-name: route;
  }

  .empty, .status-box {
    padding: 16px;
    font-size: 13.5px;
    line-height: 1.45;
    color: var(--tcl-muted);
  }
  .status-box.err { color: var(--error-color, #d93025); }

  .card-title {
    padding: 14px 16px 0;
    font-size: 15px;
    font-weight: 700;
    letter-spacing: -.01em;
  }

  /* Onglets multi-destinations */
  .dest-tabs {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    padding: 12px 16px 0;
  }
  .dtab {
    padding: 5px 11px;
    border-radius: 999px;
    font: 600 12px/1.2 var(--tcl-font);
    border: 1px solid var(--tcl-border);
    background: var(--tcl-surface);
    color: var(--tcl-muted);
    cursor: pointer;
    transition: background .15s, color .15s, border-color .15s;
  }
  .dtab:hover { background: var(--tcl-surface-hover); color: var(--tcl-ink); }
  .dtab.active {
    background: var(--tcl-ink);
    color: var(--ha-card-background, var(--card-background-color, #fff));
    border-color: transparent;
  }

  /* En-tête trajet */
  .r-header {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 14px 16px 10px;
  }
  .r-titles { flex: 1; min-width: 0; cursor: pointer; }
  .r-name {
    font-size: 15px;
    font-weight: 700;
    letter-spacing: -.015em;
    color: var(--tcl-ink);
  }
  .r-sub {
    font-size: 12px;
    font-weight: 500;
    color: var(--tcl-muted);
    margin-top: 1px;
  }
  .r-refresh {
    flex: none;
    width: 30px;
    height: 30px;
    border-radius: 8px;
    border: 1px solid transparent;
    background: transparent;
    color: var(--tcl-muted);
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    transition: background .15s, color .15s;
  }
  .r-refresh:hover { background: var(--tcl-surface); color: var(--tcl-ink); }
  .r-refresh svg { width: 18px; height: 18px; }
  .r-refresh.spinning svg { animation: r-spin .65s linear infinite; }
  @keyframes r-spin { to { transform: rotate(360deg); } }

  /* Bloc arrivée estimée */
  .hero {
    display: flex;
    align-items: flex-end;
    justify-content: space-between;
    gap: 12px;
    padding: 2px 16px 12px;
  }
  .hero-main { min-width: 0; }
  .hero-label {
    font-size: 12px;
    font-weight: 500;
    color: var(--tcl-muted);
  }
  .calc-tag {
    margin-left: 6px;
    font-size: 11px;
    font-weight: 600;
    color: var(--tcl-accent);
  }
  .hero-arrival {
    display: flex;
    align-items: center;
    gap: 8px;
    margin: 2px 0 4px;
    flex-wrap: wrap;
  }
  .arrival-time {
    font-size: 36px;
    font-weight: 800;
    letter-spacing: -.03em;
    line-height: 1.05;
    color: var(--tcl-ink);
  }
  .rt-tag {
    display: inline-flex;
    align-items: center;
    color: var(--success-color, #16a34a);
  }
  .rt-icon { width: 15px; height: 15px; }
  .delay-tag {
    padding: 2px 6px;
    border-radius: 6px;
    background: color-mix(in srgb, var(--error-color, #dc2626) 14%, transparent);
    color: var(--error-color, #dc2626);
    font-size: 11.5px;
    font-weight: 700;
  }
  .delay-tag.sm { font-size: 10.5px; padding: 1px 5px; }

  .hero-leave {
    font-size: 13px;
    font-weight: 500;
    color: var(--tcl-ink);
    line-height: 1.35;
  }
  .hero-leave .muted { color: var(--tcl-muted); font-weight: 400; }
  .leave-now {
    display: inline-block;
    padding: 1px 7px;
    border-radius: 6px;
    background: color-mix(in srgb, var(--success-color, #16a34a) 15%, transparent);
    color: var(--success-color, #15803d);
    font-weight: 700;
    font-size: 12px;
  }
  .direct-warn {
    display: inline-block;
    padding: 1px 7px;
    border-radius: 6px;
    background: color-mix(in srgb, var(--warning-color, #d97706) 16%, transparent);
    color: var(--warning-color, #b45309);
    font-weight: 700;
    font-size: 12px;
  }
  .direct-bar {
    display: flex;
    align-items: center;
    width: calc(100% - 32px);
    margin: 0 16px 10px;
    padding: 6px 10px;
    border-radius: 8px;
    border: 1px dashed var(--tcl-border);
    background: var(--tcl-surface);
    color: var(--tcl-muted);
    font: 500 11.5px/1.3 var(--tcl-font);
    text-align: left;
    cursor: pointer;
    transition: background .15s, color .15s, border-color .15s;
  }
  .direct-bar:hover { background: var(--tcl-surface-hover); color: var(--tcl-ink); }
  .direct-bar b { color: var(--tcl-ink); font-weight: 600; }
  .direct-bar.active {
    border-style: solid;
    border-color: var(--tcl-accent);
    background: color-mix(in srgb, var(--tcl-accent) 10%, transparent);
    color: var(--tcl-ink);
  }

  .hero-meta {
    text-align: right;
    flex: none;
  }
  .duration {
    font-size: 20px;
    font-weight: 700;
    letter-spacing: -.02em;
    color: var(--tcl-ink);
    line-height: 1.1;
  }
  .duration span {
    font-size: 13px;
    font-weight: 600;
    color: var(--tcl-muted);
  }
  .transfers {
    font-size: 12px;
    font-weight: 500;
    color: var(--tcl-muted);
    margin-top: 2px;
  }

  /* Ruban des lignes (pictos officiels TCL) */
  .chain {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
    padding: 0 16px 12px;
  }
  .chain-sep {
    color: var(--tcl-muted);
    opacity: .55;
    font-size: 14px;
    font-weight: 600;
  }
  .licon {
    height: 24px;
    width: auto;
    display: inline-block;
    flex: none;
    vertical-align: middle;
  }
  .licon.sm { height: 20px; }
  .lbadge {
    flex: none;
    min-width: 24px;
    height: 24px;
    padding: 0 6px;
    border-radius: 6px;
    color: #fff;
    font-weight: 700;
    font-size: 12px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }
  .lbadge.sm { min-width: 20px; height: 20px; font-size: 11px; padding: 0 5px; border-radius: 5px; }
  .walk-chip {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    height: 24px;
    padding: 0 6px 0 4px;
    border-radius: 6px;
    background: var(--tcl-surface);
    color: var(--tcl-muted);
    font-size: 11.5px;
    font-weight: 600;
  }
  .walk-chip svg { width: 14px; height: 14px; }

  /* Contrôles "Si je pars dans..." */
  .controls {
    padding: 10px 16px 12px;
    border-top: 1px solid var(--tcl-border);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .offset-track {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    padding: 3px;
    border-radius: 10px;
    background: var(--tcl-surface);
  }
  .opill {
    flex: 1 0 auto;
    padding: 6px 8px;
    border-radius: 7px;
    border: none;
    background: transparent;
    color: var(--tcl-muted);
    font: 600 12px/1 var(--tcl-font);
    cursor: pointer;
    transition: background .15s, color .15s, box-shadow .15s;
  }
  .opill:hover { color: var(--tcl-ink); }
  .opill.active {
    background: var(--ha-card-background, var(--card-background-color, #fff));
    color: var(--tcl-ink);
    box-shadow: 0 1px 3px rgba(0,0,0,.14), 0 0 0 1px var(--tcl-border);
  }

  .slider-row {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .step-btn {
    width: 30px;
    height: 26px;
    border-radius: 7px;
    border: 1px solid var(--tcl-border);
    background: var(--tcl-surface);
    color: var(--tcl-ink);
    font: 600 11.5px/1 var(--tcl-font);
    cursor: pointer;
    flex: none;
  }
  .step-btn:hover { background: var(--tcl-surface-hover); }
  .offset-slider {
    flex: 1;
    min-width: 0;
    accent-color: var(--tcl-accent);
    cursor: pointer;
  }
  .slider-readout {
    font-size: 12px;
    font-weight: 600;
    color: var(--tcl-muted);
    min-width: 82px;
    text-align: right;
  }

  /* Timeline verticale des étapes */
  .timeline {
    padding: 12px 16px;
    border-top: 1px solid var(--tcl-border);
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .leg {
    display: grid;
    grid-template-columns: 42px 14px 1fr;
    gap: 10px;
    align-items: stretch;
  }
  .leg-times {
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    font-size: 12px;
    color: var(--tcl-muted);
    line-height: 1.25;
  }
  .leg-times b { font-weight: 700; color: var(--tcl-ink); }

  .leg-rail {
    display: flex;
    flex-direction: column;
    align-items: center;
    padding: 3px 0;
  }
  .rail-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    border: 2px solid var(--leg-color, var(--tcl-muted));
    background: var(--ha-card-background, var(--card-background-color, #fff));
    flex: none;
    box-sizing: border-box;
  }
  .rail-dot.end { background: var(--leg-color, var(--tcl-muted)); }
  .rail-dot.walk {
    width: 6px;
    height: 6px;
    border: none;
    background: var(--tcl-muted);
    opacity: .55;
  }
  .rail-bar {
    flex: 1;
    width: 3px;
    min-height: 16px;
    background: var(--leg-color, var(--tcl-muted));
    border-radius: 2px;
    margin: 2px 0;
  }
  .rail-bar.walk {
    width: 0;
    background: transparent;
    border-left: 2px dotted var(--tcl-muted);
    opacity: .45;
  }

  .leg-body {
    min-width: 0;
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: 3px;
  }
  .leg-head {
    display: flex;
    align-items: center;
    gap: 7px;
    flex-wrap: wrap;
  }
  .walk-inline {
    display: inline-flex;
    color: var(--tcl-muted);
  }
  .walk-inline svg { width: 15px; height: 15px; }
  .leg-title {
    font-size: 13px;
    font-weight: 600;
    color: var(--tcl-ink);
  }
  .leg-sub {
    font-size: 11.5px;
    color: var(--tcl-muted);
    line-height: 1.3;
  }

  .toggle-steps {
    width: 100%;
    padding: 9px 16px;
    border: none;
    border-top: 1px solid var(--tcl-border);
    background: transparent;
    color: var(--tcl-muted);
    font: 600 12px/1 var(--tcl-font);
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
    cursor: pointer;
  }
  .toggle-steps:hover { background: var(--tcl-surface); color: var(--tcl-ink); }
  .toggle-steps svg { width: 16px; height: 16px; }

  /* Départs suivants */
  .alts {
    padding: 10px 16px 12px;
    border-top: 1px solid var(--tcl-border);
  }
  .alts-title {
    font-size: 11px;
    font-weight: 600;
    color: var(--tcl-muted);
    margin-bottom: 7px;
  }
  .alts-row {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .alt-btn {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 1px;
    padding: 6px 10px;
    border-radius: 9px;
    border: 1px solid var(--tcl-border);
    background: var(--tcl-surface);
    color: var(--tcl-ink);
    font-family: var(--tcl-font);
    cursor: pointer;
    transition: border-color .15s, background .15s;
  }
  .alt-btn:hover { background: var(--tcl-surface-hover); }
  .alt-btn.active {
    border-color: var(--tcl-accent);
    background: color-mix(in srgb, var(--tcl-accent) 10%, transparent);
  }
  .alt-times { font-size: 12px; font-weight: 700; }
  .alt-dur { font-size: 11px; color: var(--tcl-muted); }

  /* Alertes trafic (adaptées clair & sombre) */
  .r-alerts {
    --sev: #d97706;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 9px 14px;
    border-top: 1px solid var(--tcl-border);
    background: color-mix(in srgb, var(--sev) 10%, transparent);
    color: var(--tcl-ink);
    font-size: 12.5px;
    cursor: pointer;
  }
  .r-alerts.sev-0 { --sev: #2563eb; }
  .r-alerts.sev-2 { --sev: #ea580c; }
  .r-alerts.sev-3 { --sev: #dc2626; }
  .ra-icon { display: inline-flex; color: var(--sev); flex: none; }
  .ra-icon svg { width: 16px; height: 16px; }
  .ra-text {
    flex: 1;
    min-width: 0;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .ra-chev {
    display: inline-flex;
    color: var(--tcl-muted);
    transition: transform .2s ease;
  }
  .ra-chev svg { width: 18px; height: 18px; }
  .r-alerts.open .ra-chev { transform: rotate(180deg); }

  .r-alert-list {
    padding: 8px 14px 12px;
    display: flex;
    flex-direction: column;
    gap: 8px;
    border-top: 1px solid var(--tcl-border);
  }
  .ra-item {
    --sev: #d97706;
    padding: 8px 10px;
    border-radius: 8px;
    background: var(--tcl-surface);
    border-left: 3px solid var(--sev);
  }
  .ra-item.sev-0 { --sev: #2563eb; }
  .ra-item.sev-2 { --sev: #ea580c; }
  .ra-item.sev-3 { --sev: #dc2626; }
  .ra-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .ra-title { font-size: 12.5px; font-weight: 600; color: var(--tcl-ink); }
  .ra-msg {
    margin-top: 4px;
    font-size: 12px;
    line-height: 1.4;
    color: var(--tcl-muted);
  }

  /* Mode compact */
  ha-card.is-compact .r-header { padding: 10px 14px 6px; }
  ha-card.is-compact .hero { padding: 0 14px 8px; }
  ha-card.is-compact .arrival-time { font-size: 28px; }
  ha-card.is-compact .chain { padding: 0 14px 10px; }
  ha-card.is-compact .controls { padding: 8px 14px 10px; }

  @container route (max-width: 340px) {
    .hero { flex-direction: column; align-items: flex-start; gap: 6px; }
    .hero-meta { display: flex; align-items: baseline; gap: 8px; text-align: left; }
    .arrival-time { font-size: 30px; }
  }
`;

/* ────────────────────────── Éditeur graphique ────────────────────────── */

const RED_TOGGLES = [
  ["show_offsets", "Boutons Maintenant / +5 / +10 / +15 / +30 / +1h"],
  ["show_slider", "Curseur de départ libre (+0 à +120 min)"],
  ["show_steps", "Détail des étapes du trajet"],
  ["show_alternatives", "Départs suivants (alternatives)"],
  ["show_alerts", "Alertes trafic sur les lignes du trajet"],
  ["show_refresh", "Bouton rafraîchir"],
  ["compact", "Mode compact"],
];

class TclRouteCardEditor extends HTMLElement {
  setConfig(config) {
    if (this._emitted && JSON.stringify(config) === this._emitted) return;
    this._config = { ...config };
    this._built = false;
    this._build();
  }

  set hass(hass) {
    this._hass = hass;
    this._build();
  }

  connectedCallback() {
    this._build();
  }

  get _cfg() {
    return { ...ROUTE_DEFAULTS, ...this._config };
  }

  _build() {
    if (this._built || !this._config || !this._hass) return;
    this._built = true;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    const c = this._cfg;

    const list = Object.values(this._hass?.states || {})
      .filter((s) => s.attributes?.tcl_route === true)
      .map((s) => s.entity_id)
      .sort();
    const selected =
      this._config.entities || (this._config.entity ? [this._config.entity] : []);
    for (const id of selected) if (!list.includes(id)) list.push(id);

    const entRows = list.length
      ? list
          .map((id) => {
            const st = this._hass.states[id];
            const name = st?.attributes?.nom || st?.attributes?.friendly_name || id;
            return `<label class="ent">
              <input type="checkbox" data-ent="${rEsc(id)}" ${selected.includes(id) ? "checked" : ""}>
              <span><b>${rEsc(name)}</b><small>${rEsc(id)}</small></span>
            </label>`;
          })
          .join("")
      : `<div class="hint">Aucun itinéraire TCL trouvé. Créez-en un via Paramètres → Appareils et services → TCL Lyon → Itinéraire (A → B).</div>`;

    this.shadowRoot.innerHTML = `
      <style>${RED_CSS}</style>
      <div class="ed">
        <div class="sec">Itinéraires (aucun coché = auto-découverte)</div>
        <div class="ents">${entRows}</div>

        <div class="sec">Réglages</div>
        <div class="grid">
          <label>Titre de la carte
            <input type="text" data-k="title" value="${rEsc(c.title)}">
          </label>
          <label>Pictogrammes de ligne
            <select data-k="line_icon">
              <option value="official" ${c.line_icon === "official" ? "selected" : ""}>Officiels TCL (tcl.fr)</option>
              <option value="badge" ${c.line_icon === "badge" ? "selected" : ""}>Pastilles colorées</option>
            </select>
          </label>
          <label>Décalage par défaut (min)
            <input type="number" min="0" max="120" step="5" data-k="default_offset" value="${c.default_offset}">
          </label>
          <label class="wide">Raccourcis de décalage en minutes (virgules)
            <input type="text" data-k="offsets" value="${rEsc(
              Array.isArray(c.offsets) ? c.offsets.join(", ") : c.offsets
            )}">
          </label>
        </div>

        <div class="sec">Éléments visibles</div>
        <div class="grid toggles">
          ${RED_TOGGLES.map(
            ([k, lbl]) => `<label class="tog">
              <input type="checkbox" data-k="${k}" ${c[k] ? "checked" : ""}>
              <span>${lbl}</span>
            </label>`
          ).join("")}
        </div>
      </div>`;

    this.shadowRoot.querySelectorAll("[data-k], [data-ent]").forEach((el) => {
      const ev = el.matches("input[type=text], input[type=number]") ? "input" : "change";
      el.addEventListener(ev, () => this._changed());
    });
  }

  _changed() {
    clearTimeout(this._deb);
    this._deb = setTimeout(() => this._emit(), 200);
  }

  _emit() {
    const root = this.shadowRoot;
    const config = { type: "custom:tcl-route-card" };
    const entities = [...root.querySelectorAll("[data-ent]")]
      .filter((el) => el.checked)
      .map((el) => el.dataset.ent);
    if (entities.length) config.entities = entities;

    for (const [key, def] of Object.entries(ROUTE_DEFAULTS)) {
      const el = root.querySelector(`[data-k="${key}"]`);
      if (!el) continue;
      if (key === "offsets") {
        const arr = el.value
          .split(",")
          .map((s) => Number(s.trim()))
          .filter((n) => Number.isFinite(n) && n >= 0);
        if (arr.length && arr.join(",") !== ROUTE_DEFAULTS.offsets.join(",")) {
          config.offsets = arr;
        }
        continue;
      }
      const val =
        el.type === "checkbox"
          ? el.checked
          : el.type === "number"
            ? Number(el.value)
            : el.value;
      if (val === def || (def === "" && val === "")) continue;
      config[key] = val;
    }

    this._config = config;
    this._emitted = JSON.stringify(config);
    this.dispatchEvent(
      new CustomEvent("config-changed", {
        detail: { config },
        bubbles: true,
        composed: true,
      })
    );
  }
}

const RED_CSS = `
  .ed { display: flex; flex-direction: column; gap: 8px; padding: 4px 2px 12px;
        color: var(--primary-text-color); font-size: 14px;
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }
  .sec { font-weight: 600; margin-top: 8px; color: var(--secondary-text-color);
         text-transform: uppercase; font-size: 11px; letter-spacing: .6px; }
  .ents { display: flex; flex-direction: column; gap: 5px; max-height: 180px; overflow-y: auto; }
  .ent { display: flex; align-items: center; gap: 8px; padding: 7px 9px;
         border: 1px solid var(--divider-color); border-radius: 8px; cursor: pointer; }
  .ent b { display: block; font-size: 13px; font-weight: 600; }
  .ent small { display: block; color: var(--secondary-text-color); font-size: 11px; }
  .hint { color: var(--secondary-text-color); font-size: 13px; }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  .grid label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; }
  .grid label.wide { grid-column: 1 / -1; }
  input[type=text], input[type=number], select {
    padding: 8px 10px; border-radius: 8px; font: inherit;
    background: var(--secondary-background-color);
    color: var(--primary-text-color);
    border: 1px solid var(--divider-color);
  }
  .toggles { grid-template-columns: 1fr; }
  .tog { flex-direction: row !important; align-items: center; gap: 8px !important;
         font-size: 13px !important; cursor: pointer; }
  .tog input { width: 17px; height: 17px; accent-color: var(--primary-color, #0075BC); flex: none; }
`;

/* ────────────────────────── Enregistrement ────────────────────────── */

if (!customElements.get("tcl-route-card")) {
  window.TCL_ROUTE_CARD_VERSION = ROUTE_CARD_VERSION;
  customElements.define("tcl-route-card", TclRouteCard);
  customElements.define("tcl-route-card-editor", TclRouteCardEditor);
}

window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === "tcl-route-card")) {
  window.customCards.push({
    type: "tcl-route-card",
    name: "TCL Itinéraire Card",
    preview: true,
    description:
      "Calculateur d'itinéraire TCL (heure d'arrivée si départ maintenant ou dans +X min, pictos officiels TCL, clair & sombre).",
  });
}
