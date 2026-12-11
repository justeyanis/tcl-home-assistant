/**
 * ╔══════════════════════════════════════════════════════════════════╗
 * ║  tcl-route-card — Calculateur d'itinéraire TCL (Lyon)   v4.0.0   ║
 * ╚══════════════════════════════════════════════════════════════════╝
 *
 * Affiche l'heure d'arrivée estimée à une destination TCL si l'on part
 * Maintenant ou dans +X minutes (+5, +10, +15, +30, +1 h, ou curseur libre
 * jusqu'à +2 h via le service local `tcl.plan_route`).
 *
 * Servie et enregistrée automatiquement par l'intégration TCL Lyon.
 */

"use strict";

const ROUTE_CARD_VERSION = "4.0.1";
console.info(
  `%c TCL-ROUTE-CARD %c v${ROUTE_CARD_VERSION} `,
  "background:#0075BC;color:#fff;font-weight:700;border-radius:3px 0 0 3px",
  "background:#0a0a0a;color:#39e639;font-weight:700;border-radius:0 3px 3px 0"
);

const ROUTE_FALLBACK_COLORS = {
  A: "#E03389", B: "#0075BC", C: "#F59B00", D: "#009E49",
  F1: "#8AB927", F2: "#8AB927",
  T1: "#8C368C", T2: "#8C368C", T3: "#8C368C", T4: "#8C368C",
  T5: "#8C368C", T6: "#8C368C", T7: "#8C368C", T8: "#8C368C",
  T9: "#8C368C", T10: "#8C368C", RX: "#B61B29",
};

