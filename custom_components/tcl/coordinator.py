"""Coordinateur de mise à jour des passages TCL.

Trois sources, de la plus précise à la plus générale :
  1. SIRI Lite estimated-timetables (tous les passages suivis, retards,
     suppressions) — facultatif, avec backoff automatique en cas d'erreur ;
  2. tclpassagearret (2 prochains passages par ligne, estimés ou théoriques) ;
  3. GTFS théorique, pour compléter (la nuit, service terminé…).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import TCLApiClient, TCLApiError, TCLAuthError, alert_level
from .const import (
    CONF_ALERTS,
    CONF_DESTINATION,
    CONF_DIRECTION,
    CONF_LINE,
    CONF_ORIGIN,
    CONF_SCAN_INTERVAL,
    CONF_SIRI,
    CONF_STATION,
    CONF_STOP_IDS,
    DEFAULT_ROUTE_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_DEPARTURES_ATTR,
    get_departure_count,
    get_max_transfers,
    get_walk_destination,
    get_walk_origin,
    get_walk_time,
)
from .gtfs import TCLGtfsSchedule, fuzzy_match
from .router import TCLTransitRouter

_LOGGER = logging.getLogger(__name__)

# Deux passages de sources différentes à moins de 90 s, même destination,
# sont considérés comme le même véhicule (à défaut d'identifiant de course).
SAME_VEHICLE_SECONDS = 90


class TCLCoordinator(DataUpdateCoordinator[list[dict]]):
    """Récupère les prochains départs en parallèle, complétés par le GTFS."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: TCLApiClient,
        gtfs: TCLGtfsSchedule | None = None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.client = client
        self.gtfs = gtfs
        self.departure_count = get_departure_count(entry)
        self.walk_time = get_walk_time(entry)
        self.use_siri = entry.options.get(CONF_SIRI, True)
        self.use_alerts = entry.options.get(CONF_ALERTS, True)
        self.alerts: list[dict] = []

        # Pré-enregistrement GTFS (téléchargement/indexation mutualisés en fond)
        if gtfs is not None and entry.data.get(CONF_STATION) and entry.data.get(CONF_LINE):
            gtfs.register(
                entry.data[CONF_STATION],
                entry.data[CONF_LINE],
                prewarm=True,
            )

    @property
    def siri_status(self) -> dict:
        """État du flux SIRI pour la ligne de cette entrée."""
        if not self.use_siri:
            return {"etat": "désactivé dans les options"}
        line = str(self.config_entry.data.get(CONF_LINE, "")).strip().upper()
        return self.client.siri_status.get(line, {"etat": "pas encore interrogé"})

    async def async_force_refresh(self) -> None:
        """Force une mise à jour immédiate en ignorant les caches courts."""
        self.client.invalidate_caches()
        await self.async_request_refresh()

    async def _async_update_data(self) -> list[dict]:
        entry = self.config_entry
        stop_ids = [str(s) for s in entry.data[CONF_STOP_IDS]]
        line = entry.data.get(CONF_LINE)
        direction = entry.data.get(CONF_DIRECTION)

        # Lancer les appels réseau indépendants en parallèle pour réduire la latence
        tasks: dict[str, asyncio.Task | object] = {
            "passages": self.client.async_get_departures(stop_ids, line, direction),
        }
        if self.use_siri and line:
            tasks["siri"] = self.client.async_get_siri_departures(
                stop_ids, line, direction
            )
        if self.use_alerts and line:
            tasks["alerts"] = self.client.async_get_alerts(line)

        keys = list(tasks.keys())
        raw_results = await asyncio.gather(
            *(tasks[k] for k in keys), return_exceptions=True
        )
        results = dict(zip(keys, raw_results))

        # 1. Temps réel de base (tclpassagearret)
        realtime_error: TCLApiError | None = None
        passages_res = results["passages"]
        if isinstance(passages_res, TCLAuthError):
            raise ConfigEntryAuthFailed(str(passages_res)) from passages_res
        if isinstance(passages_res, TCLApiError):
            _LOGGER.warning("Temps réel TCL indisponible : %s", passages_res)
            realtime_error = passages_res
            departures: list[dict] = []
        elif isinstance(passages_res, BaseException):
            raise UpdateFailed(str(passages_res)) from passages_res
        else:
            departures = passages_res

        # 2. Temps réel étendu (SIRI)
        if "siri" in results:
            siri_res = results["siri"]
            if isinstance(siri_res, TCLAuthError):
                # SIRI peut avoir une politique d'accès distincte : ne pas
                # déclencher de reauth si tclpassagearret fonctionne.
                _LOGGER.debug("SIRI refusé : %s", siri_res)
            elif isinstance(siri_res, TCLApiError):
                _LOGGER.debug("SIRI indisponible : %s", siri_res)
            elif isinstance(siri_res, BaseException):
                _LOGGER.warning("Erreur inattendue en lisant le flux SIRI : %s", siri_res)
            else:
                departures = merge_realtime(siri_res, departures)

        # 3. Alertes trafic
        if "alerts" in results:
            alerts_res = results["alerts"]
            if isinstance(alerts_res, TCLApiError):
                _LOGGER.debug("Alertes trafic indisponibles : %s", alerts_res)
            elif isinstance(alerts_res, BaseException):
                _LOGGER.warning(
                    "Erreur inattendue en lisant les alertes trafic : %s", alerts_res
                )
            else:
                self.alerts = alerts_res
        else:
            self.alerts = []

        # 4. Complément théorique GTFS (nuit, fin de service, manque de passages)
        active = [d for d in departures if not d.get("annule")]
        if self.gtfs is not None and len(active) < self.departure_count:
            try:
                theoretical = await self.gtfs.async_get_departures(
                    entry.data[CONF_STATION],
                    line,
                    direction,
                    count=MAX_DEPARTURES_ATTR,
                )
            except Exception as err:  # noqa: BLE001 - jamais bloquant
                _LOGGER.debug("GTFS indisponible : %s", err)
                theoretical = []
            departures = _merge(departures, theoretical)

        if realtime_error is not None and not departures:
            raise UpdateFailed(str(realtime_error)) from realtime_error
        return departures[:MAX_DEPARTURES_ATTR]


