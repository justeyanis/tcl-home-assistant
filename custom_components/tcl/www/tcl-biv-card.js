/**
 * ╔══════════════════════════════════════════════════════════════════╗
 * ║  tcl-biv-card  —  BIV TCL (Lyon) pour Home Assistant   v4.0.0    ║
 * ╚══════════════════════════════════════════════════════════════════╝
 *
 * Deux panneaux :
 *   metro : panneau jaune « Direction … » + écran noir, horloge verte,
 *           « Prochain : 2 min », picto clignotant à quai
 *   tram  : afficheur LED ambre à matrice de points, date/heure en pied
 *
 * Architecture v4 :
 *   - Rendu incrémental par zone (en-tête, horloge, rangées, alertes) :
 *     zéro scintillement des pictogrammes, zéro coupure du bandeau défilant.
 *   - Garde O(1) sur `set hass` : les mises à jour d'entités non liées sont
 *     ignorées instantanément.
 *   - Mise en pause du timer quand l'onglet est caché (visibilitychange).
 *   - Temps de marche (walk_time), mode compact, format d'heure, rafraîchissement
 *     en un clic (tcl.refresh), éditeur avec sélecteurs de couleur natifs.
 *
 * ── Installation ─────────────────────────────────────────────────────
 * AUCUNE : ce fichier est servi et enregistré AUTOMATIQUEMENT comme
 * ressource Lovelace par l'intégration TCL (URL /tcl-biv-card/…?v=<version>).
 */

"use strict";

const CARD_VERSION = "4.0.2";
console.info(
  `%c TCL-BIV-CARD %c v${CARD_VERSION} `,
  "background:#F8C300;color:#111;font-weight:700;border-radius:3px 0 0 3px",
  "background:#0a0a0a;color:#39e639;font-weight:700;border-radius:0 3px 3px 0"
);

if (typeof document !== "undefined" && document.head && !document.getElementById("tcl-inter-font")) {
  const link = document.createElement("link");
  link.id = "tcl-inter-font";
  link.rel = "stylesheet";
  link.href =
    "https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap";
  document.head.appendChild(link);
}

/* ────────────────────────── Constantes ────────────────────────── */

/* Couleurs officielles (rebranding 2025, extraites des SVG tcl.fr) */
const FALLBACK_COLORS = {
  A: "#E03389", B: "#0075BC", C: "#F59B00", D: "#009E49",
  F1: "#8AB927", F2: "#8AB927",
  T1: "#8C368C", T2: "#8C368C", T3: "#8C368C", T4: "#8C368C",
  T5: "#8C368C", T6: "#8C368C", T7: "#8C368C", T8: "#8C368C",
  T9: "#8C368C", T10: "#8C368C", RX: "#B61B29",
};

const ICON_URL = (code) =>
  `https://www.tcl.fr/themes/custom/sytral_theme/img/lignes/${encodeURIComponent(
    String(code || "").toUpperCase()
  )}.svg`;

function ALERT_ICON_PATH() {
  return `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor"
    d="M12 2 1 21h22L12 2Zm1 15h-2v2h2v-2Zm0-7h-2v5h2v-5Z"/></svg>`;
}

const REFRESH_ICON = `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor"
  d="M17.65 6.35A7.95 7.95 0 0 0 12 4a8 8 0 1 0 7.75 10h-2.1A6 6 0 1 1 12 6c1.66 0 3.14.69 4.22 1.78L13 11h7V4l-2.35 2.35Z"/></svg>`;

const WALK_ICON = `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor"
  d="M13.5 5.5a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM9.8 8.9 7 23h2.1l1.8-8 2.1 2v6h2v-7.5l-2.1-2 .6-3C14.8 12 16.8 13 19 13v-2c-1.9 0-3.5-1-4.3-2.4l-1-1.6a2.1 2.1 0 0 0-1.7-1c-.3 0-.5.1-.8.1L6 8.3V13h2V9.6l1.8-.7Z"/></svg>`;

/* Face avant de rame métro (découpes transparentes), rails croisés */
const PICTO = `
  <svg viewBox="0 0 32 35" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <path fill="currentColor" fill-rule="evenodd" d="
      M16 .5 C9.8 .5 6.6 5 6.6 11.6 L6.6 21 C6.6 24.2 8.8 26.2 11.8 26.2
      L20.2 26.2 C23.2 26.2 25.4 24.2 25.4 21 L25.4 11.6 C25.4 5 22.2 .5 16 .5 Z
      M11.6 5.6 L20.4 5.6 C21.8 5.6 22.8 6.7 22.6 8 L22.2 11.4
      C22.1 12.5 21.1 13.4 20 13.4 L12 13.4 C10.9 13.4 9.9 12.5 9.8 11.4
      L9.4 8 C9.2 6.7 10.2 5.6 11.6 5.6 Z
      M11.8 18.4 A2.1 2.1 0 1 0 11.8 22.6 A2.1 2.1 0 1 0 11.8 18.4 Z
      M20.2 18.4 A2.1 2.1 0 1 0 20.2 22.6 A2.1 2.1 0 1 0 20.2 18.4 Z"/>
    <path stroke="currentColor" stroke-width="2.8" stroke-linecap="round" fill="none"
      d="M11.2 24.6 L3.6 33.4 M20.8 24.6 L28.4 33.4 M2.2 31.4 L29.8 31.4"/>
  </svg>`;

/* Tramway Citadis 302 de Lyon, vue de face (couleur = LED du panneau) */
const TRAM_PICTO = `
  <svg viewBox="40 40 432 440" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <path d="M256 98V78M256 78l-36-28M256 78l36-28M166 58q10-8 26-8h128q16 0 26 8"
      fill="none" stroke="currentColor" stroke-width="12" stroke-linecap="round"
      stroke-linejoin="round"/>
    <rect fill="currentColor" x="90" y="163" width="36" height="16" rx="8"/>
    <rect fill="currentColor" x="386" y="163" width="36" height="16" rx="8"/>
    <path fill="currentColor" fill-rule="evenodd" d="M256 96C310 96 352 102 377 118C390 127 394 150 396 172C400 205 401 240 401 270C401 320 400 360 399 390C398 420 396 440 388 451C380 464 372 470 364 470H148C140 470 132 464 124 451C116 440 114 420 113 390C112 360 111 320 111 270C111 240 112 205 116 172C118 150 122 127 135 118C160 102 202 96 256 96ZM150 334C163 240 201 163 256 163C311 163 349 240 362 334Q256 402 150 334ZM122 184Q150 196 161 228C150 258 139 300 135 332L139 364L122 358ZM390 184Q362 196 351 228C362 258 373 300 377 332L373 364L390 358ZM153 381a15 10 0 1 0 30 0a15 10 0 1 0-30 0ZM329 381a15 10 0 1 0 30 0a15 10 0 1 0-30 0ZM176 446a7 7 0 1 0 14 0a7 7 0 1 0-14 0ZM322 446a7 7 0 1 0 14 0a7 7 0 1 0-14 0Z"/>
  </svg>`;

/* Bus vue de face : girouette, pare-brise, phares, rétroviseurs */
const BUS_PICTO = `
  <svg viewBox="0 0 32 36" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <path fill="currentColor" fill-rule="evenodd" d="
      M7 1.5 H25 Q29 1.5 29 5.5 V30 Q29 32 27 32 H5 Q3 32 3 30 V5.5 Q3 1.5 7 1.5 Z
      M9.5 3.4 H22.5 V5.6 H9.5 Z
      M6.2 7.5 H25.8 Q26.4 7.5 26.4 8.1 V18.4 Q26.4 19 25.8 19 H6.2 Q5.6 19 5.6 18.4 V8.1 Q5.6 7.5 6.2 7.5 Z
      M8 25 a2.2 2.2 0 1 0 4.4 0 a2.2 2.2 0 1 0 -4.4 0 Z
      M19.6 25 a2.2 2.2 0 1 0 4.4 0 a2.2 2.2 0 1 0 -4.4 0 Z
      M13.5 27.4 H18.5 V28.8 H13.5 Z"/>
    <rect fill="currentColor" x="5.5" y="31.5" width="5" height="4" rx="1"/>
    <rect fill="currentColor" x="21.5" y="31.5" width="5" height="4" rx="1"/>
    <path fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"
      d="M3 8.5 H1.2 V14.5 M29 8.5 H30.8 V14.5"/>
  </svg>`;

const vehiclePicto = (mode) =>
  mode === "tram" ? TRAM_PICTO : mode === "bus" ? BUS_PICTO : PICTO;

/* Icônes des alertes selon la cause */
const CAUSE_ICONS = {
  travaux: `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor"
    d="M10.6 2h2.8l1.2 4H9.4l1.2-4Zm-1.8 6h6.4l1.1 4H7.7l1.1-4Zm-1.7 6h9.8l1.1 4H6l1.1-4ZM3 20h18v2H3v-2Z"/></svg>`,
  social: `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor"
    d="M8 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7Zm8 0a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM2 19c0-3.3 2.7-6 6-6s6 2.7 6 6v1H2v-1Zm13.5 1v-1c0-1.9-.7-3.6-1.9-4.9A5.5 5.5 0 0 1 22 19v1h-6.5Z"/></svg>`,
  incident: ALERT_ICON_PATH(),
  info: `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor"
    d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm1 15h-2v-6h2v6Zm0-8h-2V7h2v2Z"/></svg>`,
};

