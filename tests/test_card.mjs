import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const CARD_PATH = path.resolve(
  "custom_components/tcl/www/tcl-biv-card.js"
);
const ROUTE_CARD_PATH = path.resolve(
  "custom_components/tcl/www/tcl-route-card.js"
);
const MANIFEST_PATH = path.resolve(
  "custom_components/tcl/manifest.json"
);

function loadCardInSandbox(cardPath = CARD_PATH) {
  const code = fs.readFileSync(cardPath, "utf8");
  const defined = new Map();
  class FakeHTMLElement {
    constructor() {
      this._shadow = null;
    }
    attachShadow() {
      this._shadow = {
        innerHTML: "",
        activeElement: null,
        querySelector: () => null,
        querySelectorAll: () => [],
      };
      return this._shadow;
    }
    get shadowRoot() {
      return this._shadow;
    }
    dispatchEvent() {}
  }

  const sandbox = {
    console: { info() {}, warn() {}, error() {} },
    HTMLElement: FakeHTMLElement,
    CustomEvent: class CustomEvent {
      constructor(type, init) {
        this.type = type;
        this.detail = init?.detail;
      }
    },
    customElements: {
      get: (name) => defined.get(name),
      define: (name, cls) => defined.set(name, cls),
    },
    document: {
      hidden: false,
      addEventListener() {},
      removeEventListener() {},
      createElement: (tag) => new (defined.get(tag) || FakeHTMLElement)(),
    },
    window: {},
    setInterval: () => 1,
    clearInterval() {},
    setTimeout: () => 1,
    clearTimeout() {},
    requestAnimationFrame: (cb) => {
      cb();
      return 1;
    },
    cancelAnimationFrame() {},
    Date,
    Math,
    Number,
    String,
    Array,
    Object,
    Map,
    Set,
    JSON,
    encodeURIComponent,
    parseFloat,
  };
  sandbox.window = sandbox;

  vm.runInNewContext(code, sandbox, { filename: "tcl-biv-card.js" });
  return { sandbox, defined };
}

test("card version matches manifest.json", () => {
  const manifest = JSON.parse(fs.readFileSync(MANIFEST_PATH, "utf8"));
  const { sandbox } = loadCardInSandbox();
  assert.equal(sandbox.TCL_BIV_CARD_VERSION, manifest.version);
});

test("card registers custom elements and customCards metadata", () => {
  const { sandbox, defined } = loadCardInSandbox();
  assert.ok(defined.has("tcl-biv-card"));
  assert.ok(defined.has("tcl-biv-card-editor"));
  assert.equal(sandbox.customCards.length, 1);
  assert.equal(sandbox.customCards[0].type, "tcl-biv-card");
});

test("departures filtering, walk_time, hide_missed, and deterministic sort", () => {
  const { defined } = loadCardInSandbox();
  const Card = defined.get("tcl-biv-card");
  const card = new Card();
  const now = Date.now();
  const isoIn = (sec) => new Date(now + sec * 1000).toISOString();

  const entity = {
    entity_id: "sensor.tcl_b_debourg_0",
    state: "3",
    attributes: {
      tcl_biv: true,
      mode: "metro",
      ligne: "B",
      station: "Debourg",
      direction: "Charpennes",
      temps_marche: 5,
      departures: [
        { ligne: "B", destination: "Charpennes", delai: 3, heure: isoIn(200), temps_reel: true, annule: false },
        { ligne: "B", destination: "Charpennes", delai: 8, heure: isoIn(500), temps_reel: true, annule: false },
        { ligne: "B", destination: "Charpennes", delai: 8, heure: isoIn(490), temps_reel: true, annule: false },
        { ligne: "B", destination: "Charpennes", delai: 0, heure: isoIn(10), temps_reel: true, annule: false },
      ],
    },
  };

  card._config = {
    count: 5,
    show_delay: true,
    walk_time: "",
    hide_missed: false,
  };

  const walk = card._effectiveWalkTime([entity]);
  assert.equal(walk, 5);

  const deps = card._departures([entity], walk);
  // Départ dans 10 s (< 30 s) filtré ; les 3 autres conservés et triés par secs exactes
  assert.equal(deps.length, 3);
  assert.equal(deps[0].missed, true);
  assert.equal(deps[0].leaveIn, undefined);
  // Premier rattrapable : 490 s (8 min) avant 500 s (8 min) -> leaveIn = 3
  assert.equal(deps[1].missed, false);
  assert.equal(deps[1].leaveIn, 3);
  assert.ok(deps[1].secs < deps[2].secs);
  assert.equal(deps[2].leaveIn, undefined);

  // Avec hide_missed: true, le départ à 3 min est masqué
  card._config.hide_missed = true;
  const filtered = card._departures([entity], walk);
  assert.equal(filtered.length, 2);
  assert.equal(filtered[0].leaveIn, 3);
});

