"""Suite de tests unitaires pour l'intégration TCL Lyon (sans dépendance HA).

Exécution :
    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import asyncio
import importlib
import io
import json
import os
import sys
import tempfile
import time
import types
import unittest
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TZ_PARIS = ZoneInfo("Europe/Paris")


# ---------------------------------------------------------------------------
# Stubs légers pour aiohttp, voluptuous et homeassistant (tests hors HA)
# ---------------------------------------------------------------------------
def _install_stubs() -> None:
    if "aiohttp" not in sys.modules:
        aiohttp_mod = types.ModuleType("aiohttp")

        class ClientError(Exception):
            pass

        class ClientTimeout:
            def __init__(self, total=None, sock_read=None):
                self.total = total
                self.sock_read = sock_read

        class BasicAuth:
            def __init__(self, login, password="", encoding="utf-8"):
                self.login = login
                self.password = password
                self.encoding = encoding

        class ClientSession:
            pass

        aiohttp_mod.ClientError = ClientError
        aiohttp_mod.ClientTimeout = ClientTimeout
        aiohttp_mod.BasicAuth = BasicAuth
        aiohttp_mod.ClientSession = ClientSession
        sys.modules["aiohttp"] = aiohttp_mod

    if "voluptuous" not in sys.modules:
        vol_mod = types.ModuleType("voluptuous")

        class Schema:
            def __init__(self, schema):
                self.schema = schema

            def __call__(self, data):
                return data

        class _Marker:
            def __init__(self, key, default=None):
                self.schema = key
                self.default = default

            def __hash__(self):
                return hash((type(self).__name__, self.schema))

            def __eq__(self, other):
                return isinstance(other, _Marker) and self.schema == other.schema

        vol_mod.Schema = Schema
        vol_mod.Required = lambda k, default=None: _Marker(k, default)
        vol_mod.Optional = lambda k, default=None: _Marker(k, default)
        vol_mod.All = lambda *a: a[0] if a else None
        vol_mod.Coerce = lambda t: t
        vol_mod.Range = lambda **kw: kw
        sys.modules["voluptuous"] = vol_mod

    if "homeassistant" in sys.modules:
        return

    def mkmod(name: str) -> types.ModuleType:
        m = types.ModuleType(name)
        sys.modules[name] = m
        return m

    ha = mkmod("homeassistant")
    ha_const = mkmod("homeassistant.const")
    ha_const.ATTR_ENTITY_ID = "entity_id"

    class Platform:
        SENSOR = "sensor"
        BINARY_SENSOR = "binary_sensor"

    class UnitOfTime:
        MINUTES = "min"

    ha_const.Platform = Platform
    ha_const.UnitOfTime = UnitOfTime

    ha_core = mkmod("homeassistant.core")

    class HomeAssistant:
        def __init__(self, config_dir: str | None = None):
            self.data: dict[str, Any] = {}
            self.config = types.SimpleNamespace(
                language="fr",
                path=lambda *p: os.path.join(config_dir or tempfile.gettempdir(), *p),
            )
            self._bg_tasks: list[asyncio.Task] = []

        def async_create_background_task(self, coro, name=None):
            task = asyncio.create_task(coro, name=name)
            self._bg_tasks.append(task)
            return task

        async def async_add_executor_job(self, func, *args):
            return func(*args)

    ha_core.HomeAssistant = HomeAssistant
    ha_core.ServiceCall = types.SimpleNamespace
    ha_core.ServiceResponse = dict
    ha_core.SupportsResponse = types.SimpleNamespace(OPTIONAL="optional", ONLY="only")
    ha_core.callback = lambda fn: fn

    ha_exc = mkmod("homeassistant.exceptions")

    class ConfigEntryAuthFailed(Exception):
        pass

    ha_exc.ConfigEntryAuthFailed = ConfigEntryAuthFailed

    ha_util = mkmod("homeassistant.util")
    ha_dt = mkmod("homeassistant.util.dt")

    def now(tz=None):
        return datetime.now(tz or TZ_PARIS)

    def parse_datetime(value: str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None

    ha_dt.now = now
    ha_dt.parse_datetime = parse_datetime
    ha_util.dt = ha_dt

    ha_ce = mkmod("homeassistant.config_entries")

    @dataclass
    class ConfigEntry:
        entry_id: str = "entry_1"
        title: str = "TCL"
        data: dict[str, Any] = field(default_factory=dict)
        options: dict[str, Any] = field(default_factory=dict)
        unique_id: str | None = None
        runtime_data: Any = None

    class ConfigFlow:
        def __init_subclass__(cls, **kwargs):
            super().__init_subclass__()

    class OptionsFlow:
        config_entry: ConfigEntry

    ha_ce.ConfigEntry = ConfigEntry
    ha_ce.ConfigFlow = ConfigFlow
    ha_ce.ConfigFlowResult = dict
    ha_ce.OptionsFlow = OptionsFlow

    ha_helpers = mkmod("homeassistant.helpers")
    ha_uc = mkmod("homeassistant.helpers.update_coordinator")

    class UpdateFailed(Exception):
        pass

    class DataUpdateCoordinator:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, hass, logger, config_entry=None, name=None, update_interval=None):
            self.hass = hass
            self.logger = logger
            self.config_entry = config_entry
            self.name = name
            self.update_interval = update_interval
            self.data = None
            self.last_update_success = True

        async def async_request_refresh(self):
            self.data = await self._async_update_data()

        async def async_config_entry_first_refresh(self):
            self.data = await self._async_update_data()

    class CoordinatorEntity:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, coordinator):
            self.coordinator = coordinator

    ha_uc.DataUpdateCoordinator = DataUpdateCoordinator
    ha_uc.CoordinatorEntity = CoordinatorEntity
    ha_uc.UpdateFailed = UpdateFailed

    ha_dr = mkmod("homeassistant.helpers.device_registry")
    ha_dr.DeviceEntryType = types.SimpleNamespace(SERVICE="service")
    ha_dr.DeviceInfo = lambda **kw: dict(kw)

    ha_er = mkmod("homeassistant.helpers.entity_registry")
    ha_er.async_get = lambda hass: hass.data.get("_entity_registry")
    ha_er.async_entries_for_config_entry = lambda reg, eid: (
        [e for e in reg.entries if e.config_entry_id == eid] if reg else []
    )
    ha_helpers.entity_registry = ha_er

    ha_ep = mkmod("homeassistant.helpers.entity_platform")
    ha_ep.AddEntitiesCallback = Any

    ha_cv = mkmod("homeassistant.helpers.config_validation")
    ha_cv.config_entry_only_config_schema = lambda d: {}
    ha_cv.entity_ids = lambda v: v if isinstance(v, list) else [v]
    ha_cv.string = str
    ha_helpers.config_validation = ha_cv

    ha_aio = mkmod("homeassistant.helpers.aiohttp_client")
    ha_aio.async_get_clientsession = lambda hass: None

    ha_typing = mkmod("homeassistant.helpers.typing")
    ha_typing.ConfigType = dict

    ha_sel = mkmod("homeassistant.helpers.selector")
    for sym in (
        "BooleanSelector",
        "NumberSelector",
        "NumberSelectorConfig",
        "NumberSelectorMode",
        "SelectSelector",
        "SelectSelectorConfig",
        "SelectSelectorMode",
        "TextSelector",
        "TextSelectorConfig",
        "TextSelectorType",
    ):
        setattr(ha_sel, sym, type(sym, (), {"__init__": lambda self, *a, **kw: None, "BOX": "box", "LIST": "list", "DROPDOWN": "dropdown", "EMAIL": "email", "PASSWORD": "password"}))
    ha_sel.SelectOptionDict = dict

    ha_loader = mkmod("homeassistant.loader")
    ha_loader.async_get_integration = None

    ha_comp = mkmod("homeassistant.components")
    ha_http = mkmod("homeassistant.components.http")
    ha_http.StaticPathConfig = lambda *a, **kw: (a, kw)

    ha_sensor = mkmod("homeassistant.components.sensor")
    ha_sensor.SensorDeviceClass = types.SimpleNamespace(TIMESTAMP="timestamp")
    ha_sensor.SensorEntity = type("SensorEntity", (), {})

    ha_bs = mkmod("homeassistant.components.binary_sensor")
    ha_bs.BinarySensorDeviceClass = types.SimpleNamespace(PROBLEM="problem")
    ha_bs.BinarySensorEntity = type("BinarySensorEntity", (), {})

    ha_diag = mkmod("homeassistant.components.diagnostics")

    def async_redact_data(data, to_redact):
        return {k: ("**REDACTED**" if k in to_redact else v) for k, v in data.items()}

    ha_diag.async_redact_data = async_redact_data
    _ = (ha, ha_comp)


_install_stubs()

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed

from custom_components.tcl import (
    api,
    binary_sensor,
    config_flow,
    const,
    coordinator,
    diagnostics,
    gtfs,
    router,
    sensor,
    siri,
)


# ---------------------------------------------------------------------------
# Fake aiohttp response / session
# ---------------------------------------------------------------------------
class FakeResponse:
    def __init__(self, status: int = 200, payload: Any = None, raw: bytes = b""):
        self.status = status
        self._payload = payload
        self._raw = raw
        self.content = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self, content_type=None):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload

    async def text(self):
        return self._raw.decode("utf-8", errors="ignore")

    async def iter_chunked(self, size: int):
        for i in range(0, len(self._raw), size):
            yield self._raw[i : i + size]


class FakeSession:
    def __init__(self, handler):
        self._handler = handler
        self.calls: list[tuple[str, dict | None]] = []

    def get(self, url, params=None, **kwargs):
        self.calls.append((url, params))
        return self._handler(url, params)


# ---------------------------------------------------------------------------
# 1. Tests SIRI
# ---------------------------------------------------------------------------
class TestSiri(unittest.TestCase):
    def test_parse_ref_and_time(self):
        self.assertEqual(siri.line_ref(" t2 "), "ActIV:Line::T2:SYTRAL")
        self.assertEqual(siri.parse_ref("ActIV:StopArea:SP:32166:SYTRAL"), "32166")
        self.assertEqual(siri.parse_ref("ActIV:Line::B:SYTRAL"), "B")
        self.assertIsNone(siri.parse_time("0001-01-01T00:00:00Z"))
        dt = siri.parse_time("2026-12-11T14:10:00.123456789Z")
        self.assertIsNotNone(dt)
        self.assertEqual(dt.tzinfo, timezone.utc)
        # Format enveloppé {"value": "..."}
        dt2 = siri.parse_time({"value": "2026-12-11T14:15:00Z"})
        self.assertIsNotNone(dt2)
        self.assertEqual(dt2.minute, 15)

    def test_parse_estimated_calls_and_cancellations(self):
        payload = {
            "Siri": {
                "ServiceDelivery": {
                    "EstimatedTimetableDelivery": [
                        {
                            "EstimatedJourneyVersionFrame": [
                                {
                                    "EstimatedVehicleJourney": [
                                        {
                                            "LineRef": {"value": "ActIV:Line::T1:SYTRAL"},
                                            "DestinationName": [{"value": "Debourg"}],
                                            "FramedVehicleJourneyRef": {
                                                "DatedVehicleJourneyRef": "ActIV:VJ:101:SYTRAL"
                                            },
                                            "EstimatedCalls": {
                                                "EstimatedCall": [
                                                    {
                                                        "StopPointRef": {
                                                            "value": "ActIV:StopArea:SP:32166:SYTRAL"
                                                        },
                                                        "AimedDepartureTime": "2026-12-11T14:10:00Z",
                                                        "ExpectedDepartureTime": "2026-12-11T14:13:00Z",
                                                    },
                                                    {
                                                        "StopPointRef": {
                                                            "value": "ActIV:StopArea:SP:99999:SYTRAL"
                                                        },
                                                        "AimedDepartureTime": "2026-12-11T14:20:00Z",
                                                    },
                                                ]
                                            },
                                        },
                                        {
                                            "LineRef": {"value": "ActIV:Line::T1:SYTRAL"},
                                            "DestinationName": [{"value": "Debourg"}],
                                            "EstimatedCalls": {
                                                "EstimatedCall": [
                                                    {
                                                        "StopPointRef": {
                                                            "value": "ActIV:StopArea:SP:32166:SYTRAL"
                                                        },
                                                        "AimedDepartureTime": "2026-12-11T14:05:00Z",
                                                        "DepartureStatus": "notStopping",
                                                    }
                                                ]
                                            },
                                        },
                                    ]
                                }
                            ]
                        }
                    ]
                }
            }
        }
        calls = siri.parse_estimated_calls(payload, ["32166"], "T1")
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0]["annule"])
        self.assertFalse(calls[1]["annule"])
        self.assertEqual(calls[1]["course"], "101")


# ---------------------------------------------------------------------------
# 2. Tests API (parsing, tri, alertes, singleflight, backoff)
# ---------------------------------------------------------------------------
class TestApiHelpers(unittest.TestCase):
    def test_parse_delay_minutes_variants(self):
        self.assertEqual(api.parse_delay_minutes("Proche", None), 0)
        self.assertEqual(api.parse_delay_minutes("À quai", None), 0)
        self.assertEqual(api.parse_delay_minutes("< 1 min", None), 0)
        self.assertEqual(api.parse_delay_minutes("5 min", None), 5)
        self.assertEqual(api.parse_delay_minutes("1 h 05", None), 65)
        self.assertEqual(api.parse_delay_minutes("1h12", None), 72)
        self.assertEqual(api.parse_delay_minutes("2h", None), 120)

    def test_line_sort_key_natural_order(self):
        codes = ["100", "2", "C10", "C2", "C3", "37", "S1", "B", "A", "T10", "T2", "T1"]
        ordered = sorted(codes, key=api.line_sort_key)
        self.assertLess(ordered.index("A"), ordered.index("B"))
        self.assertLess(ordered.index("T1"), ordered.index("T2"))
        self.assertLess(ordered.index("T2"), ordered.index("T10"))
        self.assertLess(ordered.index("C2"), ordered.index("C10"))
        self.assertLess(ordered.index("C10"), ordered.index("2"))
        self.assertLess(ordered.index("2"), ordered.index("37"))
        self.assertLess(ordered.index("37"), ordered.index("100"))
        self.assertLess(ordered.index("100"), ordered.index("S1"))

    def test_alert_level(self):
        self.assertEqual(api.alert_level({"type": "Perturbation majeure"}), 3)
        self.assertEqual(api.alert_level({"type": "Perturbation ligne"}), 2)
        self.assertEqual(api.alert_level({"type": "Travaux"}), 1)
        self.assertEqual(api.alert_level({"type": "Information ligne"}), 0)
        self.assertEqual(api.alert_level({"type": "Autre"}), 1)

    def test_fuzzy_match_abbreviations(self):
        self.assertTrue(
            gtfs.fuzzy_match(
                "St-Genis-Laval Hôp. Sud", "Saint-Genis-Laval Hôpital Lyon Sud"
            )
        )
        self.assertTrue(gtfs.fuzzy_match("Av. Foch", "Avenue Foch"))
        self.assertFalse(gtfs.fuzzy_match("Charpennes", "Debourg"))


class TestApiConcurrencyAndBackoff(unittest.IsolatedAsyncioTestCase):
    async def test_singleflight_table_discovery_and_alerts(self):
        call_counts = {"catalog": 0, "alerts": 0}

        def handler(url, params):
            if url.endswith("/rdata/all.json"):
                call_counts["catalog"] += 1
                return FakeResponse(
                    200,
                    {
                        "results": [
                            {"table_schema": "tcl_sytral", "table_name": "tclpassagearret"},
                            {"table_schema": "tcl_sytral", "table_name": "tclalertetrafic_2"},
                            {"table_schema": "tcl_sytral", "table_name": "tclarret"},
                        ]
                    },
                )
            if "tclalertetrafic_2" in url:
                call_counts["alerts"] += 1
                return FakeResponse(
                    200,
                    {
                        "values": [
                            {
                                "ligne_cli": "B",
                                "type": "Perturbation",
                                "titre": "Incident technique",
                                "message": "Trafic ralenti",
                            }
                        ]
                    },
                )
            return FakeResponse(200, {"values": []})

        client = api.TCLApiClient(FakeSession(handler), "u", "p")
        # 5 appels concurrents ne doivent déclencher qu'UNE découverte et UN fetch alertes
        results = await asyncio.gather(*(client.async_get_alerts("B") for _ in range(5)))
        self.assertEqual(call_counts["catalog"], 1)
        self.assertEqual(call_counts["alerts"], 1)
        self.assertEqual(len(results[0]), 1)

    async def test_siri_backoff_avoids_repeated_failures(self):
        siri_hits = 0

        def handler(url, params):
            nonlocal siri_hits
            if "estimated-timetables" in url:
                siri_hits += 1
                return FakeResponse(503, raw=b"Service Unavailable")
            return FakeResponse(200, {"values": []})

        client = api.TCLApiClient(FakeSession(handler), "u", "p")
        with self.assertRaises(api.TCLApiError):
            await client.async_get_siri_departures(["123"], "B")
        self.assertEqual(siri_hits, 1)
        self.assertEqual(client.siri_status["B"]["etat"], "erreur")

        # Deuxième appel dans la fenêtre de backoff -> aucun appel réseau
        res = await client.async_get_siri_departures(["123"], "B")
        self.assertEqual(res, [])
        self.assertEqual(siri_hits, 1)

        # Invalidation explicite des caches -> autorise un nouvel essai
        client.invalidate_caches()
        with self.assertRaises(api.TCLApiError):
            await client.async_get_siri_departures(["123"], "B")
        self.assertEqual(siri_hits, 2)

    async def test_station_sort_ignores_accents(self):
        def handler(url, params):
            if url.endswith("/rdata/all.json"):
                return FakeResponse(
                    200,
                    {
                        "results": [
                            {"table_schema": "tcl_sytral", "table_name": "tclarret"},
                        ]
                    },
                )
            return FakeResponse(
                200,
                {
                    "values": [
                        {"id": "1", "nom": "Zola", "desserte": "C3:A"},
                        {"id": "2", "nom": "Écully Centre", "desserte": "C3:A"},
                        {"id": "3", "nom": "Bellecour", "desserte": "C3:A"},
                    ]
                },
            )

        client = api.TCLApiClient(FakeSession(handler), "u", "p")
        stations = await client.async_get_stations_for_line("C3")
        self.assertEqual(list(stations.keys()), ["Bellecour", "Écully Centre", "Zola"])


# ---------------------------------------------------------------------------
# 3. Tests GTFS (indexation rapide & téléchargement atomique)
# ---------------------------------------------------------------------------
class TestGtfs(unittest.IsolatedAsyncioTestCase):
    async def test_streaming_download_and_indexed_build(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            # Fabrique un petit GTFS ZIP valide en mémoire
            buf = io.BytesIO()
            today = datetime.now(TZ_PARIS).date()
            start = (today - timedelta(days=1)).strftime("%Y%m%d")
            end = (today + timedelta(days=7)).strftime("%Y%m%d")
            future_dt = datetime.now(TZ_PARIS) + timedelta(minutes=25)
            dep_str = future_dt.strftime("%H:%M:00")

            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("routes.txt", "route_id,route_short_name\nR_B,B\n")
                zf.writestr(
                    "trips.txt",
                    "route_id,service_id,trip_id,trip_headsign\n"
                    "R_B,SVC1,T1,Charpennes Charles Hernu\n",
                )
                zf.writestr(
                    "stops.txt",
                    "stop_id,stop_name\nS100,Debourg\nS200,Debourg Nord\n",
                )
                zf.writestr(
                    "stop_times.txt",
                    f"trip_id,arrival_time,departure_time,stop_id\n"
                    f"T1,{dep_str},{dep_str},S100\n",
                )
                zf.writestr(
                    "calendar.txt",
                    "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                    f"SVC1,1,1,1,1,1,1,1,{start},{end}\n",
                )
            zip_bytes = buf.getvalue()

            hass = HomeAssistant(tmpdir)
            session = FakeSession(lambda url, params: FakeResponse(200, raw=zip_bytes))
            sched = gtfs.TCLGtfsSchedule(hass, session, auth=None)
            sched.register("Debourg", "B")
            await sched._async_load(debounce=0)

            self.assertTrue(sched.ready)
            self.assertTrue(os.path.exists(os.path.join(tmpdir, "tcl_gtfs.zip")))
            self.assertFalse(os.path.exists(os.path.join(tmpdir, "tcl_gtfs.zip.tmp")))
            deps = await sched.async_get_departures("Debourg", "B", "Charpennes")
            self.assertGreaterEqual(len(deps), 1)
            self.assertEqual(deps[0]["source"], "gtfs")
            self.assertEqual(sched.directions_for("Debourg", "B"), ["Charpennes Charles Hernu"])


# ---------------------------------------------------------------------------
# 4. Tests Coordinator, Sensors, BinarySensor, Diagnostics
# ---------------------------------------------------------------------------
class TestCoordinatorAndEntities(unittest.IsolatedAsyncioTestCase):
    async def test_coordinator_registers_gtfs_and_merges_parallel(self):
        hass = HomeAssistant()
        future_iso = (datetime.now(TZ_PARIS) + timedelta(minutes=8)).isoformat()
        soon_iso = (datetime.now(TZ_PARIS) + timedelta(minutes=3)).isoformat()

        class DummyClient:
            siri_status = {"B": {"etat": "ok"}}

            async def async_get_departures(self, stop_ids, line, direction):
                return [
                    {
                        "ligne": "B",
                        "destination": "Charpennes",
                        "delai": 3,
                        "delai_texte": "3 min",
                        "heure": soon_iso,
                        "heure_theorique": None,
                        "retard": None,
                        "annule": False,
                        "temps_reel": True,
                        "source": "tcl",
                        "course": "C1",
                    }
                ]

            async def async_get_siri_departures(self, stop_ids, line, direction):
                return [
                    {
                        "ligne": "B",
                        "destination": "Charpennes",
                        "delai": 8,
                        "delai_texte": "8 min",
                        "heure": future_iso,
                        "heure_theorique": future_iso,
                        "retard": 2,
                        "annule": False,
                        "temps_reel": True,
                        "source": "siri",
                        "course": "C2",
                    }
                ]

            async def async_get_alerts(self, line):
                return [
                    {"type": "Information ligne", "titre": "Ascenseur HS", "message": "Info"},
                    {"type": "Perturbation", "titre": "Ralentissement", "message": "Incident"},
                ]

            def diagnostic_summary(self):
                return {"tables": {"passages": "tcl_sytral.tclpassagearret"}}

        class DummyGtfs:
            def __init__(self):
                self.registered = []
                self.status = {"ready": True}

            def register(self, station, line, prewarm=False):
                self.registered.append((station, line, prewarm))

            async def async_get_departures(self, station, line, direction, count=6):
                return []

        entry = ConfigEntry(
            entry_id="e1",
            title="B Debourg → Charpennes",
            data={
                const.CONF_USERNAME: "user@example.com",
                const.CONF_PASSWORD: "secret",
                const.CONF_MODE: "metro",
                const.CONF_LINE: "B",
                const.CONF_LINE_NAME: "Métro B",
                const.CONF_LINE_COLOR: "#0075BC",
                const.CONF_STATION: "Debourg",
                const.CONF_STOP_IDS: ["1234"],
                const.CONF_DIRECTION: "Charpennes",
                const.CONF_DEPARTURE_COUNT: 2,
            },
            options={const.CONF_WALK_TIME: 5},
        )

        dummy_gtfs = DummyGtfs()
        coord = coordinator.TCLCoordinator(hass, entry, DummyClient(), dummy_gtfs)
        # Bug critique v3 corrigé : register() bien appelé dans __init__ !
        self.assertEqual(dummy_gtfs.registered, [("Debourg", "B", True)])

        await coord.async_config_entry_first_refresh()
        entry.runtime_data = coord
        self.assertEqual(len(coord.data), 2)

        # Sensors (#0, #1, next_departure, leave_time)
        s0 = sensor.TCLDepartureSensor(coord, entry, 1)
        self.assertEqual(s0.native_value, 3)
        attrs0 = s0.extra_state_attributes
        self.assertFalse(attrs0["accessible"])  # 3 < 5 min walk_time
        self.assertEqual(attrs0[const.ATTR_WALK_TIME], 5)
        self.assertEqual(attrs0[const.ATTR_LEAVE_IN], 3)  # 8 - 5 = 3 min

        leave_sensor = sensor.TCLLeaveTimeSensor(coord, entry)
        expected_leave = datetime.fromisoformat(future_iso) - timedelta(minutes=5)
        self.assertEqual(leave_sensor.native_value, expected_leave)
        self.assertEqual(leave_sensor.extra_state_attributes[const.ATTR_LEAVE_IN], 3)

        # Binary sensor perturbation
        disr = binary_sensor.TCLDisruptionBinarySensor(coord, entry)
        self.assertTrue(disr.is_on)
        self.assertEqual(disr.extra_state_attributes["gravite"], 2)

        # Diagnostics (secrets masqués)
        diag = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        self.assertEqual(diag["entry"]["data"][const.CONF_PASSWORD], "**REDACTED**")
        self.assertEqual(diag["entry"]["data"][const.CONF_USERNAME], "**REDACTED**")
        self.assertEqual(diag["coordinator"]["walk_time"], 5)

    async def test_auth_error_triggers_reauth(self):
        hass = HomeAssistant()

        class FailingClient:
            siri_status = {}

            async def async_get_departures(self, *a):
                raise api.TCLAuthError("401")

        entry = ConfigEntry(
            data={
                const.CONF_LINE: "B",
                const.CONF_STATION: "Debourg",
                const.CONF_STOP_IDS: ["1234"],
            },
            options={const.CONF_SIRI: False, const.CONF_ALERTS: False},
        )
        coord = coordinator.TCLCoordinator(hass, entry, FailingClient(), None)
        with self.assertRaises(ConfigEntryAuthFailed):
            await coord._async_update_data()


# ---------------------------------------------------------------------------
# 5. Validation JSON / Traductions / Manifest (règles hassfest)
# ---------------------------------------------------------------------------
class TestManifestAndTranslations(unittest.TestCase):
    def test_json_files_valid_and_keys_aligned(self):
        base = ROOT / "custom_components" / "tcl"
        manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["domain"], "tcl")
        self.assertEqual(manifest["version"], "4.0.3")
        # hassfest exige : domain, name, puis ordre alphabétique
        keys = list(manifest.keys())
        self.assertEqual(keys[:2], ["domain", "name"])
        self.assertEqual(keys[2:], sorted(keys[2:]))

        strings = json.loads((base / "strings.json").read_text(encoding="utf-8"))
        fr = json.loads((base / "translations" / "fr.json").read_text(encoding="utf-8"))
        en = json.loads((base / "translations" / "en.json").read_text(encoding="utf-8"))

        def key_paths(obj, prefix=""):
            out = set()
            for k, v in obj.items():
                path = f"{prefix}.{k}" if prefix else k
                if isinstance(v, dict):
                    out |= key_paths(v, path)
                else:
                    out.add(path)
            return out

        self.assertEqual(key_paths(strings), key_paths(fr))
        self.assertEqual(key_paths(strings), key_paths(en))

        # Vérifie services.yaml (avec PyYAML si présent, sinon vérification structurelle)
        services_text = (base / "services.yaml").read_text(encoding="utf-8")
        try:
            import yaml

            services_yaml = yaml.safe_load(services_text)
            self.assertIn("refresh", services_yaml)
            self.assertEqual(set(services_yaml.keys()), set(strings["services"].keys()))
        except ImportError:
            self.assertIn("refresh:", services_text)


class TestEntityPurgeAndConfigFlow(unittest.IsolatedAsyncioTestCase):
    async def test_sensor_and_binary_sensor_purge_orphans(self):
        class FakeRegistry:
            def __init__(self, entries):
                self.entries = list(entries)
                self.removed = []

            def async_remove(self, entity_id):
                self.removed.append(entity_id)

        reg_entries = [
            types.SimpleNamespace(
                config_entry_id="e1", unique_id="e1_departure_1", entity_id="sensor.d0"
            ),
            types.SimpleNamespace(
                config_entry_id="e1", unique_id="e1_departure_4", entity_id="sensor.d3"
            ),
            types.SimpleNamespace(
                config_entry_id="e1", unique_id="e1_leave_time", entity_id="sensor.leave"
            ),
            types.SimpleNamespace(
                config_entry_id="e1", unique_id="e1_disruption", entity_id="binary_sensor.disr"
            ),
        ]
        reg = FakeRegistry(reg_entries)
        hass = HomeAssistant()
        hass.data["_entity_registry"] = reg

        entry = ConfigEntry(
            entry_id="e1",
            data={
                const.CONF_LINE: "B",
                const.CONF_STATION: "Debourg",
                const.CONF_STOP_IDS: ["1"],
                const.CONF_DEPARTURE_COUNT: 2,
            },
            options={const.CONF_WALK_TIME: 0, const.CONF_ALERTS: False},
        )
        coord = types.SimpleNamespace(walk_time=0, use_alerts=False, data=[], alerts=[])
        entry.runtime_data = coord

        added_sensors = []
        await sensor.async_setup_entry(hass, entry, added_sensors.extend)
        self.assertEqual(len(added_sensors), 3)  # #0, #1, next_departure
        self.assertIn("sensor.d3", reg.removed)
        self.assertIn("sensor.leave", reg.removed)
        self.assertNotIn("sensor.d0", reg.removed)

        added_binary = []
        await binary_sensor.async_setup_entry(hass, entry, added_binary.extend)
        self.assertEqual(len(added_binary), 0)
        self.assertIn("binary_sensor.disr", reg.removed)

    def test_options_direction_collision_guard(self):
        hass = HomeAssistant()
        e1 = ConfigEntry(
            entry_id="e1",
            unique_id="b_debourg_charpennes",
            data={
                const.CONF_LINE: "B",
                const.CONF_STATION: "Debourg",
                const.CONF_DIRECTION: "Charpennes",
            },
        )
        e2 = ConfigEntry(
            entry_id="e2",
            unique_id="b_debourg_all",
            data={
                const.CONF_LINE: "B",
                const.CONF_STATION: "Debourg",
                const.CONF_DIRECTION: None,
            },
        )
        updated = []
        hass.config_entries = types.SimpleNamespace(
            async_entries=lambda domain: [e1, e2],
            async_update_entry=lambda entry, **kw: updated.append((entry.entry_id, kw)),
        )

        flow = config_flow.TCLOptionsFlow()
        flow.hass = hass
        flow.config_entry = e2
        # Tenter de passer e2 sur Charpennes doit renvoyer already_configured
        self.assertEqual(flow._apply_direction("Charpennes"), "already_configured")
        self.assertEqual(updated, [])
        # Direction libre -> mise à jour OK
        self.assertIsNone(flow._apply_direction("St-Genis-Laval Hôp. Sud"))
        self.assertEqual(len(updated), 1)
        self.assertEqual(updated[0][0], "e2")


# ---------------------------------------------------------------------------
# 6. Tests Calculateur d'itinéraire RAPTOR + RouteCoordinator + Sensors
# ---------------------------------------------------------------------------
class TestTransitRouterAndRouteEntities(unittest.IsolatedAsyncioTestCase):
    def _build_sample_gtfs_zip(self, tmpdir: str, day: datetime) -> str:
        """Crée un mini réseau TCL : Métro B (Debourg -> Saxe-Gambetta -> Part-Dieu)
        et Métro D (Saxe-Gambetta -> Bellecour -> Gorge de Loup) + marche proche."""
        zip_path = os.path.join(tmpdir, "tcl_gtfs.zip")
        start = (day.date() - timedelta(days=2)).strftime("%Y%m%d")
        end = (day.date() + timedelta(days=7)).strftime("%Y%m%d")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr(
                "routes.txt",
                "route_id,route_short_name,route_long_name,route_type,route_color\n"
                "RB,B,Métro B,1,0075BC\n"
                "RD,D,Métro D,1,009E49\n",
            )
            zf.writestr(
                "stops.txt",
                "stop_id,stop_name,stop_lat,stop_lon,parent_station\n"
                "S_DEB,Debourg,45.7315,4.8340,\n"
                "S_SAX_B,Saxe-Gambetta,45.7536,4.8470,\n"
                "S_SAX_D,Saxe-Gambetta,45.7536,4.8470,\n"
                "S_PD,Gare Part-Dieu Vivier Merle,45.7606,4.8594,\n"
                "S_BEL,Bellecour,45.7578,4.8322,\n"
                "S_GDL,Gorge de Loup,45.7660,4.8050,\n",
            )
            zf.writestr(
                "calendar.txt",
                "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                f"ALL,1,1,1,1,1,1,1,{start},{end}\n"
                f"YEST_ONLY,1,1,1,1,1,1,1,{start},{(day.date() - timedelta(days=1)).strftime('%Y%m%d')}\n",
            )
            # Inclut une course YEST_ONLY diurne (<24h) -> crée un bucket vide dans pattern_map
            # (test de non-régression pour IndexError sur patterns[p_idx])
            zf.writestr(
                "trips.txt",
                "route_id,service_id,trip_id,trip_headsign\n"
                "RB,YEST_ONLY,OLD1,Charpennes\n"
                "RB,ALL,B1,Charpennes\n"
                "RB,ALL,B2,Charpennes\n"
                "RB,ALL,B3,Charpennes\n"
                "RD,ALL,D1,Gare de Vaise\n"
                "RD,ALL,D2,Gare de Vaise\n"
                "RD,ALL,D3,Gare de Vaise\n",
            )
            zf.writestr(
                "stop_times.txt",
                "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                "OLD1,10:00:00,10:00:00,S_DEB,1\n"
                "OLD1,10:05:00,10:05:00,S_BEL,2\n"
                "B1,14:20:00,14:20:00,S_DEB,1\n"
                "B1,14:27:00,14:27:00,S_SAX_B,2\n"
                "B1,14:33:00,14:33:00,S_PD,3\n"
                "B2,14:30:00,14:30:00,S_DEB,1\n"
                "B2,14:37:00,14:37:00,S_SAX_B,2\n"
                "B2,14:43:00,14:43:00,S_PD,3\n"
                "B3,14:40:00,14:40:00,S_DEB,1\n"
                "B3,14:47:00,14:47:00,S_SAX_B,2\n"
                "B3,14:53:00,14:53:00,S_PD,3\n"
                "D1,14:31:00,14:31:00,S_SAX_D,1\n"
                "D1,14:35:00,14:35:00,S_BEL,2\n"
                "D1,14:40:00,14:40:00,S_GDL,3\n"
                "D2,14:41:00,14:41:00,S_SAX_D,1\n"
                "D2,14:45:00,14:45:00,S_BEL,2\n"
                "D2,14:50:00,14:50:00,S_GDL,3\n"
                "D3,14:51:00,14:51:00,S_SAX_D,1\n"
                "D3,14:55:00,14:55:00,S_BEL,2\n"
                "D3,15:00:00,15:00:00,S_GDL,3\n",
            )
        return zip_path

    async def test_raptor_transfer_and_scenarios(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            query_dt = datetime(2026, 12, 11, 14, 15, 0, tzinfo=TZ_PARIS)
            zip_path = self._build_sample_gtfs_zip(tmpdir, query_dt)
            graph = router.build_daily_graph(zip_path, query_dt.date())

            # Trajet avec 1 correspondance (B puis D) + 3 min marche départ + 2 min marche arrivée
            journeys = graph.plan_journeys(
                "Debourg",
                "Bellecour",
                query_dt,
                walk_origin_min=3,
                walk_dest_min=2,
                max_transfers=3,
                count=3,
            )
            self.assertEqual(len(journeys), 3)
            j0 = journeys[0]
            # Départ B1 à 14:20 -> Saxe 14:27 (+3 min corresp = 14:30 <= 14:31 D1) -> Bellecour 14:35 + 2 min = 14:37
            self.assertEqual(j0["lignes"], ["B", "D"])
            self.assertEqual(j0["correspondances"], 1)
            self.assertEqual(datetime.fromisoformat(j0["arrivee"]).strftime("%H:%M"), "14:37")
            # Départ conseillé = 14:20 - 3 min - 30 s (marge montée) = 14:16:30
            self.assertEqual(
                datetime.fromisoformat(j0["depart_conseille"]).strftime("%H:%M:%S"),
                "14:16:30",
            )
            self.assertEqual(j0["attente_min"], 2)

            # Cas concret : 6 min de marche à 14:16 -> ne doit PAS prendre B1 (14:20, dans 4 min)
            # mais bien B2 (14:30, réaliste) !
            walk6 = graph.plan_journeys(
                "Debourg",
                "Bellecour",
                datetime(2026, 12, 11, 14, 16, 0, tzinfo=TZ_PARIS),
                walk_origin_min=6,
                walk_dest_min=2,
                count=2,
            )
            self.assertEqual(len(walk6), 2)
            leg0 = next(e for e in walk6[0]["etapes"] if e["type"] == "transit")
            self.assertEqual(
                datetime.fromisoformat(leg0["heure_depart"]).strftime("%H:%M"), "14:30"
            )
            self.assertEqual(
                datetime.fromisoformat(walk6[0]["arrivee"]).strftime("%H:%M"), "14:47"
            )

            # Scénarios : +0 min (attrape B1 -> 14:37) vs +5 min (14:20 > 14:16:30 -> attrape B2 -> 14:47)
            scenarios = graph.compute_scenarios(
                "Debourg",
                "Bellecour",
                query_dt,
                offsets=(0, 1, 5, 15),
                walk_origin_min=3,
                walk_dest_min=2,
            )
            by_off = {s["offset_min"]: s for s in scenarios}
            self.assertEqual(
                datetime.fromisoformat(by_off[0]["arrivee"]).strftime("%H:%M"), "14:37"
            )
            # +1 min (14:16 <= 14:16:30) attrape encore exactement B1 -> réutilisation sans recalcul
            self.assertEqual(
                datetime.fromisoformat(by_off[1]["arrivee"]).strftime("%H:%M"), "14:37"
            )
            # +5 min (14:20) rate B1 et prend B2 -> arrive 14:47
            self.assertEqual(
                datetime.fromisoformat(by_off[5]["arrivee"]).strftime("%H:%M"), "14:47"
            )

    async def test_route_coordinator_and_entities(self):
        hass = HomeAssistant()

        class FakeRouter:
            status = {"ready": True, "stations_count": 6, "patterns_count": 2}

            def async_schedule_warmup(self):
                pass

            async def async_compute_route_snapshot(self, origin, dest, **kw):
                return {
                    "ready": True,
                    "origine_resolue": origin,
                    "destination_resolue": dest,
                    "itineraires": [
                        {
                            "depart_demande": "2026-12-11T14:15:00+01:00",
                            "depart_conseille": "2026-12-11T14:17:00+01:00",
                            "arrivee": "2026-12-11T14:37:00+01:00",
                            "duree_min": 22,
                            "trajet_min": 20,
                            "attente_min": 2,
                            "correspondances": 1,
                            "lignes": ["B", "D"],
                            "temps_reel": False,
                            "retard": None,
                            "etapes": [],
                        }
                    ],
                    "scenarios": [{"offset_min": 0, "arrivee": "2026-12-11T14:37:00+01:00"}],
                }

        class FakeClient:
            async def async_get_alerts(self, line):
                if line == "D":
                    return [{"type": "Perturbation", "titre": "Ralentissement D", "message": "Incident"}]
                return []

            def diagnostic_summary(self):
                return {"tables": {}}

        entry = ConfigEntry(
            entry_id="route_1",
            title="Trajet Maison → Bellecour",
            data={
                const.CONF_ENTRY_TYPE: const.ENTRY_TYPE_ROUTE,
                const.CONF_USERNAME: "u@example.com",
                const.CONF_PASSWORD: "secret",
                const.CONF_ORIGIN: "Debourg",
                const.CONF_DESTINATION: "Bellecour",
                const.CONF_ROUTE_NAME: "Maison → Bellecour",
                const.CONF_WALK_ORIGIN: 3,
                const.CONF_WALK_DESTINATION: 2,
            },
        )
        coord = coordinator.TCLRouteCoordinator(hass, entry, FakeClient(), FakeRouter())
        await coord.async_config_entry_first_refresh()
        entry.runtime_data = coord

        arr_s = sensor.TCLRouteArrivalSensor(coord, entry)
        dur_s = sensor.TCLRouteDurationSensor(coord, entry)
        leave_s = sensor.TCLRouteLeaveSensor(coord, entry)
        disr_bs = binary_sensor.TCLRouteDisruptionBinarySensor(coord, entry)

        self.assertEqual(arr_s.native_value.strftime("%H:%M"), "14:37")
        self.assertTrue(arr_s.extra_state_attributes[const.ATTR_TCL_ROUTE])
        self.assertEqual(dur_s.native_value, 22)
        self.assertEqual(leave_s.native_value.strftime("%H:%M"), "14:17")
        self.assertTrue(disr_bs.is_on)
        self.assertEqual(disr_bs.extra_state_attributes["gravite"], 2)

        diag = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        self.assertEqual(diag["coordinator"]["type"], "route")
        self.assertEqual(diag["entry"]["data"][const.CONF_PASSWORD], "**REDACTED**")

    async def test_realtime_overlay_ignores_uncatchable_departure(self):
        """Ne jamais écraser un départ réaliste par un bus temps réel dans 4 min si 6 min de marche."""
        hass = HomeAssistant()
        now = datetime.now(TZ_PARIS)
        in_4_min = (now + timedelta(minutes=4)).isoformat()
        in_8_min = (now + timedelta(minutes=8)).isoformat()
        arr_20_min = (now + timedelta(minutes=20)).isoformat()

        class FakeRouter:
            status = {"ready": True}

            def async_schedule_warmup(self):
                pass

            async def async_compute_route_snapshot(self, origin, dest, **kw):
                return {
                    "ready": True,
                    "origine_resolue": origin,
                    "destination_resolue": dest,
                    "itineraires": [
                        {
                            "depart_demande": now.isoformat(),
                            "depart_conseille": (now + timedelta(minutes=2)).isoformat(),
                            "arrivee": arr_20_min,
                            "duree_min": 20,
                            "trajet_min": 18,
                            "attente_min": 2,
                            "correspondances": 0,
                            "lignes": ["B"],
                            "temps_reel": False,
                            "retard": None,
                            "etapes": [
                                {"type": "walk", "depart": "Départ", "arrivee": "Debourg", "duree_min": 6},
                                {
                                    "type": "transit",
                                    "ligne": "B",
                                    "direction": "Charpennes",
                                    "depart": "Debourg",
                                    "arrivee": "Bellecour",
                                    "heure_depart": in_8_min,
                                    "heure_arrivee": arr_20_min,
                                    "duree_min": 12,
                                    "arrets": 4,
                                    "temps_reel": False,
                                    "retard": None,
                                },
                            ],
                        }
                    ],
                    "prochain_direct": None,
                    "scenarios": [],
                }

        class FakeClient:
            async def async_get_stop_ids_for_station(self, stop_name, line):
                return ["1234"]

            async def async_get_departures(self, stop_ids, line, direction):
                # Renvoie un bus dans 4 min (inatteignable avec 6 min de marche !)
                return [
                    {
                        "ligne": "B",
                        "destination": "Charpennes",
                        "delai": 4,
                        "heure": in_4_min,
                        "temps_reel": True,
                    }
                ]

            async def async_get_alerts(self, line):
                return []

        entry = ConfigEntry(
            entry_id="route_rt",
            data={
                const.CONF_ENTRY_TYPE: const.ENTRY_TYPE_ROUTE,
                const.CONF_ORIGIN: "Debourg",
                const.CONF_DESTINATION: "Bellecour",
                const.CONF_WALK_ORIGIN: 6,
            },
            options={const.CONF_ALERTS: False},
        )
        coord = coordinator.TCLRouteCoordinator(hass, entry, FakeClient(), FakeRouter())
        await coord.async_config_entry_first_refresh()
        leg = coord.data["itineraires"][0]["etapes"][1]
        # L'horaire réaliste (in_8_min) ne doit PAS avoir été remplacé par in_4_min !
        self.assertEqual(leg["heure_depart"], in_8_min)


if __name__ == "__main__":
    unittest.main()