function causeIcon(alert) {
  const text = `${alert.cause || ""} ${alert.titre || ""}`.toLowerCase();
  if (/travaux|chantier|ascenseur|escalator|maintenance/.test(text)) return CAUSE_ICONS.travaux;
  if (/social|grève|greve|manifest/.test(text)) return CAUSE_ICONS.social;
  if (/information/i.test(alert.type || "")) return CAUSE_ICONS.info;
  return CAUSE_ICONS.incident;
}

/* Gravité : 3 majeure, 2 perturbation, 1 travaux/inconnu, 0 information */
function alertLevel(alert) {
  const t = String(alert.type || "").trim().toLowerCase();
  if (t.includes("majeure")) return 3;
  if (t.startsWith("perturbation")) return 2;
  if (t.startsWith("information")) return 0;
  return 1;
}

const ALERT_LABELS = ["Info trafic", "Travaux", "Perturbation", "Perturbation majeure"];

function shortDate(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const day = d.toLocaleDateString("fr-FR", { day: "2-digit", month: "2-digit" });
  const time = hhmm(d);
  return time === "00:00" ? day : `${day} ${time}`;
}

function alertPeriod(alert) {
  const from = alert.debut ? shortDate(alert.debut) : "";
  const to = alert.fin ? shortDate(alert.fin) : "";
  if (from && to) return `Du ${from} au ${to}`;
  if (from) return `Depuis le ${from}`;
  if (to) return `Jusqu'au ${to}`;
  return "";
}

/* Pastille « temps réel » (ondes, comme sur l'appli TCL) */
const RT_ICON = `
  <svg class="rt" viewBox="0 0 16 16" role="img" aria-label="temps réel">
    <title>Temps réel</title>
    <path fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"
      d="M3 13 A10 10 0 0 1 13 3 M3 8.4 A5.4 5.4 0 0 1 8.4 3"/>
    <circle cx="3.6" cy="12.4" r="2" fill="currentColor"/>
  </svg>`;

const ALERT_ICON = ALERT_ICON_PATH();

const DEFAULTS = {
  count: 3,
  style: "auto",
  line_icon: "official",
  time_format: "auto",
  tap_action: "more-info",
  compact: false,
  walk_time: "",
  hide_missed: false,
  show_selector: false,
  show_header: true,
  show_station: false,
  show_refresh: false,
  show_clock: true,
  show_date: true,
  show_destination: true,
  show_picto: true,
  show_realtime: true,
  show_delay: true,
  show_alerts: true,
  show_line: "auto",
  show_approach: true,
  title: "",
  header: "",
  header_prefix: "Direction",
  via: "",
  labels: ["Prochain", "Suivant"],
  line_color: "",
  header_bg: "",
  clock_color: "",
  label_color: "",
  value_color: "",
  led_color: "",
};

/* ────────────────────────── Helpers ────────────────────────── */

const esc = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
  );

const upper = (s) =>
  (s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toUpperCase();

const hhmm = (d) =>
  d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });

/** Pictogramme de ligne : SVG officiel tcl.fr, repli pastille colorée. */
function lineIconHtml(mode, code, color) {
  if (mode === "none" || !code) return "";
  const badge = `<span class="lbadge" style="background:${esc(color)}${
    mode === "official" ? ";display:none" : ""
  }">${esc(code)}</span>`;
  if (mode !== "official") return badge;
  return `<img class="licon" alt="${esc(code)}" referrerpolicy="no-referrer"
      src="${esc(ICON_URL(code))}"
      onerror="this.style.display='none';this.nextElementSibling.style.display='inline-flex'"
    >${badge}`;
}

function departureTooltip(d) {
  const parts = [];
  if (d.destination) parts.push(`→ ${d.destination}`);
  if (d.heure) {
    const dt = new Date(d.heure);
    if (!Number.isNaN(dt.getTime())) parts.push(`Passage ${hhmm(dt)}`);
  }
  if (d.heure_theorique && d.heure_theorique !== d.heure) {
    const th = new Date(d.heure_theorique);
    if (!Number.isNaN(th.getTime())) parts.push(`théorique ${hhmm(th)}`);
  }
  if (Number(d.retard) >= 2) parts.push(`retard +${Number(d.retard)} min`);
  if (d.annule) parts.push("supprimé");
  else if (d.source) parts.push(d.temps_reel ? `temps réel (${d.source})` : `théorique (${d.source})`);
  return parts.join(" · ");
}

function isHexColor(v) {
  return typeof v === "string" && /^#[0-9a-fA-F]{6}$/.test(v.trim());
}

/* ────────────────────────── La carte ────────────────────────── */

class TclBivCard extends HTMLElement {
  static getConfigElement() {
    return document.createElement("tcl-biv-card-editor");
  }

  static getStubConfig(hass) {
    const first = Object.values(hass?.states || {}).find(
      (s) => s.attributes?.tcl_biv === true
    );
    return first ? { entities: [first.entity_id] } : {};
  }

  constructor() {
    super();
    this._trackedStates = new Map();
    this._raf = null;
    this._timer = null;
    this._refreshing = false;
    this._alertsOpen = false;
    this._onVisibility = () => this._handleVisibility();
    this._resetSigs();
  }

  _resetSigs() {
    this._sigStyle = null;
    this._sigTitle = null;
    this._sigSelector = null;
    this._sigHeader = null;
    this._sigRows = null;
    this._sigClock = null;
    this._sigDate = null;
    this._sigAlerts = null;
    this._sigCssVars = null;
  }

  setConfig(config) {
    this._config = { ...DEFAULTS, ...config };
    this._selected = this._config.station || null;
    this._trackedStates.clear();
    this._resetSigs();
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._ensureShell();
    if (this._hass) this._scheduleRender(true);
  }

  set hass(hass) {
    const prev = this._hass;
    this._hass = hass;
    if (!prev || this._hasRelevantStateChange(hass)) {
      this._scheduleRender();
    }
  }

  connectedCallback() {
    this._ensureShell();
    document.addEventListener("visibilitychange", this._onVisibility);
    this._startTimer();
    this._scheduleRender(true);
  }

  disconnectedCallback() {
    document.removeEventListener("visibilitychange", this._onVisibility);
    this._stopTimer();
    if (this._raf) {
      cancelAnimationFrame(this._raf);
      this._raf = null;
    }
  }

  _startTimer() {
    if (this._timer || document.hidden) return;
    this._timer = setInterval(() => this._tick(), 1000);
  }

  _stopTimer() {
    if (this._timer) {
      clearInterval(this._timer);
      this._timer = null;
    }
  }

  _handleVisibility() {
    if (document.hidden) {
      this._stopTimer();
    } else {
      this._startTimer();
      this._scheduleRender();
    }
  }

  _tick() {
    if (!this._hass || !this._config || document.hidden) return;
    this._render();
  }

  _scheduleRender(force = false) {
    if (force) this._resetSigs();
    if (this._raf) return;
    this._raf = requestAnimationFrame(() => {
      this._raf = null;
      this._render();
    });
  }

  /* Garde O(1) : évite de recalculer sur chaque changement d'état dans HA */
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