def _when(dep: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(dep["heure"]) if dep.get("heure") else None
    except ValueError:
        return None


def _same_vehicle(a: dict, b: dict) -> bool:
    # Les identifiants de course des deux flux n'ont pas forcément le même
    # format : une égalité est concluante, une différence ne l'est pas.
    if a.get("course") and a.get("course") == b.get("course"):
        return True
    known = bool(a.get("destination") and b.get("destination"))
    if known and not fuzzy_match(a["destination"], b["destination"]):
        return False
    # Destination inconnue d'un côté : n'accepter qu'une heure quasi identique
    window = SAME_VEHICLE_SECONDS if known else 30
    ta, tb = _when(a), _when(b)
    if ta is None or tb is None:
        return known and abs(a["delai"] - b["delai"]) <= 1
    return abs((ta - tb).total_seconds()) <= window


def merge_realtime(siri: list[dict], passages: list[dict]) -> list[dict]:
    """Fusionne SIRI (prioritaire, plus riche) et tclpassagearret.

    Un passage tclpassagearret déjà couvert par SIRI est écarté ; sinon il
    est conservé (SIRI ne suit pas toutes les courses). Si SIRI n'a pas
    d'estimation mais que tclpassagearret en a une, celle-ci l'emporte.
    """
    merged = [dict(d) for d in siri]
    for passage in passages:
        twin = next((m for m in merged if _same_vehicle(m, passage)), None)
        if twin is None:
            merged.append(passage)
        else:
            if not twin.get("destination") and passage.get("destination"):
                twin["destination"] = passage["destination"]
            if passage.get("temps_reel") and not twin.get("temps_reel"):
                twin.update(
                    {
                        "delai": passage["delai"],
                        "heure": passage["heure"] or twin["heure"],
                        "temps_reel": True,
                    }
                )
    merged.sort(key=lambda d: (d["delai"], d.get("heure") or ""))
    return merged


def _merge(realtime: list[dict], theoretical: list[dict]) -> list[dict]:
    """Ajoute le théorique en évitant les doublons (même destination à ±3 min)."""
    merged = list(realtime)
    for theo in theoretical:
        theo_time = _when(theo)
        duplicate = False
        for rt in realtime:
            if not fuzzy_match(theo["destination"], rt["destination"]):
                continue
            # Un passage en retard se compare à son horaire théorique
            aimed = rt.get("heure_theorique")
            if aimed and theo_time is not None:
                try:
                    gap = abs(
                        (datetime.fromisoformat(aimed) - theo_time).total_seconds()
                    )
                except ValueError:
                    gap = None
                if gap is not None and gap <= 60:
                    duplicate = True
                    break
            if abs(theo["delai"] - rt["delai"]) <= 3:
                duplicate = True
                break
        if not duplicate:
            merged.append(theo)
    merged.sort(key=lambda d: (d["delai"], d.get("heure") or ""))
    return merged


class TCLRouteCoordinator(DataUpdateCoordinator[dict]):
    """Calcule périodiquement les itinéraires A → B + scénarios + temps réel."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: TCLApiClient,
        router: TCLTransitRouter,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_route_{entry.entry_id}",
            update_interval=timedelta(
                seconds=entry.options.get(
                    CONF_SCAN_INTERVAL, DEFAULT_ROUTE_SCAN_INTERVAL
                )
            ),
        )
        self.client = client
        self.router = router
        self.origin = entry.data[CONF_ORIGIN]
        self.destination = entry.data[CONF_DESTINATION]
        self.walk_origin = get_walk_origin(entry)
        self.walk_destination = get_walk_destination(entry)
        self.max_transfers = get_max_transfers(entry)
        self.use_alerts = entry.options.get(CONF_ALERTS, True)
        self.alerts: list[dict] = []
        # Lance la compilation du graphe en fond si ce n'est pas déjà fait
        router.async_schedule_warmup()

    async def async_force_refresh(self) -> None:
        """Force un recalcul immédiat (caches temps réel vidés)."""
        self.client.invalidate_caches()
        await self.async_request_refresh()

    async def _async_enrich_first_leg_realtime(
        self, snapshot: dict
    ) -> None:
        """Enrichit la 1re étape transport avec le temps réel sans jamais
        proposer un départ inatteignable compte tenu du temps de marche."""
        journeys: list[dict] = snapshot.get("itineraires") or []
        if not journeys:
            return
        primary = journeys[0]
        etapes = primary.get("etapes") or []
        first_idx = next(
            (i for i, e in enumerate(etapes) if e.get("type") == "transit"),
            None,
        )
        if first_idx is None:
            return
        first_leg = etapes[first_idx]
        line = first_leg.get("ligne")
        stop_name = first_leg.get("depart")
        dep_iso = first_leg.get("heure_depart")
        if not (line and stop_name and dep_iso):
            return
        try:
            planned_dep = datetime.fromisoformat(dep_iso)
        except ValueError:
            return

        # Inutile d'interroger le temps réel si le départ est dans plus de 45 min
        now = datetime.now(planned_dep.tzinfo)
        if (planned_dep - now).total_seconds() > 45 * 60:
            return

        # Temps minimal de marche avant ce 1er transport (marche domicile + éventuelle marche vers station voisine)
        initial_walk_s = sum(
            max(0, int(e.get("duree_min") or 0)) * 60
            for e in etapes[:first_idx]
            if e.get("type") == "walk"
        )
        initial_walk_s = max(initial_walk_s, self.walk_origin * 60)
        board_margin_s = 30 if initial_walk_s > 0 else 0
        earliest_catchable = now + timedelta(seconds=initial_walk_s + board_margin_s)

        try:
            stop_ids = await self.client.async_get_stop_ids_for_station(
                stop_name, line
            )
            if not stop_ids:
                return
            rt_deps = await self.client.async_get_departures(
                stop_ids, line, first_leg.get("direction")
            )
        except TCLAuthError:
            raise
        except TCLApiError as err:
            _LOGGER.debug("Temps réel indisponible pour itinéraire %s : %s", line, err)
            return

        # Ne fait correspondre qu'un passage temps réel RÉELLEMENT atteignable
        # (évite d'associer un véhicule partant dans 4 min quand on a 6 min de marche).
        best_match = None
        best_gap = 300.0
        for dep in rt_deps:
            if not dep.get("temps_reel") or not dep.get("heure"):
                continue
            try:
                rt_dt = datetime.fromisoformat(dep["heure"])
            except ValueError:
                continue
            if rt_dt < earliest_catchable:
                continue
            gap = abs((rt_dt - planned_dep).total_seconds())
            if gap <= best_gap:
                best_gap = gap
                best_match = (dep, rt_dt)

        if best_match is None:
            return

        dep, rt_dt = best_match
        shift_s = (rt_dt - planned_dep).total_seconds()
        retard_min = round(shift_s / 60)
        first_leg["temps_reel"] = True
        first_leg["retard"] = retard_min if retard_min != 0 else 0
        primary["temps_reel"] = True
        primary["retard"] = retard_min if retard_min != 0 else 0

        if abs(retard_min) >= 1:
            first_leg["heure_depart"] = rt_dt.isoformat()
            new_leave = max(
                now,
                rt_dt - timedelta(seconds=initial_walk_s + board_margin_s),
            )
            primary["depart_conseille"] = new_leave.isoformat()
            primary["attente_min"] = max(
                0, round((new_leave - now).total_seconds() / 60)
            )
            try:
                arr_leg = datetime.fromisoformat(first_leg["heure_arrivee"])
                first_leg["heure_arrivee"] = (
                    arr_leg + timedelta(seconds=shift_s)
                ).isoformat()
                if primary.get("correspondances", 0) == 0:
                    arr_total = datetime.fromisoformat(primary["arrivee"])
                    primary["arrivee"] = (
                        arr_total + timedelta(seconds=shift_s)
                    ).isoformat()
                    primary["duree_min"] = max(
                        1, primary["duree_min"] + retard_min
                    )
            except ValueError:
                pass

    async def _async_update_data(self) -> dict:
        snapshot = await self.router.async_compute_route_snapshot(
            self.origin,
            self.destination,
            walk_origin_min=self.walk_origin,
            walk_dest_min=self.walk_destination,
            max_transfers=self.max_transfers,
        )

        journeys = snapshot.get("itineraires", [])
        # Collecte toutes les lignes empruntées pour les alertes trafic
        lines: list[str] = []
        for j in journeys[:3]:
            for l in j.get("lignes", []):
                if l not in lines:
                    lines.append(l)

        # Temps réel sur le 1er départ + alertes sur toutes les lignes en parallèle
        tasks: list = [self._async_enrich_first_leg_realtime(snapshot)]
        if self.use_alerts and lines:
            tasks.extend(self.client.async_get_alerts(l) for l in lines)

        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Auth error éventuelle propagée pour déclencher reauth
        if isinstance(results[0], TCLAuthError):
            raise ConfigEntryAuthFailed(str(results[0])) from results[0]

        merged_alerts: dict[str, dict] = {}
        if self.use_alerts and lines:
            for line, res in zip(lines, results[1:]):
                if isinstance(res, BaseException):
                    _LOGGER.debug("Alertes indisponibles pour %s : %s", line, res)
                    continue
                for a in res:
                    key = f"{a.get('titre')}|{a.get('message')}"
                    existing = merged_alerts.get(key)
                    if existing is None:
                        merged_alerts[key] = {**a, "lignes": [line]}
                    elif line not in existing["lignes"]:
                        existing["lignes"].append(line)

        self.alerts = sorted(
            merged_alerts.values(),
            key=lambda a: (-alert_level(a), a.get("debut") or ""),
        )
        snapshot["alertes"] = self.alerts
        snapshot["router_status"] = self.router.status
        return snapshot