const ROUTE_DEFAULTS = {
  title: "",
  compact: false,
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

const ICON_WALK = `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor"
  d="M13.5 5.5a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM9.8 8.9 7 23h2.1l1.8-8 2.1 2v6h2v-7.5l-2.1-2 .6-3C14.8 12 16.8 13 19 13v-2c-1.9 0-3.5-1-4.3-2.4l-1-1.6a2.1 2.1 0 0 0-1.7-1c-.3 0-.5.1-.8.1L6 8.3V13h2V9.6l1.8-.7Z"/></svg>`;

const ICON_REFRESH = `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor"
  d="M17.65 6.35A7.95 7.95 0 0 0 12 4a8 8 0 1 0 7.75 10h-2.1A6 6 0 1 1 12 6c1.66 0 3.14.69 4.22 1.78L13 11h7V4l-2.35 2.35Z"/></svg>`;

const ICON_ALERT = `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor"
  d="M12 2 1 21h22L12 2Zm1 15h-2v2h2v-2Zm0-7h-2v5h2v-5Z"/></svg>`;

const ICON_RT = `<svg class="rt" viewBox="0 0 16 16" aria-label="Temps réel"><path fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"
  d="M3 13 A10 10 0 0 1 13 3 M3 8.4 A5.4 5.4 0 0 1 8.4 3"/><circle cx="3.6" cy="12.4" r="2" fill="currentColor"/></svg>`;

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
    this._customResult = null; // réponse live de tcl.plan_route pour décalage libre
    this._customKey = null;
    this._loadingCustom = false;
    this._alertsOpen = false;
    this._stepsExpanded = false;
    this._refreshing = false;
    this._raf = null;
    this._planDeb = null;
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
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._scheduleRender();
  }

  disconnectedCallback() {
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

  /* Trouve le trajet correspondant à l'offset courant (instantané si pré-calculé) */
  _resolveView(entity) {
    const attrs = entity.attributes || {};
    const itineraries = attrs.itineraires || [];
    const scenarios = attrs.scenarios || [];
    const offset = this._offsetMin;

    if (offset === 0) {
      const idx = Math.min(this._selectedAltIdx, Math.max(0, itineraries.length - 1));
      return {
        journey: itineraries[idx] || null,
        alternatives: itineraries,
        selectedIdx: idx,
        source: "cached",
      };
    }

    // 1. Scénario pré-calculé exact
    const exactScenario = scenarios.find((s) => Number(s.offset_min) === offset);
    if (exactScenario) {
      return {
        journey: exactScenario,
        alternatives: [],
        selectedIdx: 0,
        source: "scenario",
      };
    }

    // 2. Décalage libre déjà calculé via tcl.plan_route
    const key = `${entity.entity_id}|${offset}`;
    if (this._customKey === key && this._customResult) {
      const list = this._customResult.itineraires || [];
      const idx = Math.min(this._selectedAltIdx, Math.max(0, list.length - 1));
      return {
        journey: list[idx] || null,
        alternatives: list,
        selectedIdx: idx,
        source: "live",
      };
    }

    // 3. Repli temporaire sur le scénario le plus proche pendant le calcul live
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

    // Appel live au service local tcl.plan_route (débouncé pour le slider)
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
      // Silencieux : on conserve l'estimation la plus proche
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
        <ha-card><div class="empty">Aucun itinéraire TCL trouvé.<br>
        Ajoutez une entrée <b>Itinéraire (A → B)</b> dans Paramètres → Appareils et services → TCL Lyon.</div></ha-card>`;
      return;
    }

    const entity = this._currentEntity();
    this._selectedEntityId = entity.entity_id;
    const attrs = entity.attributes || {};
    const view = this._resolveView(entity);
    const j = view.journey;
    const alerts = c.show_alerts ? attrs.alertes || [] : [];

    // Sélecteur multi-destinations si plusieurs itinéraires dans la carte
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

    // Bandeau principal
    const routeName =
      attrs.nom || `${attrs.depart || "?"} → ${attrs.arrivee_station || "?"}`;
    const routeSub = `${attrs.depart || "?"} → ${attrs.arrivee_station || "?"}`;

    // Hero : heure d'arrivée + résumé lignes
    let heroHtml = "";
    if (!attrs.pret && !j) {
      heroHtml = `<div class="loading-box">Préparation du calculateur d'itinéraire TCL (téléchargement/indexation des horaires en cours)…</div>`;
    } else if (attrs.erreur) {
      heroHtml = `<div class="loading-box err">${rEsc(attrs.erreur)}</div>`;
    } else if (!j) {
      heroHtml = `<div class="loading-box">Aucun itinéraire trouvé pour cet horaire.</div>`;
    } else {
      const arrivalStr = rHhmm(j.arrivee);
      const leaveStr = rHhmm(j.depart_conseille);
      const reqStr = rHhmm(j.depart_demande);
      const linesHtml = (j.lignes || []).length
        ? (j.lignes || [])
            .map((code) => {
              const leg = (j.etapes || []).find(
                (e) => e.type === "transit" && e.ligne === code
              );
              return `<span class="lpill" style="background:${rEsc(
                rLineColor(code, leg?.couleur)
              )}">${rEsc(code)}</span>`;
            })
            .join(`<span class="arrow">›</span>`)
        : `<span class="lpill walk">${ICON_WALK} À pied</span>`;

      const transfersLbl =
        j.correspondances === 0
          ? "Direct"
          : j.correspondances === 1
            ? "1 corresp."
            : `${j.correspondances} corresp.`;

      const delayBadge =
        Number(j.retard) >= 2
          ? `<span class="delay-badge">+${Number(j.retard)} min</span>`
          : "";

      const rtBadge = j.temps_reel ? ICON_RT : "";

      let leaveInfo = "";
      if (this._offsetMin === 0) {
        leaveInfo =
          j.attente_min > 0
            ? `Départ conseillé <b>${leaveStr}</b> <span class="muted">(dans ${j.attente_min} min)</span>`
            : `Partez <b>maintenant</b> <span class="muted">(${leaveStr})</span>`;
      } else {
        leaveInfo = `Départ à <b>${reqStr}</b> (${rFormatOffset(this._offsetMin)}) · conseillé <b>${leaveStr}</b>`;
      }

      heroHtml = `
        <div class="hero">
          <div class="hero-left">
            <div class="hero-kicker">ARRIVÉE ESTIMÉE ${this._loadingCustom ? '<span class="calc-dot">calcul…</span>' : ""}</div>
            <div class="hero-time">${arrivalStr}${rtBadge}${delayBadge}</div>
            <div class="hero-sub">${leaveInfo}</div>
          </div>
          <div class="hero-right">
            <div class="dur-chip">${j.duree_min} min</div>
            <div class="meta-chip">${transfersLbl}</div>
            <div class="line-chain">${linesHtml}</div>
          </div>
        </div>`;
    }

    // Barre « Si je pars... » (pilules + curseur)
    const offsets = Array.isArray(c.offsets) && c.offsets.length
      ? c.offsets.map((n) => Number(n)).filter((n) => Number.isFinite(n) && n >= 0)
      : ROUTE_DEFAULTS.offsets;
    const pillsHtml = c.show_offsets
      ? `<div class="offset-pills">${offsets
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
          <button type="button" class="step-btn" data-delta="-5" title="-5 min">−5</button>
          <input type="range" class="offset-slider" min="0" max="120" step="5" value="${Math.min(120, this._offsetMin)}">
          <button type="button" class="step-btn" data-delta="5" title="+5 min">+5</button>
          <span class="slider-lbl">${
            this._offsetMin === 0 ? "Maint." : `${targetClock} (+${this._offsetMin}m)`
          }</span>
        </div>`
      : "";

    // Étapes détaillées
    const showSteps = c.show_steps && (!c.compact || this._stepsExpanded);
    const stepsHtml =
      j && (j.etapes || []).length
        ? showSteps
          ? `<div class="steps">${j.etapes
              .map((st) => {
                if (st.type === "walk") {
                  const dist = st.distance_m ? ` · ${st.distance_m} m` : "";
                  return `<div class="step walk">
                    <span class="s-icon">${ICON_WALK}</span>
                    <div class="s-main">
                      <span class="s-title">Marche ${st.duree_min} min${dist}</span>
                      <span class="s-sub">${rEsc(st.depart)} → ${rEsc(st.arrivee)}</span>
                    </div>
                    <span class="s-time">${rHhmm(st.heure_depart)}</span>
                  </div>`;
                }
                const stopWord = st.arrets > 1 ? "arrêts" : "arrêt";
                const ret =
                  Number(st.retard) >= 2
                    ? `<span class="s-delay">+${Number(st.retard)}</span>`
                    : "";
                return `<div class="step transit">
                  <span class="s-badge" style="background:${rEsc(
                    rLineColor(st.ligne, st.couleur)
                  )}">${rEsc(st.ligne)}</span>
                  <div class="s-main">
                    <span class="s-title">${rEsc(st.depart)} → ${rEsc(st.arrivee)}${ret}</span>
                    <span class="s-sub">Dir. ${rEsc(st.direction)} · ${st.arrets} ${stopWord} · ${st.duree_min} min</span>
                  </div>
                  <span class="s-time"><b>${rHhmm(st.heure_depart)}</b><small>${rHhmm(st.heure_arrivee)}</small></span>
                </div>`;
              })
              .join("")}</div>`
          : `<button type="button" class="expand-steps">Afficher les ${j.etapes.length} étapes ▾</button>`
        : "";

    // Départs suivants (alternatives)
    const altsHtml =
      c.show_alternatives && view.alternatives.length > 1
        ? `<div class="alts">
            <span class="alts-lbl">Départs suivants</span>
            <div class="alts-list">${view.alternatives
              .slice(0, 4)
              .map(
                (alt, idx) => `<button type="button" class="alt-chip ${
                  idx === view.selectedIdx ? "active" : ""
                }" data-alt="${idx}">
                  <b>${rHhmm(alt.depart_conseille)} → ${rHhmm(alt.arrivee)}</b>
                  <small>${alt.duree_min} min</small>
                </button>`
              )
              .join("")}</div>
          </div>`
        : "";

    // Alertes trafic des lignes empruntées
    let alertsHtml = "";
    if (alerts.length) {
      const maxLvl = Math.max(...alerts.map(rAlertLevel));
      alertsHtml = `<div class="r-alerts sev-${maxLvl} ${this._alertsOpen ? "open" : ""}" role="button" tabindex="0">
          ${ICON_ALERT}
          <span class="ra-txt">${alerts.length} alerte${alerts.length > 1 ? "s" : ""} sur le trajet : <b>${rEsc(alerts[0].titre)}</b></span>
          <span class="ra-chev">▾</span>
        </div>
        ${
          this._alertsOpen
            ? `<div class="r-alert-list">${alerts
                .map(
                  (a) => `<div class="ra-item sev-${rAlertLevel(a)}">
                    <div class="ra-head">
                      ${(a.lignes || [])
                        .map(
                          (l) =>
                            `<span class="lpill sm" style="background:${rEsc(
                              rLineColor(l)
                            )}">${rEsc(l)}</span>`
                        )
                        .join("")}
                      <b>${rEsc(a.titre)}</b>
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
      <ha-card>
        ${c.title ? `<h1 class="card-title">${rEsc(c.title)}</h1>` : ""}
        ${destTabs}
        <div class="rcard ${c.compact ? "compact" : ""}">
          <div class="r-header">
            <div class="r-titles" title="Voir les détails de l'entité">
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
        </div>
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
      btn.addEventListener("click", () => this._setOffset(Number(btn.dataset.off)));
    });
    root.querySelectorAll(".step-btn").forEach((btn) => {
      btn.addEventListener("click", () =>
        this._setOffset(this._offsetMin + Number(btn.dataset.delta))
      );
    });
    const slider = root.querySelector(".offset-slider");
    if (slider) {
      slider.addEventListener("input", () => this._setOffset(Number(slider.value)));
    }
    root.querySelectorAll(".alt-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        this._selectedAltIdx = Number(btn.dataset.alt) || 0;
        this._scheduleRender();
      });
    });
    root.querySelector(".expand-steps")?.addEventListener("click", () => {
      this._stepsExpanded = !this._stepsExpanded;
      this._scheduleRender();
    });
    root.querySelector(".r-alerts")?.addEventListener("click", () => {
      this._alertsOpen = !this._alertsOpen;
      this._scheduleRender();
    });
  }
}