    // Mode auto-découverte : ne vérifier que les entités tcl_biv
    let count = 0;
    let changed = false;
    for (const id in hass.states) {
      if (!id.startsWith("sensor.")) continue;
      const st = hass.states[id];
      if (st?.attributes?.tcl_biv !== true) continue;
      count++;
      if (this._trackedStates.get(id) !== st) {
        changed = true;
      }
    }
    if (changed || count !== this._trackedStates.size) {
      this._trackedStates.clear();
      for (const id in hass.states) {
        if (!id.startsWith("sensor.")) continue;
        const st = hass.states[id];
        if (st?.attributes?.tcl_biv === true) {
          this._trackedStates.set(id, st);
        }
      }
      return true;
    }
    return false;
  }

  getCardSize() {
    const base = this._config?.compact ? 1 : 2;
    return base + Math.min(Number(this._config?.count) || 3, 6);
  }

  /* Vue « sections » : pleine largeur par défaut, hauteur automatique */
  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  _moreInfo() {
    const entityId = this._mainEntityId;
    if (!entityId) return;
    this.dispatchEvent(
      new CustomEvent("hass-more-info", {
        detail: { entityId },
        bubbles: true,
        composed: true,
      })
    );
  }

  async _triggerRefresh(ev) {
    if (ev) ev.stopPropagation();
    if (!this._hass || this._refreshing) return;
    const ids = this._activeEntityIds || (this._mainEntityId ? [this._mainEntityId] : []);
    if (!ids.length) return;
    this._refreshing = true;
    this._setRefreshSpin(true);
    try {
      await this._hass.callService("tcl", "refresh", { entity_id: ids });
    } catch (_err) {
      try {
        await this._hass.callService("homeassistant", "update_entity", {
          entity_id: ids,
        });
      } catch (_err2) {
        // Silencieux : l'utilisateur voit simplement la fin de l'animation
      }
    } finally {
      setTimeout(() => {
        this._refreshing = false;
        this._setRefreshSpin(false);
      }, 650);
    }
  }

  _setRefreshSpin(spinning) {
    const btn = this.shadowRoot?.querySelector(".refresh-btn");
    if (btn) btn.classList.toggle("spinning", spinning);
  }

  _handleCardClick() {
    const action = this._config?.tap_action || "more-info";
    if (action === "none") return;
    if (action === "refresh") {
      this._triggerRefresh();
    } else {
      this._moreInfo();
    }
  }

  /* ---------- données ---------- */

  _entities() {
    if (!this._hass) return [];
    const ids = this._config.entities
      ? this._config.entities
      : this._config.entity
        ? [this._config.entity]
        : null;
    if (ids) return ids.map((id) => this._hass.states[id]).filter(Boolean);
    return Object.values(this._hass.states).filter(
      (s) => s.entity_id.startsWith("sensor.") && s.attributes.tcl_biv === true
    );
  }

  _stations(entities) {
    const map = new Map();
    for (const e of entities) {
      const name = e.attributes.station || e.entity_id;
      if (!map.has(name)) map.set(name, []);
      map.get(name).push(e);
    }
    return map;
  }

  _lineColor(code, entities) {
    if (this._config.line_color) return this._config.line_color;
    for (const e of entities) {
      if (e.attributes.ligne === code && e.attributes.couleur) {
        return e.attributes.couleur;
      }
    }
    return FALLBACK_COLORS[(code || "").toUpperCase()] || "#8E8E8E";
  }

  _effectiveWalkTime(entities) {
    const cfg = this._config.walk_time;
    if (cfg !== "" && cfg !== null && cfg !== undefined) {
      const n = Number(cfg);
      if (Number.isFinite(n) && n >= 0) return Math.floor(n);
    }
    for (const e of entities) {
      const w = Number(e.attributes?.temps_marche);
      if (Number.isFinite(w) && w > 0) return Math.floor(w);
    }
    return 0;
  }

  _departures(entities, walkTime = 0) {
    const now = Date.now();
    const seen = new Set();
    const deps = [];
    for (const e of entities) {
      const mode = e.attributes.mode || "metro";
      for (const d of e.attributes.departures || []) {
        if (d.annule && !this._config.show_delay) continue;
        let delai = d.delai;
        let secs = null;
        if (d.heure) {
          const msLeft = new Date(d.heure) - now;
          // Un départ disparaît 30 s avant son heure réelle
          if (msLeft < 30000) continue;
          secs = msLeft / 1000;
          delai = Math.min(delai, Math.max(0, Math.floor(msLeft / 60000)));
        }
        const missed = walkTime > 0 && !d.annule && delai < walkTime;
        if (missed && this._config.hide_missed) continue;
        const key = `${d.ligne}|${d.destination}|${d.heure || d.delai}`;
        if (seen.has(key)) continue;
        seen.add(key);
        deps.push({ ...d, delai, secs, mode, missed });
      }
    }
    // Tri déterministe : minutes puis secondes exactes
    deps.sort((a, b) => {
      if (a.delai !== b.delai) return a.delai - b.delai;
      const sa = a.secs ?? a.delai * 60;
      const sb = b.secs ?? b.delai * 60;
      return sa - sb;
    });

    const sliced = deps.slice(0, this._config.count);
    if (walkTime > 0) {
      const firstCatchable = sliced.find((d) => !d.annule && !d.missed);
      if (firstCatchable) {
        firstCatchable.leaveIn = Math.max(0, firstCatchable.delai - walkTime);
      }
    }
    return sliced;
  }

  _alerts(entities) {
    if (!this._config.show_alerts) return [];
    const seen = new Map();
    for (const e of entities) {
      const line = e.attributes.ligne || "";
      for (const a of e.attributes.alertes || []) {
        if (!a || !a.titre) continue;
        const existing = seen.get(a.titre);
        if (!existing) {
          seen.set(a.titre, { ...a, _lines: line ? [line] : [] });
        } else if (line && !existing._lines.includes(line)) {
          existing._lines.push(line);
        }
      }
    }
    return [...seen.values()];
  }

  /* Délai affiché : picto à quai, format configurable, pastille TR, retard, marche */
  _timeHtml(d, picto, atStopText, approach = false) {
    const c = this._config;
    if (d.annule) return `<span class="cancel">SUPPRIMÉ</span>`;

    // Tram/bus suivi en temps réel : états des BIV, déduits de l'heure SAE
    if (approach && c.show_approach && d.temps_reel && d.secs != null) {
      if (d.secs < 60) {
        return `<span class="t-state quai">${
          c.show_picto ? picto : ""
        }<span class="blink">À&#160;QUAI</span></span>`;
      }
      if (d.secs < 150) {
        return `<span class="t-state appr">${
          c.show_picto ? picto.replace(" blink", "") : ""
        }<span>À&#160;L'APPROCHE</span></span>`;
      }
    }

    const fmt = c.time_format || "auto";
    const exactTime = d.heure ? hhmm(new Date(d.heure)) : "";
    let html;
    if (d.delai === 0) {
      html = c.show_picto ? picto : atStopText;
    } else if (fmt === "time" && exactTime) {
      html = exactTime;
    } else if (fmt === "both" && exactTime && d.delai < 60) {
      html = `${d.delai}&#160;min<span class="exact-t">(${exactTime})</span>`;
    } else if (fmt !== "minutes" && d.delai >= 60 && exactTime) {
      html = exactTime;
    } else {
      html = `${d.delai}&#160;min`;
    }

    if (c.show_realtime && d.temps_reel && d.delai !== 0) {
      html += RT_ICON;
    }
    if (c.show_delay && Number(d.retard) >= 2) {
      html += `<span class="late" title="Retard">+${Number(d.retard)}</span>`;
    }
    if (d.leaveIn !== undefined) {
      const lbl = d.leaveIn === 0 ? "Partir" : `${d.leaveIn}&#160;m`;
      html += `<span class="walk-pill ${d.leaveIn === 0 ? "now" : ""}" title="Temps avant de partir à pied">${WALK_ICON}<span>${lbl}</span></span>`;
    }
    return html;
  }

  _showLine(deps) {
    const mode = this._config.show_line;
    if (mode === true || mode === "true") return true;
    if (mode === false || mode === "false") return false;
    return new Set(deps.map((d) => d.ligne)).size > 1;
  }

  _alertsHtml(alerts, entities) {
    if (!alerts.length) return "";
    const level = Math.max(...alerts.map(alertLevel));
    const multiLines = new Set(entities.map((e) => e.attributes.ligne)).size > 1;
    const text = alerts
      .map((a) => {
        const msg = (a.message || "").slice(0, 220);
        const prefix =
          multiLines && a._lines?.length ? `[${esc(a._lines.join("/"))}] ` : "";
        return `${prefix}<b>${esc(a.titre)}</b>${msg && msg !== a.titre ? ` — ${esc(msg)}` : ""}`;
      })
      .join(`<span class="a-sep">◆</span>`);
    const chars = alerts.reduce(
      (n, a) => n + (a.titre || "").length + Math.min((a.message || "").length, 220),
      0
    );
    const dur = Math.max(12, Math.round(chars * 0.16));
    const open = !!this._alertsOpen;
    const detail = open
      ? `<div class="a-detail">${alerts
          .map(
            (a) => `
            <div class="a-item sev-${alertLevel(a)}">
              <span class="a-cause">${causeIcon(a)}</span>
              <div class="a-body">
                <div class="a-head">
                  ${
                    multiLines && a._lines?.length
                      ? a._lines
                          .map(
                            (l) =>
                              `<span class="a-line" style="background:${esc(
                                this._lineColor(l, entities)
                              )}">${esc(l)}</span>`
                          )
                          .join("")
                      : ""
                  }
                  <span class="a-type">${esc(ALERT_LABELS[alertLevel(a)])}</span>
                  <span class="a-when">${esc(alertPeriod(a))}</span>
                </div>
                <div class="a-title">${esc(a.titre)}</div>
                ${a.message && a.message !== a.titre ? `<div class="a-msg">${esc(a.message)}</div>` : ""}
              </div>
            </div>`
          )
          .join("")}</div>`
      : "";
    return `
      <div class="alerts sev-${level} ${open ? "open" : ""}" role="button" tabindex="0"
           aria-expanded="${open}" title="${open ? "Masquer" : "Afficher"} le détail des alertes">
        <span class="a-chip">${ALERT_ICON}<span>${esc(ALERT_LABELS[level])}</span>${
          alerts.length > 1 ? `<span class="a-count">${alerts.length}</span>` : ""
        }</span>
        <div class="a-track"><span class="a-text" style="animation-duration:${dur}s">${text}</span></div>
        <span class="a-chev" aria-hidden="true">▾</span>
      </div>
      ${detail}`;
  }

  _label(i) {
    const labels = this._config.labels || [];
    return labels[Math.min(i, labels.length - 1)] || "Suivant";
  }

  _headerTexts(entities) {
    const direction = this._config.header || entities[0].attributes.direction;
    return {
      prefix: direction ? this._config.header_prefix : "",
      main: direction || this._selected || "",
      via: this._config.via,
      station:
        this._config.show_station && this._selected && this._selected !== direction
          ? this._selected
          : "",
    };
  }

  _cssVars(color) {
    const c = this._config;
    const pairs = [
      ["--tcl-header-bg", c.header_bg],
      ["--tcl-clock", c.clock_color],
      ["--tcl-label", c.label_color],
      ["--tcl-value", c.value_color],
      ["--tcl-led", c.led_color],
      ["--tcl-line", color],
    ];
    return pairs
      .filter(([, v]) => v)
      .map(([k, v]) => `${k}:${v}`)
      .join(";");
  }

  /* ---------- montage unique + rendu incrémental ---------- */

  _ensureShell() {
    if (!this.shadowRoot || this._shellMounted) return;
    this._shellMounted = true;
    this.shadowRoot.innerHTML = `
      <style>${CSS}</style>
      <ha-card>
        <h1 class="card-title" hidden></h1>
        <div class="selector-slot"></div>
        <div class="biv-slot"></div>
      </ha-card>`;
    this._elTitle = this.shadowRoot.querySelector(".card-title");
    this._elSelector = this.shadowRoot.querySelector(".selector-slot");
    this._elBivSlot = this.shadowRoot.querySelector(".biv-slot");
  }

  _render() {
    if (!this._hass || !this.shadowRoot || !this._config) return;
    this._ensureShell();

    const active = this.shadowRoot.activeElement;
    if (active && active.id === "station") return;

    const c = this._config;
    const entities = this._entities();
    const stations = this._stations(entities);

    // 1. Titre de carte
    const titleVal = c.title || "";
    if (titleVal !== this._sigTitle) {
      this._sigTitle = titleVal;
      this._elTitle.textContent = titleVal;
      this._elTitle.hidden = !titleVal;
    }

    // Aucune entité trouvée
    if (stations.size === 0) {
      if (this._sigStyle !== "empty") {
        this._resetSigs();
        this._sigStyle = "empty";
        this._elSelector.innerHTML = "";
        this._elBivSlot.innerHTML = `<div class="empty">Aucune entité TCL trouvée.
          Ajoutez l'intégration TCL ou choisissez des entités dans l'éditeur
          de la carte.</div>`;
      }
      return;
    }

    if (!this._selected || !stations.has(this._selected)) {
      this._selected = stations.keys().next().value;
    }

    // 2. Sélecteur de stations (pilules si <= 4 stations, menu déroulant sinon)
    const stationNames = [...stations.keys()];
    const selectorSig = c.show_selector
      ? `${this._selected}|${stationNames.join("\0")}`
      : "";
    if (selectorSig !== this._sigSelector) {
      this._sigSelector = selectorSig;
      if (!c.show_selector) {
        this._elSelector.innerHTML = "";
      } else if (stationNames.length <= 4) {
        this._elSelector.innerHTML = `<div class="station-pills">${stationNames
          .map(
            (n) =>
              `<button type="button" class="pill ${
                n === this._selected ? "active" : ""
              }" data-station="${esc(n)}">${esc(n)}</button>`
          )
          .join("")}</div>`;
        this._elSelector.querySelectorAll(".pill").forEach((btn) => {
          btn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            this._selected = btn.dataset.station;
            this._scheduleRender(true);
          });
        });
      } else {
        this._elSelector.innerHTML = `<select id="station">${stationNames
          .map(
            (n) =>
              `<option value="${esc(n)}" ${
                n === this._selected ? "selected" : ""
              }>${esc(n)}</option>`
          )
          .join("")}</select>`;
        this._elSelector.querySelector("#station")?.addEventListener("change", (ev) => {
          this._selected = ev.target.value;
          this._scheduleRender(true);
        });
      }
    }

    const stationEntities = stations.get(this._selected);
    this._mainEntityId = stationEntities[0].entity_id;
    this._activeEntityIds = stationEntities.map((e) => e.entity_id);
    const mode = stationEntities[0].attributes.mode || "metro";
    const walkTime = this._effectiveWalkTime(stationEntities);
    const deps = this._departures(stationEntities, walkTime);
    const style =
      c.style === "auto"
        ? mode === "metro" || mode === "funiculaire"
          ? "metro"
          : "tram"
        : c.style;
    const line = stationEntities[0].attributes.ligne || "";
    const color = this._lineColor(line, stationEntities);
    const unavailable = stationEntities.every((e) => e.state === "unavailable");
    const now = new Date();

    // 3. Squelette du panneau (reconstruit uniquement si style ou options structurelles changent)
    const shellSig = `${style}|${!!c.compact}|${!!c.show_clock}|${!!c.show_date}|${c.tap_action}`;
    if (shellSig !== this._sigStyle) {
      this._sigStyle = shellSig;
      this._sigHeader = null;
      this._sigRows = null;
      this._sigClock = null;
      this._sigDate = null;
      this._sigAlerts = null;
      this._sigCssVars = null;
      this._mountBivShell(style);
    }

    const biv = this._elBiv;
    const cssVars = this._cssVars(color);
    if (cssVars !== this._sigCssVars) {
      this._sigCssVars = cssVars;
      biv.setAttribute("style", cssVars);
    }

    // 4. En-tête (mis à jour uniquement si ligne/direction/via/station changent -> pas de flash d'icône)
    const headerHtml = this._buildHeaderHtml(style, line, color, stationEntities);
    if (headerHtml !== this._sigHeader) {
      this._sigHeader = headerHtml;
      this._elHeaderSlot.innerHTML = headerHtml;
      const refBtn = this._elHeaderSlot.querySelector(".refresh-btn");
      if (refBtn) {
        refBtn.addEventListener("click", (ev) => this._triggerRefresh(ev));
        if (this._refreshing) refBtn.classList.add("spinning");
      }
    }

    // 5. Horloge & Date (textContent direct, O(1))
    const timeStr = hhmm(now);
    if (this._elClock && timeStr !== this._sigClock) {
      this._sigClock = timeStr;
      this._elClock.textContent = timeStr;
    }
    const dateStr = now.toLocaleDateString("fr-FR");
    if (this._elDate && dateStr !== this._sigDate) {
      this._sigDate = dateStr;
      this._elDate.textContent = dateStr;
    }

    // 6. Rangées de départs
    const rowsHtml =
      style === "metro"
        ? this._buildMetroRowsHtml(deps, stationEntities, unavailable)
        : this._buildTramRowsHtml(deps, stationEntities, unavailable);
    if (rowsHtml !== this._sigRows) {
      this._sigRows = rowsHtml;
      this._elRows.innerHTML = rowsHtml;
    }

    // 7. Bandeau d'alertes (jamais réinitialisé pendant son défilement sauf changement réel)
    const alerts = this._alerts(stationEntities);
    const alertsHtml = this._alertsHtml(alerts, stationEntities);
    if (alertsHtml !== this._sigAlerts) {
      this._sigAlerts = alertsHtml;
      this._elAlertsSlot.innerHTML = alertsHtml;
      this._bindAlerts();
    }
  }

  _mountBivShell(style) {
    const c = this._config;
    const compactCls = c.compact ? " compact" : "";
    const clickCls = c.tap_action === "none" ? " no-click" : "";

    if (style === "metro") {
      this._elBivSlot.innerHTML = `
        <div class="biv metro${compactCls}${clickCls}">
          <div class="header-slot"></div>
          <div class="m-screen">
            ${c.show_clock ? `<span class="m-clock"></span>` : ""}
            <div class="m-rows"></div>
          </div>
          <div class="alerts-slot"></div>
        </div>`;
      this._elBiv = this._elBivSlot.querySelector(".biv");
      this._elHeaderSlot = this._elBiv.querySelector(".header-slot");
      this._elClock = this._elBiv.querySelector(".m-clock");
      this._elDate = null;
      this._elRows = this._elBiv.querySelector(".m-rows");
      this._elAlertsSlot = this._elBiv.querySelector(".alerts-slot");
    } else {
      const footer =
        c.show_date || c.show_clock
          ? `<div class="t-footer">
              <span class="t-fdate"></span>
              <span class="t-ftime"></span>
            </div>`
          : "";
      this._elBivSlot.innerHTML = `
        <div class="biv tram${compactCls}${clickCls}">
          <div class="header-slot"></div>
          <div class="t-screen">
            <div class="t-inner">
              <div class="t-rows"></div>
              ${footer}
            </div>
            <div class="t-dots"></div>
          </div>
          <div class="alerts-slot"></div>
        </div>`;
      this._elBiv = this._elBivSlot.querySelector(".biv");
      this._elHeaderSlot = this._elBiv.querySelector(".header-slot");
      this._elClock = c.show_clock ? this._elBiv.querySelector(".t-ftime") : null;
      this._elDate = c.show_date ? this._elBiv.querySelector(".t-fdate") : null;
      this._elRows = this._elBiv.querySelector(".t-rows");
      this._elAlertsSlot = this._elBiv.querySelector(".alerts-slot");
    }

    this._elBiv.addEventListener("click", () => this._handleCardClick());
  }

  _bindAlerts() {
    const ticker = this._elAlertsSlot.querySelector(".a-text");
    if (ticker) {
      const dur = parseFloat(ticker.style.animationDuration) || 20;
      ticker.style.animationDelay = `-${(Date.now() / 1000) % dur}s`;
    }
    const banner = this._elAlertsSlot.querySelector(".alerts");
    if (banner) {
      const toggle = (ev) => {
        ev.stopPropagation();
        this._alertsOpen = !this._alertsOpen;
        this._sigAlerts = null;
        this._render();
        this._elAlertsSlot.querySelector(".alerts")?.focus();
      };
      banner.addEventListener("click", toggle);
      banner.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          toggle(ev);
        }
      });
    }
    this._elAlertsSlot
      .querySelector(".a-detail")
      ?.addEventListener("click", (ev) => ev.stopPropagation());
  }

  _buildHeaderHtml(style, line, color, entities) {
    const c = this._config;
    if (!c.show_header) return "";
    const t = this._headerTexts(entities);
    const refreshBtn = c.show_refresh
      ? `<button type="button" class="refresh-btn" title="Rafraîchir maintenant" aria-label="Rafraîchir">${REFRESH_ICON}</button>`
      : "";

    if (style === "metro") {
      return `<div class="m-header">
        ${lineIconHtml(c.line_icon, line, color)}
        <span class="m-dir">
          ${t.station ? `<span class="m-station">${esc(t.station)}</span>` : ""}
          <span class="m-dir-line">
            ${t.prefix ? `<span class="m-prefix">${esc(t.prefix)}</span> ` : ""}
            <span class="m-name">${esc(upper(t.main))}</span>
          </span>
        </span>
        ${t.via ? `<span class="m-via">${esc(t.via)}</span>` : ""}
        ${refreshBtn}
      </div>`;
    }
    return `<div class="t-header">
      ${lineIconHtml(c.line_icon, line, color)}
      <span class="t-dir">
        ${t.station ? `<span class="t-station">${esc(t.station)}</span>` : ""}
        <span>${t.prefix ? esc(t.prefix) + " " : ""}<b>${esc(t.main)}</b>${
          t.via ? ` <small>${esc(t.via)}</small>` : ""
        }</span>
      </span>
      ${refreshBtn}
    </div>`;
  }

  _buildMetroRowsHtml(deps, entities, unavailable) {
    const c = this._config;
    const multi = this._showLine(deps);
    if (!deps.length) {
      return `<div class="m-row"><span class="m-lbl">${esc(this._label(0))}</span>
        <span class="m-val off">:&#160;${unavailable ? "indisponible" : "— —"}</span></div>`;
    }
    return deps
      .map((d, i) => {
        const value = this._timeHtml(
          d,
          `<span class="m-rowpicto blink">${vehiclePicto(d.mode)}</span>`,
          "proche"
        );
        const theo = c.show_realtime && d.temps_reel === false && !d.annule;
        const badge = multi
          ? `<span class="rowline" style="background:${esc(
              this._lineColor(d.ligne, entities)
            )}">${esc(d.ligne)}</span>`
          : "";
        const cls = [
          "m-row",
          d.annule ? "is-cancel" : "",
          d.missed ? "is-missed" : "",
        ]
          .filter(Boolean)
          .join(" ");
        return `
          <div class="${cls}" title="${esc(departureTooltip(d))}">
            <span class="m-lbl">${badge}${esc(this._label(i))}</span>
            <span class="m-val ${theo ? "theo" : ""}">:&#160;${value}</span>
          </div>`;
      })
      .join("");
  }

  _buildTramRowsHtml(deps, entities, unavailable) {
    const c = this._config;
    const multi = this._showLine(deps);
    if (!deps.length) {
      return `<div class="t-row"><span class="t-dest">${
        unavailable ? "SERVICE INDISPONIBLE" : "PAS DE PASSAGE ANNONCE"
      }</span></div>`;
    }
    return deps
      .map((d) => {
        const delay = this._timeHtml(
          d,
          `<span class="t-rowpicto blink">${vehiclePicto(d.mode)}</span>`,
          "&gt;&gt;",
          true
        );
        const theo = c.show_realtime && d.temps_reel === false && !d.annule;
        const badge = multi
          ? `<span class="rowline" style="background:${esc(
              this._lineColor(d.ligne, entities)
            )}">${esc(d.ligne)}</span>`
          : "";
        const cls = [
          "t-row",
          theo ? "theo" : "",
          d.annule ? "is-cancel" : "",
          d.missed ? "is-missed" : "",
        ]
          .filter(Boolean)
          .join(" ");
        return `
          <div class="${cls}" title="${esc(departureTooltip(d))}">
            ${badge}
            <span class="t-dest">${c.show_destination ? esc(upper(d.destination)) : ""}</span>
            <span class="t-delay">${delay}</span>
          </div>`;
      })
      .join("");
  }
}