test("O(1) hass state change guard ignores unrelated entities", () => {
  const { defined } = loadCardInSandbox();
  const Card = defined.get("tcl-biv-card");
  const card = new Card();
  card._config = { entities: ["sensor.tcl_b_debourg_0"] };

  const tclState = { entity_id: "sensor.tcl_b_debourg_0", state: "4", attributes: { tcl_biv: true } };
  const hass1 = { states: { "sensor.tcl_b_debourg_0": tclState, "light.salon": { state: "off" } } };
  const hass2 = { states: { "sensor.tcl_b_debourg_0": tclState, "light.salon": { state: "on" } } };
  const hass3 = {
    states: {
      "sensor.tcl_b_debourg_0": { ...tclState, state: "3" },
      "light.salon": { state: "on" },
    },
  };

  assert.equal(card._hasRelevantStateChange(hass1), true);
  assert.equal(card._hasRelevantStateChange(hass2), false);
  assert.equal(card._hasRelevantStateChange(hass3), true);
});

test("tcl-route-card registers, matches manifest version, and resolves offsets", () => {
  const manifest = JSON.parse(fs.readFileSync(MANIFEST_PATH, "utf8"));
  const { sandbox, defined } = loadCardInSandbox(ROUTE_CARD_PATH);
  assert.equal(sandbox.TCL_ROUTE_CARD_VERSION, manifest.version);
  assert.ok(defined.has("tcl-route-card"));
  assert.ok(defined.has("tcl-route-card-editor"));

  const RouteCard = defined.get("tcl-route-card");
  const card = new RouteCard();
  card.setConfig({ entities: ["sensor.tcl_trajet_bureau_arrivee_estimee"] });

  const nowMs = new Date("2026-12-11T14:15:00+01:00").getTime();
  const entity = {
    entity_id: "sensor.tcl_trajet_bureau_arrivee_estimee",
    state: "2026-12-11T14:37:00+01:00",
    attributes: {
      tcl_route: true,
      nom: "Maison → Bureau",
      depart: "Debourg",
      arrivee_station: "Bellecour",
      marche_depart: 6,
      pret: true,
      itineraires: [
        {
          // Départ station à 14:19 (dans 4 min) -> trop juste pour 6 min de marche !
          depart_conseille: "2026-12-11T14:13:00+01:00",
          arrivee: "2026-12-11T14:37:00+01:00",
          duree_min: 22,
          lignes: ["B", "D"],
          etapes: [{ type: "transit", ligne: "B", heure_depart: "2026-12-11T14:19:00+01:00" }],
        },
        {
          // Départ station à 14:25 (dans 10 min) -> réaliste avec 6 min de marche !
          depart_conseille: "2026-12-11T14:19:00+01:00",
          arrivee: "2026-12-11T14:47:00+01:00",
          duree_min: 22,
          lignes: ["B", "D"],
          etapes: [{ type: "transit", ligne: "B", heure_depart: "2026-12-11T14:25:00+01:00" }],
        },
      ],
      scenarios: [
        { offset_min: 0, arrivee: "2026-12-11T14:47:00+01:00", duree_min: 22 },
        { offset_min: 15, arrivee: "2026-12-11T14:52:00+01:00", duree_min: 22 },
      ],
    },
  };

  // Départ maintenant : doit promouvoir le trajet réaliste (14:47) et proposer 14:19 en directStation
  const v0 = card._resolveView(entity, nowMs);
  assert.equal(v0.source, "cached");
  assert.equal(v0.journey.arrivee, "2026-12-11T14:47:00+01:00");
  assert.equal(v0.directStation.arrivee, "2026-12-11T14:37:00+01:00");

  // Départ +15 min -> scénario pré-calculé instantané
  card._offsetMin = 15;
  const v15 = card._resolveView(entity, nowMs);
  assert.equal(v15.source, "scenario");
  assert.equal(v15.journey.arrivee, "2026-12-11T14:52:00+01:00");
});