/* ────────────────────────── Styles ────────────────────────── */

const ROUTE_CSS = `
  :host { display: block; }
  ha-card { overflow: hidden; }
  .empty { padding: 16px; line-height: 1.45; opacity: .85; }
  .card-title { font-size: 1.1em; margin: 12px 16px 0; }
  .dest-tabs { display: flex; flex-wrap: wrap; gap: 6px; padding: 12px 16px 0; }
  .dtab {
    padding: 5px 11px; border-radius: 999px; font-size: 12px; font-weight: 700;
    border: 1px solid var(--divider-color, #444);
    background: var(--secondary-background-color, #222);
    color: var(--primary-text-color, #eee); cursor: pointer;
  }
  .dtab.active { background: #0075BC; color: #fff; border-color: #0075BC; }

  .rcard {
    margin: 12px 16px 16px; border-radius: 14px; overflow: hidden;
    background: #13161b; color: #f1f3f5; border: 1px solid rgba(255,255,255,.08);
    box-shadow: 0 8px 22px rgba(0,0,0,.35);
    font-family: Arial, Helvetica, sans-serif;
    container-type: inline-size; container-name: route;
  }
  .r-header {
    display: flex; align-items: center; gap: 10px; padding: 11px 14px;
    background: linear-gradient(135deg, #1c2430, #141922);
    border-bottom: 1px solid rgba(255,255,255,.08);
  }
  .r-titles { flex: 1; min-width: 0; cursor: pointer; }
  .r-name { font-size: 15px; font-weight: 800; letter-spacing: .2px; }
  .r-sub { font-size: 11.5px; color: #9aa4b2; margin-top: 2px; }
  .r-refresh {
    flex: none; width: 30px; height: 30px; border-radius: 50%; border: none;
    background: rgba(255,255,255,.08); color: #dce3ec; cursor: pointer;
    display: inline-flex; align-items: center; justify-content: center;
  }
  .r-refresh:hover { background: rgba(255,255,255,.16); }
  .r-refresh svg { width: 17px; height: 17px; }
  .r-refresh.spinning svg { animation: r-spin .65s linear infinite; }
  @keyframes r-spin { to { transform: rotate(360deg); } }

  .loading-box { padding: 18px 16px; font-size: 13px; color: #b7c0cc; line-height: 1.4; }
  .loading-box.err { color: #ff7b72; }

  .hero {
    display: flex; align-items: center; justify-content: space-between;
    gap: 12px; padding: 14px 16px 12px;
    background: radial-gradient(circle at top right, rgba(0,117,188,.18), transparent 60%);
  }
  .hero-kicker {
    font-size: 10.5px; font-weight: 800; letter-spacing: .9px; color: #8b98a9;
    display: flex; align-items: center; gap: 8px;
  }
  .calc-dot { color: #f2c200; text-transform: none; letter-spacing: 0; }
  .hero-time {
    font-size: 38px; font-weight: 800; line-height: 1.05; margin: 3px 0 4px;
    color: #39e639; text-shadow: 0 0 12px rgba(57,230,57,.28);
    display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  }
  .rt { width: 16px; height: 16px; color: #39e639; }
  .delay-badge {
    font-size: 12px; font-weight: 800; padding: 2px 7px; border-radius: 5px;
    background: #e5332a; color: #fff; text-shadow: none;
  }
  .hero-sub { font-size: 12.5px; color: #cdd5df; }
  .hero-sub .muted { color: #8b98a9; }

  .hero-right { display: flex; flex-direction: column; align-items: flex-end; gap: 5px; flex: none; }
  .dur-chip {
    padding: 4px 10px; border-radius: 8px; background: #f2c200; color: #111;
    font-size: 15px; font-weight: 800;
  }
  .meta-chip { font-size: 11.5px; color: #9aa4b2; font-weight: 600; }
  .line-chain { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; justify-content: flex-end; }
  .lpill {
    display: inline-flex; align-items: center; justify-content: center; gap: 3px;
    min-width: 24px; height: 22px; padding: 0 6px; border-radius: 5px;
    color: #fff; font-size: 12px; font-weight: 800;
  }
  .lpill.sm { min-width: 20px; height: 18px; font-size: 10px; padding: 0 5px; }
  .lpill.walk { background: #2d3644; color: #dce3ec; }
  .lpill.walk svg { width: 13px; height: 13px; }
  .arrow { color: #6c7786; font-weight: 800; }

  /* Contrôles "Si je pars dans..." */
  .controls {
    padding: 8px 14px 10px; border-top: 1px solid rgba(255,255,255,.06);
    background: #0e1116; display: flex; flex-direction: column; gap: 8px;
  }
  .offset-pills { display: flex; flex-wrap: wrap; gap: 5px; }
  .opill {
    flex: 1 0 auto; padding: 5px 8px; border-radius: 7px; font-size: 11.5px;
    font-weight: 700; border: 1px solid #2a313c; background: #181d25;
    color: #cdd5df; cursor: pointer; transition: all .15s ease;
  }
  .opill:hover { border-color: #f2c200; color: #fff; }
  .opill.active { background: #f2c200; color: #111; border-color: #f2c200; }

  .slider-row { display: flex; align-items: center; gap: 8px; }
  .step-btn {
    width: 30px; height: 26px; border-radius: 6px; border: 1px solid #2a313c;
    background: #181d25; color: #dce3ec; font-size: 11px; font-weight: 700;
    cursor: pointer; flex: none;
  }
  .step-btn:hover { border-color: #f2c200; }
  .offset-slider { flex: 1; accent-color: #f2c200; cursor: pointer; min-width: 0; }
  .slider-lbl { font-size: 11.5px; color: #9aa4b2; font-weight: 700; min-width: 82px; text-align: right; }

  /* Étapes du trajet */
  .steps { padding: 8px 14px 10px; border-top: 1px solid rgba(255,255,255,.06);
           display: flex; flex-direction: column; gap: 7px; }
  .step { display: flex; align-items: center; gap: 10px; font-size: 12.5px; }
  .s-icon { width: 28px; height: 24px; display: inline-flex; align-items: center;
            justify-content: center; color: #8b98a9; flex: none; }
  .s-icon svg { width: 17px; height: 17px; }
  .s-badge { min-width: 28px; height: 24px; padding: 0 5px; border-radius: 5px;
             color: #fff; font-weight: 800; font-size: 12px; flex: none;
             display: inline-flex; align-items: center; justify-content: center; }
  .s-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 1px; }
  .s-title { font-weight: 700; color: #eef2f6; display: flex; align-items: center; gap: 6px; }
  .s-sub { font-size: 11px; color: #8b98a9; }
  .s-delay { font-size: 10px; font-weight: 800; padding: 1px 4px; border-radius: 4px;
             background: #e5332a; color: #fff; }
  .s-time { flex: none; text-align: right; font-size: 12px; color: #cdd5df;
            display: flex; flex-direction: column; }
  .s-time small { font-size: 10.5px; color: #8b98a9; }
  .expand-steps {
    width: 100%; padding: 7px; border: none; border-top: 1px solid rgba(255,255,255,.06);
    background: #10141a; color: #9aa4b2; font-size: 11.5px; font-weight: 700; cursor: pointer;
  }

  /* Alternatives */
  .alts { padding: 8px 14px 10px; border-top: 1px solid rgba(255,255,255,.06);
          background: #0f1217; }
  .alts-lbl { display: block; font-size: 10px; font-weight: 800; letter-spacing: .7px;
              text-transform: uppercase; color: #7e8a9a; margin-bottom: 6px; }
  .alts-list { display: flex; flex-wrap: wrap; gap: 6px; }
  .alt-chip {
    display: flex; flex-direction: column; align-items: flex-start;
    padding: 5px 9px; border-radius: 8px; border: 1px solid #262e39;
    background: #171c24; color: #dce3ec; cursor: pointer; font-size: 11.5px;
  }
  .alt-chip small { font-size: 10.5px; color: #8b98a9; }
  .alt-chip.active { border-color: #39e639; background: rgba(57,230,57,.12); }

  /* Alertes trajet */
  .r-alerts {
    --sev: #f2a900; display: flex; align-items: center; gap: 8px;
    padding: 8px 12px; border-top: 1px solid rgba(255,255,255,.08);
    background: #191512; color: #ffd479; font-size: 12px; cursor: pointer;
  }
  .r-alerts.sev-0 { --sev: #2f7fd1; color: #9fcbff; background: #101822; }
  .r-alerts.sev-2 { --sev: #ef6c00; color: #ffba75; background: #22160f; }
  .r-alerts.sev-3 { --sev: #d6261c; color: #ff8a80; background: #291312; }
  .r-alerts svg { width: 16px; height: 16px; color: var(--sev); flex: none; }
  .ra-txt { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .ra-chev { flex: none; transition: transform .2s ease; }
  .r-alerts.open .ra-chev { transform: rotate(180deg); }
  .r-alert-list { padding: 8px 12px; background: #121418; display: flex; flex-direction: column; gap: 6px; }
  .ra-item { padding: 7px 9px; border-radius: 7px; background: #1a1e24;
             border-left: 3px solid #f2a900; font-size: 12px; }
  .ra-item.sev-0 { border-left-color: #2f7fd1; }
  .ra-item.sev-2 { border-left-color: #ef6c00; }
  .ra-item.sev-3 { border-left-color: #d6261c; }
  .ra-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .ra-msg { margin-top: 3px; font-size: 11.5px; color: #b7c0cc; line-height: 1.35; }

  .rcard.compact { margin: 8px 10px 10px; }
  .rcard.compact .hero { padding: 10px 12px; }
  .rcard.compact .hero-time { font-size: 30px; }

  @container route (max-width: 360px) {
    .hero { flex-direction: column; align-items: flex-start; }
    .hero-right { flex-direction: row; align-items: center; width: 100%; justify-content: space-between; }
    .hero-time { font-size: 32px; }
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
        color: var(--primary-text-color, #ddd); font-size: 14px;
        font-family: Arial, Helvetica, sans-serif; }
  .sec { font-weight: 700; margin-top: 8px; opacity: .8; text-transform: uppercase;
         font-size: 11px; letter-spacing: .7px; }
  .ents { display: flex; flex-direction: column; gap: 5px; max-height: 180px; overflow-y: auto; }
  .ent { display: flex; align-items: center; gap: 8px; padding: 6px 8px;
         border: 1px solid var(--divider-color, #444); border-radius: 8px; cursor: pointer; }
  .ent b { display: block; font-size: 13px; }
  .ent small { display: block; opacity: .6; font-size: 11px; }
  .hint { opacity: .75; font-size: 13px; }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  .grid label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; }
  .grid label.wide { grid-column: 1 / -1; }
  input[type=text], input[type=number] {
    padding: 8px 10px; border-radius: 8px; font: inherit;
    background: var(--secondary-background-color, #333);
    color: var(--primary-text-color, #eee);
    border: 1px solid var(--divider-color, #555);
  }
  .toggles { grid-template-columns: 1fr; }
  .tog { flex-direction: row !important; align-items: center; gap: 8px !important;
         font-size: 13px !important; cursor: pointer; }
  .tog input { width: 18px; height: 18px; accent-color: #F8C300; flex: none; }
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
      "Calculateur d'itinéraire TCL (heure d'arrivée si départ maintenant ou dans +X min, étapes détaillées, correspondances et alertes).",
  });
}