/* ────────────────────────── Styles ────────────────────────── */

const CSS = `
  :host { display: block; --tcl-ui-font: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }
  ha-card { overflow: hidden; font-family: var(--tcl-ui-font); }
  .empty { padding: 16px; color: var(--secondary-text-color); line-height: 1.4; font-size: 13.5px; }
  .card-title { font-size: 15px; font-weight: 700; letter-spacing: -.01em; margin: 14px 16px 0; }
  select {
    margin: 12px 16px 4px; padding: 6px 10px; border-radius: 8px;
    background: var(--secondary-background-color); color: var(--primary-text-color);
    border: 1px solid var(--divider-color); font: 500 13px/1.2 var(--tcl-ui-font);
    max-width: calc(100% - 32px);
  }
  .station-pills {
    display: flex; flex-wrap: wrap; gap: 6px; padding: 12px 16px 0;
  }
  .pill {
    padding: 5px 11px; border-radius: 999px; font: 600 12px/1.2 var(--tcl-ui-font);
    border: 1px solid var(--divider-color);
    background: color-mix(in srgb, var(--primary-text-color, #111) 5%, transparent);
    color: var(--secondary-text-color); cursor: pointer;
    transition: background .15s ease, color .15s ease, border-color .15s ease;
  }
  .pill:hover { color: var(--primary-text-color); }
  .pill.active {
    background: var(--primary-text-color);
    color: var(--ha-card-background, var(--card-background-color, #fff));
    border-color: transparent;
  }

  .biv {
    margin: 12px 16px 16px; border-radius: 14px; overflow: hidden;
    border: 1px solid #000; padding: 5px;
    /* boîtier en aluminium anodisé */
    background: linear-gradient(160deg, #3a3e44, #1d2024 45%, #121417);
    box-shadow: 0 8px 22px rgba(0,0,0,.5), inset 0 1px 0 rgba(255,255,255,.18),
                inset 0 -1px 0 rgba(0,0,0,.6);
    line-height: 1.15; cursor: pointer;
    container-type: inline-size; container-name: biv;
    transition: box-shadow .2s ease;
  }
  .biv.no-click { cursor: default; }
  .biv:not(.no-click):hover {
    box-shadow: 0 12px 28px rgba(0,0,0,.55), inset 0 1px 0 rgba(255,255,255,.18);
  }
  .header-slot:empty, .alerts-slot:empty { display: none; }
  .biv > :not(:empty):first-child > :first-child { border-radius: 9px 9px 0 0; }
  .biv > :not(:empty):last-child > :last-child { border-radius: 0 0 9px 9px; }
  .m-screen, .t-screen { border-radius: 0; }
  .header-slot:empty + .m-screen, .header-slot:empty + .t-screen { border-radius: 9px 9px 0 0; }
  .m-screen:has(+ .alerts-slot:empty), .t-screen:has(+ .alerts-slot:empty) { border-radius: 0 0 9px 9px; }
  .header-slot:empty + .m-screen:has(+ .alerts-slot:empty),
  .header-slot:empty + .t-screen:has(+ .alerts-slot:empty) { border-radius: 9px; }

  /* bouton de rafraîchissement discret */
  .refresh-btn {
    flex: none; margin-left: auto; width: 28px; height: 28px; padding: 4px;
    border-radius: 50%; border: none; background: rgba(0,0,0,.14);
    color: inherit; cursor: pointer; display: inline-flex;
    align-items: center; justify-content: center;
    transition: background .15s ease, transform .15s ease;
  }
  .refresh-btn:hover { background: rgba(0,0,0,.28); }
  .refresh-btn svg { width: 17px; height: 17px; }
  .refresh-btn.spinning svg { animation: tcl-spin .65s linear infinite; }
  @keyframes tcl-spin { to { transform: rotate(360deg); } }

  /* verre de l'écran : reflet + trame fine */
  .m-screen, .t-screen { position: relative; overflow: hidden; }
  .m-screen::before {
    content: ""; position: absolute; inset: 0; pointer-events: none;
    background: repeating-linear-gradient(0deg, rgba(255,255,255,.022) 0 1px, transparent 1px 3px);
  }
  .m-screen::after, .t-screen::after {
    content: ""; position: absolute; inset: 0; pointer-events: none;
    background: linear-gradient(165deg, rgba(255,255,255,.075), rgba(255,255,255,0) 38%);
  }

  /* temps réel, retards, suppressions, temps de marche */
  .rt { width: .62em; height: .62em; margin-left: .35em; flex: none;
        align-self: flex-start; margin-top: -.05em;
        animation: tcl-rt 2.4s ease-in-out infinite; }
  @keyframes tcl-rt { 0%,100% { opacity: 1 } 50% { opacity: .45 } }
  .exact-t { margin-left: .35em; font-size: .72em; opacity: .78; font-weight: 600; }
  .late { margin-left: .4em; padding: 0 .32em; border-radius: 4px;
          font-size: .68em; line-height: 1.45; background: #e5332a; color: #fff;
          text-shadow: none; letter-spacing: 0; align-self: center; }
  .walk-pill {
    margin-left: .45em; padding: 1px .42em 1px .26em; border-radius: 999px;
    display: inline-flex; align-items: center; gap: 2px;
    font-size: .56em; line-height: 1.45; font-weight: 800; letter-spacing: 0;
    background: rgba(57, 230, 57, .18); color: #8aff8a;
    border: 1px solid rgba(57, 230, 57, .55); text-shadow: none;
    align-self: center; white-space: nowrap;
  }
  .walk-pill.now {
    background: #39e639; color: #081808; border-color: #39e639;
    animation: tcl-pulse 1.4s ease-in-out infinite;
  }
  .walk-pill svg { width: 1.15em; height: 1.15em; flex: none; }
  .is-missed { opacity: .42 !important; }
  .cancel { color: #ff4d4d; letter-spacing: 1px; font-size: .8em;
            text-shadow: 0 0 6px rgba(255,77,77,.6); }
  .is-cancel .m-lbl, .is-cancel .t-dest { text-decoration: line-through;
            text-decoration-thickness: 2px; opacity: .6; }
  .rowline { display: inline-flex; align-items: center; justify-content: center;
             min-width: 2.1em; height: 1.45em; padding: 0 .3em; margin-right: .45em;
             border-radius: 4px; color: #fff; font-size: .74em; font-weight: 800;
             letter-spacing: 0; text-shadow: none; vertical-align: middle;
             font-family: Arial, Helvetica, sans-serif; }
  .t-row .rowline { flex: none; margin-right: 0; }

  /* bandeau d'alertes trafic : étiquette + texte LED défilant */
  .alerts {
    --sev: #f2a900; --sev-ink: #111; --sev-led: #ffc23d;
    display: flex; align-items: center; gap: 10px; padding: 6px 10px 6px 6px;
    background: #0b0b0c; border-top: 1px solid #2a2a2a;
    font-family: Arial, Helvetica, sans-serif; font-size: 13px; overflow: hidden;
    cursor: pointer; outline: none;
  }
  .alerts:focus-visible { box-shadow: inset 0 0 0 2px var(--sev); }
  .alerts:hover .a-text { animation-play-state: paused; }
  .alerts.sev-0 { --sev: #2f7fd1; --sev-ink: #fff; --sev-led: #9fcbff; }
  .alerts.sev-1 { --sev: #f2a900; --sev-ink: #111; --sev-led: #ffc23d; }
  .alerts.sev-2 { --sev: #ef6c00; --sev-ink: #fff; --sev-led: #ff9a3d; }
  .alerts.sev-3 { --sev: #d6261c; --sev-ink: #fff; --sev-led: #ff5a4d; }
  .a-chip {
    flex: none; display: inline-flex; align-items: center; gap: 5px;
    padding: 4px 8px 4px 6px; border-radius: 5px;
    background: var(--sev); color: var(--sev-ink);
    font-weight: 800; font-size: 11px; letter-spacing: .6px; text-transform: uppercase;
    box-shadow: 0 0 10px color-mix(in srgb, var(--sev) 45%, transparent);
  }
  .alerts.sev-3 .a-chip { animation: tcl-pulse 1.6s ease-in-out infinite; }
  @keyframes tcl-pulse { 50% { box-shadow: 0 0 2px transparent; filter: brightness(1.15); } }
  .a-chip svg { width: 15px; height: 15px; }
  .a-count { margin-left: 2px; min-width: 16px; height: 16px; padding: 0 3px;
             border-radius: 8px; background: rgba(0,0,0,.28); color: inherit;
             display: inline-flex; align-items: center; justify-content: center;
             font-size: 10px; letter-spacing: 0; }
  .a-track { flex: 1; min-width: 0; overflow: hidden; white-space: nowrap;
             color: var(--sev-led); font-weight: 700; letter-spacing: .4px;
             text-shadow: 0 0 6px color-mix(in srgb, var(--sev-led) 60%, transparent);
             mask-image: linear-gradient(90deg, transparent, #000 4%, #000 96%, transparent); }
  .a-text { display: inline-block; padding-left: 100%;
            animation: tcl-marquee 20s linear infinite; }
  .a-text b { color: #fff; text-shadow: 0 0 6px color-mix(in srgb, var(--sev-led) 70%, transparent); }
  .a-sep { margin: 0 14px; opacity: .55; }
  .a-chev { flex: none; color: #888; font-size: 14px; transition: transform .2s ease; }
  .alerts.open .a-chev { transform: rotate(180deg); }
  @keyframes tcl-marquee { from { transform: translateX(0) } to { transform: translateX(-100%) } }

  /* détail des alertes (dépliable) */
  .a-detail { background: #141518; border-top: 1px solid #2a2a2a; padding: 8px;
              display: flex; flex-direction: column; gap: 6px; cursor: default;
              font-family: Arial, Helvetica, sans-serif; color: #e8e8e8; }
  .a-item { --sev: #f2a900; display: flex; gap: 10px; padding: 9px 10px;
            border-radius: 8px; background: #1d1f23;
            border-left: 4px solid var(--sev); }
  .a-item.sev-0 { --sev: #2f7fd1; }
  .a-item.sev-2 { --sev: #ef6c00; }
  .a-item.sev-3 { --sev: #d6261c; background: #2a1715; }
  .a-cause { flex: none; width: 22px; height: 22px; color: var(--sev); margin-top: 1px; }
  .a-cause svg { width: 100%; height: 100%; }
  .a-body { flex: 1; min-width: 0; }
  .a-head { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px;
            margin-bottom: 3px; }
  .a-line { padding: 1px 5px; border-radius: 3px; color: #fff; font-size: 10px; font-weight: 800; }
  .a-type { font-size: 10px; font-weight: 800; letter-spacing: .7px;
            text-transform: uppercase; color: var(--sev); }
  .a-when { font-size: 11px; color: #9aa0a6; }
  .a-title { font-size: 14px; font-weight: 700; line-height: 1.25; }
  .a-msg { margin-top: 3px; font-size: 12.5px; line-height: 1.4; color: #c4c7cc; }

  /* tram/bus : états « à l'approche » / « à quai » */
  .t-state { display: inline-flex; align-items: center; gap: 6px;
             font-size: .8em; letter-spacing: 1px; }
  .t-state .t-rowpicto { width: 1.75em; height: 1.75em; }
  .t-state.quai { color: #fff2c4; }

  @media (prefers-reduced-motion: reduce) {
    .a-track { white-space: normal; mask-image: none; }
    .a-text { animation: none; padding-left: 0; }
    .blink, .rt, .a-chip, .walk-pill.now, .refresh-btn.spinning svg { animation: none !important; }
  }

  /* pictogramme de ligne (officiel + repli) */
  .licon { height: 30px; width: auto; display: inline-block; flex: none; }
  .lbadge {
    flex: none; min-width: 30px; height: 30px; padding: 0 5px;
    border-radius: 6px; color: #fff; font-weight: 800; font-size: 16px;
    display: inline-flex; align-items: center; justify-content: center;
    font-family: Arial, sans-serif;
  }

  /* ─── panneau métro / funiculaire ─── */
  .m-header {
    display: flex; align-items: center; gap: 12px; padding: 10px 14px;
    background: var(--tcl-header-bg, linear-gradient(#fbd632, #f2c200 55%, #e4b000));
    border-bottom: 3px solid #c99700;
    box-shadow: inset 0 1px 0 rgba(255,255,255,.45);
    color: #111; font-family: Arial, Helvetica, sans-serif;
  }
  .m-dir { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; gap: 1px; }
  .m-station { font-size: 11px; font-weight: 700; text-transform: uppercase; opacity: .72; letter-spacing: .5px; }
  .m-prefix { font-size: 15px; font-weight: 600; }
  .m-name { font-size: 27px; font-weight: 800; letter-spacing: .5px; }
  .m-via { flex: none; font-size: 12px; font-weight: 700; text-align: right;
           white-space: pre-line; max-width: 40%; }

  .m-screen {
    display: flex; align-items: center; gap: 26px;
    padding: 16px 20px; background: #060606;
    box-shadow: inset 0 0 34px rgba(0,0,0,.9), inset 0 2px 6px rgba(0,0,0,.8);
    font-family: Arial, Helvetica, sans-serif;
  }
  .m-clock {
    flex: none; font-size: 38px; font-weight: 800;
    color: var(--tcl-clock, #39e639); text-shadow: 0 0 8px;
  }
  .m-rows { flex: 1 1 auto; min-width: 0; }
  .m-row { display: flex; align-items: center; font-size: 24px;
           font-weight: 700; padding: 2px 0; min-height: 32px; position: relative; }
  .m-row + .m-row { border-top: 1px solid rgba(255,255,255,.05); }
  .m-lbl { color: var(--tcl-label, #ff7a1a); min-width: 130px;
           text-shadow: 0 0 6px; }
  .m-val { color: var(--tcl-value, #3dc473); text-shadow: 0 0 6px;
           display: flex; align-items: center; flex-wrap: wrap; gap: 4px; }
  .m-val.theo { opacity: .6; }
  .m-val.off { color: #444; text-shadow: none; }
  .m-rowpicto { display: inline-flex; width: 26px; height: 28px;
                filter: drop-shadow(0 0 4px); }
  .m-rowpicto svg { width: 100%; height: 100%; }

  /* ─── panneau tram / bus (LED ambre, matrice de points) ─── */
  .t-header {
    display: flex; align-items: center; gap: 12px; padding: 9px 14px;
    background: var(--tcl-header-bg, linear-gradient(#5d636a, #3f4449));
    border-bottom: 2px solid #2e3236;
    box-shadow: inset 5px 0 0 var(--tcl-line, transparent),
                inset 0 1px 0 rgba(255,255,255,.12);
    color: #f0f0f0;
  }
  .t-dir { flex: 1 1 auto; display: flex; flex-direction: column; gap: 1px;
           font-size: 16px; font-family: Arial, Helvetica, sans-serif; min-width: 0; }
  .t-station { font-size: 11px; opacity: .7; text-transform: uppercase; letter-spacing: .5px; }
  .t-dir b { letter-spacing: .3px; }
  .t-dir small { font-size: 11px; opacity: .8; }

  .t-screen {
    position: relative; background: #101010;
    box-shadow: inset 0 0 30px rgba(0,0,0,.9);
  }
  .t-inner { padding: 14px 18px; }
  .t-dots {
    position: absolute; inset: 0; pointer-events: none;
    background-image: radial-gradient(circle, rgba(0,0,0,0) 0 36%, rgba(6,6,6,.25) 42%);
    background-size: 3px 3px;
  }
  .t-row + .t-row { border-top: 1px dotted rgba(255,166,26,.14); }
  .t-row {
    display: flex; align-items: center; gap: 12px; padding: 5px 0;
    font-family: Arial, Helvetica, sans-serif;
    color: var(--tcl-led, #ffa61a); font-weight: 700; font-size: 20px;
    letter-spacing: 2px; text-shadow: 0 0 7px, 0 0 2px;
  }
  .t-dest { flex: 1; min-width: 0; }
  .t-delay { flex: none; display: inline-flex; align-items: center; }
  .t-row.theo { opacity: .6; }
  .t-rowpicto { flex: none; width: 24px; height: 26px;
                display: inline-flex; filter: drop-shadow(0 0 4px); }
  .t-rowpicto svg { width: 100%; height: 100%; }
  .t-footer {
    display: flex; justify-content: space-between; margin-top: 10px;
    padding-top: 6px; border-top: 1px solid rgba(255,166,26,.25);
    font-family: Arial, Helvetica, sans-serif;
    color: var(--tcl-led, #ffa61a); font-size: 13px;
    letter-spacing: 2px; opacity: .9; text-shadow: 0 0 4px;
  }

  /* ─── mode compact ─── */
  .biv.compact { margin: 8px 10px 10px; padding: 4px; border-radius: 11px; }
  .biv.compact .m-header, .biv.compact .t-header { padding: 6px 10px; gap: 8px; }
  .biv.compact .m-name { font-size: 20px; }
  .biv.compact .m-prefix { font-size: 12px; }
  .biv.compact .licon { height: 22px; }
  .biv.compact .lbadge { height: 22px; min-width: 22px; font-size: 12px; }
  .biv.compact .m-screen { padding: 10px 12px; gap: 14px; }
  .biv.compact .m-clock { font-size: 26px; }
  .biv.compact .m-row { font-size: 18px; min-height: 24px; }
  .biv.compact .m-lbl { min-width: 90px; }
  .biv.compact .t-inner { padding: 9px 12px; }
  .biv.compact .t-row { font-size: 16px; letter-spacing: 1px; padding: 3px 0; }
  .biv.compact .t-footer { margin-top: 6px; padding-top: 4px; font-size: 11px; }

  /* cartes étroites (colonnes, mobile) */
  @container biv (max-width: 400px) {
    .m-header { gap: 8px; padding: 8px 10px; }
    .m-name { font-size: 20px; }
    .m-prefix { font-size: 12px; }
    .m-screen { gap: 14px; padding: 12px 12px; }
    .m-clock { font-size: 26px; }
    .m-row { font-size: 18px; min-height: 26px; }
    .m-lbl { min-width: 92px; }
    .licon { height: 24px; }
    .lbadge { height: 24px; min-width: 24px; font-size: 13px; }
    .t-row { font-size: 16px; letter-spacing: 1px; gap: 8px; }
    .t-inner { padding: 10px 12px; }
    .t-state { gap: 4px; letter-spacing: .5px; }
  }
  @container biv (max-width: 340px) {
    .m-screen { gap: 10px; padding: 10px 10px; }
    .m-clock { font-size: 22px; }
    .m-row { font-size: 16px; }
    .m-lbl { min-width: 76px; }
    .t-row { font-size: 15px; letter-spacing: .5px; }
    .a-chip { font-size: 9.5px; letter-spacing: .2px; padding: 3px 6px 3px 4px; }
  }

  @keyframes tcl-blink { 0%,49% {opacity:1} 50%,100% {opacity:.15} }
  .blink { animation: tcl-blink 1s step-start infinite; }
`;

/* ────────────────────────── Éditeur (contrôles natifs) ────────────────────────── */

const ED_TOGGLES = [
  ["show_header", "Bandeau direction"],
  ["show_station", "Nom de la station dans le bandeau"],
  ["show_refresh", "Bouton rafraîchir dans le bandeau"],
  ["show_clock", "Horloge"],
  ["show_date", "Date (tram)"],
  ["show_destination", "Destinations (tram)"],
  ["show_picto", "Pictos véhicule"],
  ["show_realtime", "Pastille temps réel"],
  ["show_delay", "Retards et suppressions"],
  ["show_alerts", "Alertes trafic"],
  ["show_approach", "À l'approche / à quai (tram, bus)"],
  ["show_selector", "Sélecteur multi-stations"],
  ["compact", "Mode compact"],
  ["hide_missed", "Masquer départs ratés (temps de marche)"],
];

const ED_COLORS = [
  ["line_color", "Pastille de ligne", "#0075bc"],
  ["header_bg", "Fond du bandeau", "#f2c200"],
  ["clock_color", "Horloge (déf. #39e639)", "#39e639"],
  ["label_color", "Libellés Prochain/Suivant (déf. #ff7a1a)", "#ff7a1a"],
  ["value_color", "Délais et picto (déf. #3dc473)", "#3dc473"],
  ["led_color", "LED tram (déf. #ffa61a)", "#ffa61a"],
];

class TclBivCardEditor extends HTMLElement {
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
    return { ...DEFAULTS, ...this._config };
  }

  _candidates() {
    const list = Object.values(this._hass?.states || {})
      .filter((s) => s.attributes?.tcl_biv === true)
      .map((s) => s.entity_id)
      .sort();
    const selected =
      this._config.entities || (this._config.entity ? [this._config.entity] : []);
    for (const id of selected) if (!list.includes(id)) list.push(id);
    return { list, selected };
  }

  _build() {
    if (this._built || !this._config || !this._hass) return;
    this._built = true;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    const c = this._cfg;
    const { list, selected } = this._candidates();

    const entRows = list.length
      ? list
          .map((id) => {
            const st = this._hass.states[id];
            const name = st?.attributes?.friendly_name || id;
            const line = st?.attributes?.ligne || "";
            const color =
              st?.attributes?.couleur ||
              FALLBACK_COLORS[line.toUpperCase()] ||
              "#666";
            const pill = line
              ? `<span class="ent-line" style="background:${esc(color)}">${esc(line)}</span>`
              : "";
            return `<label class="ent" data-search="${esc(`${name} ${id} ${line}`.toLowerCase())}">
              <input type="checkbox" data-ent="${esc(id)}" ${selected.includes(id) ? "checked" : ""}>
              ${pill}
              <span><b>${esc(name)}</b><small>${esc(id)}</small></span>
            </label>`;
          })
          .join("")
      : `<div class="hint">Aucun capteur TCL trouvé (attribut tcl_biv).
           Sans sélection, la carte les découvre automatiquement.</div>`;

    const hasWalk = c.walk_time !== "" || c.hide_missed || c.tap_action !== "more-info";
    const hasHeader = Boolean(c.header || c.via || c.header_prefix !== "Direction");
    const hasColors = ED_COLORS.some(([k]) => Boolean(c[k]));

    this.shadowRoot.innerHTML = `
      <style>${ED_CSS}</style>
      <div class="ed">
        <details open>
          <summary>Entités (${selected.length || "auto-découverte"})</summary>
          <div class="body">
            ${
              list.length > 4
                ? `<input type="search" class="ent-filter" placeholder="Filtrer par ligne, station ou direction…">`
                : ""
            }
            <div class="ents">${entRows}</div>
          </div>
        </details>

        <details open>
          <summary>Affichage</summary>
          <div class="body grid">
            <label>Style
              <select data-k="style">
                <option value="auto" ${c.style === "auto" ? "selected" : ""}>Auto (selon le mode)</option>
                <option value="metro" ${c.style === "metro" ? "selected" : ""}>Métro / funiculaire</option>
                <option value="tram" ${c.style === "tram" ? "selected" : ""}>Tram / bus (LED)</option>
              </select>
            </label>
            <label>Format du temps
              <select data-k="time_format">
                <option value="auto" ${c.time_format === "auto" ? "selected" : ""}>Auto (min puis HH:MM)</option>
                <option value="minutes" ${c.time_format === "minutes" ? "selected" : ""}>Minutes uniquement</option>
                <option value="time" ${c.time_format === "time" ? "selected" : ""}>Heure exacte (HH:MM)</option>
                <option value="both" ${c.time_format === "both" ? "selected" : ""}>Minutes + heure (4 min (14:32))</option>
              </select>
            </label>
            <label>Pictogramme de ligne
              <select data-k="line_icon">
                <option value="official" ${c.line_icon === "official" ? "selected" : ""}>Officiel TCL (tcl.fr)</option>
                <option value="badge" ${c.line_icon === "badge" ? "selected" : ""}>Pastille colorée</option>
                <option value="none" ${c.line_icon === "none" ? "selected" : ""}>Aucun</option>
              </select>
            </label>
            <label>Ligne sur chaque rangée
              <select data-k="show_line">
                <option value="auto" ${String(c.show_line) === "auto" ? "selected" : ""}>Auto (si plusieurs lignes)</option>
                <option value="true" ${String(c.show_line) === "true" ? "selected" : ""}>Toujours</option>
                <option value="false" ${String(c.show_line) === "false" ? "selected" : ""}>Jamais</option>
              </select>
            </label>
            <label>Nombre de départs
              <input type="number" min="1" max="10" step="1" data-k="count" value="${c.count}">
            </label>
            <label>Titre de la carte
              <input type="text" data-k="title" value="${esc(c.title)}">
            </label>
            <label class="wide">Libellés des rangs métro (séparés par virgules)
              <input type="text" data-k="labels" value="${esc(
                Array.isArray(c.labels) ? c.labels.join(", ") : c.labels
              )}">
            </label>
          </div>
        </details>

        <details ${hasWalk ? "open" : ""}>
          <summary>Temps de marche &amp; interactions</summary>
          <div class="body grid">
            <label>Temps de marche (min, vide = auto capteur)
              <input type="number" min="0" max="60" step="1" data-k="walk_time"
                     placeholder="Auto" value="${esc(c.walk_time)}">
            </label>
            <label>Action au clic sur le panneau
              <select data-k="tap_action">
                <option value="more-info" ${c.tap_action === "more-info" ? "selected" : ""}>Détail de l'entité (défaut)</option>
                <option value="refresh" ${c.tap_action === "refresh" ? "selected" : ""}>Rafraîchir les passages</option>
                <option value="none" ${c.tap_action === "none" ? "selected" : ""}>Aucune</option>
              </select>
            </label>
          </div>
        </details>

        <details ${hasHeader ? "open" : ""}>
          <summary>Bandeau personnalisé</summary>
          <div class="body grid">
            <label>Direction affichée (vide = direction configurée)
              <input type="text" data-k="header" value="${esc(c.header)}">
            </label>
            <label>Préfixe
              <input type="text" data-k="header_prefix" value="${esc(c.header_prefix)}">
            </label>
            <label class="wide">Sous-texte à droite (plusieurs lignes possibles)
              <textarea rows="2" data-k="via">${esc(c.via)}</textarea>
            </label>
          </div>
        </details>

        <details>
          <summary>Éléments visibles</summary>
          <div class="body grid toggles">
            ${ED_TOGGLES.map(
              ([k, lbl]) => `<label class="tog">
                <input type="checkbox" data-k="${k}" ${c[k] ? "checked" : ""}>
                <span>${lbl}</span>
              </label>`
            ).join("")}
          </div>
        </details>

        <details ${hasColors ? "open" : ""}>
          <summary>Couleurs personnalisées</summary>
          <div class="body grid">
            ${ED_COLORS.map(([k, lbl, fallback]) => {
              const current = c[k] || "";
              const pickerVal = isHexColor(current) ? current : fallback;
              return `<label>${lbl}
                <div class="color-row">
                  <input type="color" data-color-for="${k}" value="${esc(pickerVal)}">
                  <input type="text" data-k="${k}" placeholder="#RRGGBB" value="${esc(current)}">
                  <button type="button" class="reset-btn" data-reset="${k}" title="Réinitialiser">↺</button>
                </div>
              </label>`;
            }).join("")}
          </div>
        </details>
      </div>`;

    const root = this.shadowRoot;
    root.querySelectorAll("[data-k], [data-ent]").forEach((el) => {
      const ev = el.matches("input[type=text], input[type=number], textarea")
        ? "input"
        : "change";
      el.addEventListener(ev, () => this._changed());
    });

    // Synchronisation sélecteur couleur natif <-> champ texte + reset
    root.querySelectorAll("[data-color-for]").forEach((picker) => {
      const key = picker.dataset.colorFor;
      const text = root.querySelector(`[data-k="${key}"]`);
      picker.addEventListener("input", () => {
        if (text) text.value = picker.value;
        this._changed();
      });
      text?.addEventListener("input", () => {
        if (isHexColor(text.value)) picker.value = text.value;
      });
    });
    root.querySelectorAll("[data-reset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const text = root.querySelector(`[data-k="${btn.dataset.reset}"]`);
        if (text) {
          text.value = "";
          this._changed();
        }
      });
    });

    // Filtre de recherche dans la liste des entités
    const filter = root.querySelector(".ent-filter");
    if (filter) {
      filter.addEventListener("input", () => {
        const q = filter.value.trim().toLowerCase();
        root.querySelectorAll(".ent").forEach((row) => {
          row.style.display = !q || row.dataset.search.includes(q) ? "" : "none";
        });
      });
    }
  }

  _changed() {
    clearTimeout(this._deb);
    this._deb = setTimeout(() => this._emit(), 200);
  }

  _emit() {
    const root = this.shadowRoot;
    const config = { type: "custom:tcl-biv-card" };
    if (this._config.station) config.station = this._config.station;

    const entities = [...root.querySelectorAll("[data-ent]")]
      .filter((el) => el.checked)
      .map((el) => el.dataset.ent);
    if (entities.length) config.entities = entities;

    const read = (k) => {
      const el = root.querySelector(`[data-k="${k}"]`);
      if (!el) return undefined;
      if (el.type === "checkbox") return el.checked;
      if (el.type === "number") {
        if (el.value === "") return "";
        const n = Number(el.value);
        return Number.isFinite(n) ? n : undefined;
      }
      return el.value;
    };

    for (const [key, def] of Object.entries(DEFAULTS)) {
      const value = read(key);
      if (value === undefined) continue;
      if (key === "labels") {
        const arr = String(value)
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean);
        if (arr.length && arr.join(",") !== DEFAULTS.labels.join(",")) {
          config.labels = arr;
        }
        continue;
      }
      if (value === def || (def === "" && value === "")) continue;
      config[key] = value;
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

const ED_CSS = `
  .ed { display: flex; flex-direction: column; gap: 8px; padding: 4px 2px 12px;
        color: var(--primary-text-color); font-size: 14px;
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }
  details { border: 1px solid var(--divider-color, #444); border-radius: 10px;
            overflow: hidden; background: var(--card-background-color, transparent); }
  summary { padding: 10px 12px; font-weight: 700; font-size: 12px;
            text-transform: uppercase; letter-spacing: .7px; cursor: pointer;
            user-select: none; background: rgba(128,128,128,.08); }
  .body { padding: 10px 12px 12px; }
  .ent-filter { width: 100%; box-sizing: border-box; margin-bottom: 8px;
                padding: 7px 10px; border-radius: 8px; font: inherit;
                background: var(--secondary-background-color, #333);
                color: var(--primary-text-color, #eee);
                border: 1px solid var(--divider-color, #555); }
  .ents { display: flex; flex-direction: column; gap: 5px;
          max-height: 200px; overflow-y: auto; }
  .ent { display: flex; align-items: center; gap: 8px; padding: 6px 8px;
         border: 1px solid var(--divider-color, #444); border-radius: 8px;
         cursor: pointer; }
  .ent-line { flex: none; min-width: 26px; height: 22px; padding: 0 5px;
              border-radius: 5px; color: #fff; font-weight: 800; font-size: 12px;
              display: inline-flex; align-items: center; justify-content: center; }
  .ent b { display: block; font-weight: 600; font-size: 13px; }
  .ent small { display: block; opacity: .6; font-size: 11px; }
  .hint { opacity: .7; font-size: 13px; padding: 4px; }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  .grid label { display: flex; flex-direction: column; gap: 4px;
                font-size: 12px; opacity: .95; }
  .grid label.wide { grid-column: 1 / -1; }
  input[type=text], input[type=number], select, textarea {
    padding: 8px 10px; border-radius: 8px; font: inherit; min-width: 0;
    background: var(--secondary-background-color, #333);
    color: var(--primary-text-color, #eee);
    border: 1px solid var(--divider-color, #555);
  }
  textarea { resize: vertical; }
  .color-row { display: flex; align-items: center; gap: 6px; }
  .color-row input[type=color] {
    width: 34px; height: 34px; padding: 2px; border-radius: 6px; flex: none;
    border: 1px solid var(--divider-color, #555); background: transparent; cursor: pointer;
  }
  .color-row input[type=text] { flex: 1; }
  .reset-btn {
    flex: none; width: 30px; height: 34px; border-radius: 6px; cursor: pointer;
    border: 1px solid var(--divider-color, #555);
    background: var(--secondary-background-color, #333);
    color: var(--primary-text-color, #eee); font-size: 14px;
  }
  .toggles { grid-template-columns: 1fr 1fr; }
  .tog { flex-direction: row !important; align-items: center;
         gap: 8px !important; font-size: 13px !important; cursor: pointer; }
  .tog input { width: 18px; height: 18px; accent-color: #F8C300; flex: none; }
`;

/* ────────────────────────── Enregistrement ────────────────────────── */

if (customElements.get("tcl-biv-card")) {
  console.warn(
    `TCL-BIV-CARD v${CARD_VERSION} ignorée : une autre version (${
      window.TCL_BIV_CARD_VERSION || "ancienne"
    }) est déjà chargée. Supprimez l'ancienne ressource dans Paramètres → ` +
      "Tableaux de bord → ⋮ → Ressources (ex. /local/tcl-biv-card.js)."
  );
} else {
  window.TCL_BIV_CARD_VERSION = CARD_VERSION;
  customElements.define("tcl-biv-card", TclBivCard);
  customElements.define("tcl-biv-card-editor", TclBivCardEditor);
}

window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === "tcl-biv-card")) {
  window.customCards.push({
    type: "tcl-biv-card",
    name: "TCL BIV Card",
    preview: true,
    description:
      "Prochains départs TCL façon BIV (panneau métro jaune / afficheur LED tram) : temps réel, retards, temps de marche, alertes trafic, pictogrammes officiels.",
  });
}
