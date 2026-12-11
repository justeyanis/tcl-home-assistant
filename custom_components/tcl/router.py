"""Moteur local de calcul d'itinéraire TCL (algorithme RAPTOR sur GTFS).

100 % autonome (aucune clé API externe, aucun quota) : exploite directement
l'archive officielle `GTFS_TCL.ZIP` déjà téléchargée par l'intégration.

Caractéristiques :
  - Regroupement intelligent des points d'arrêt en stations logiques ;
  - Correspondances pédestres automatiques entre stations proches (<= 400 m)
    via grille spatiale O(N) ;
  - Chargement journalier paresseux (uniquement si un itinéraire ou le service
    `tcl.plan_route` est utilisé) couvrant aussi les passages après minuit et
    les premiers départs du lendemain ;
  - Recherche RAPTOR O(log T) par motif de ligne avec pénalité de correspondance
    réaliste ;
  - Calcul multi-départs et scénarios « Si je pars maintenant / dans +X min ».
"""
from __future__ import annotations

import asyncio
import csv
import io
import logging
import math
import os
import time
import zipfile
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import FALLBACK_COLORS, ROUTE_SCENARIO_OFFSETS
from .gtfs import TCLGtfsSchedule, TZ_LYON, _parse_gtfs_date, _parse_gtfs_time, fuzzy_match, norm

_LOGGER = logging.getLogger(__name__)

# Paramètres de routage piéton / correspondances
TRANSFER_SAME_STATION_S = 180  # 3 min de changement de quai dans la même station
BOARDING_BUFFER_S = 30  # marge de montée au quai quand marche au départ > 0
MAX_WALK_TRANSFER_M = 400  # correspondance à pied entre stations voisines
MAX_DIRECT_WALK_M = 1200  # trajet 100 % à pied si stations très proches
WALK_SPEED_MPS = 1.2  # ~4,3 km/h (réaliste en ville avec feux)
WALK_TRANSFER_BUFFER_S = 60  # marge de sécurité correspondance
TRANSFER_SCORE_PENALTY_S = 180  # préfère un trajet direct à 1 correspondance gagnant < 3 min
MAX_FOOTPATHS_PER_STATION = 10
INF = 10**9

# GTFS route_type -> mode TCL
_ROUTE_TYPE_MODE = {
    "0": "tram",
    "1": "metro",
    "2": "tram",
    "3": "bus",
    "7": "funiculaire",
}


def _classify_mode(code: str, route_type: str) -> str:
    c = code.strip().upper()
    if c in ("A", "B", "C", "D", "E"):
        return "metro"
    if c in ("F1", "F2", "FUN"):
        return "funiculaire"
    if (c.startswith("T") and c[1:].isdigit()) or c in ("RX", "RHONEXPRESS"):
        return "tram"
    return _ROUTE_TYPE_MODE.get(route_type.strip(), "bus")


def _normalize_gtfs_color(raw: str | None, code: str) -> str:
    if raw:
        v = raw.strip().lstrip("#")
        if len(v) == 6 and all(ch in "0123456789abcdefABCDEF" for ch in v):
            return f"#{v.upper()}"
    return FALLBACK_COLORS.get(code.strip().upper(), "#6E7681")


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(min(1.0, a)))


@dataclass(slots=True)
class StationNode:
    idx: int
    name: str
    norm_name: str
    lat: float | None
    lon: float | None
    stop_ids: tuple[str, ...]


@dataclass(slots=True)
class RoutePattern:
    idx: int
    route_code: str
    route_name: str
    mode: str
    color: str
    stops: tuple[int, ...]
    # trips[t] = (dep_times, arr_times, headsign)
    trips: list[tuple[tuple[int, ...], tuple[int, ...], str]]
    # dep_cols[pos] = liste triée [(dep_time, trip_idx), ...] pour bisect_left
    dep_cols: list[list[tuple[int, int]]]


class DailyTransitGraph:
    """Graphe horaire RAPTOR compilé pour une journée de service donnée."""

    def __init__(
        self,
        service_day: date,
        zip_mtime: float,
        stations: list[StationNode],
        patterns: list[RoutePattern],
        station_patterns: list[list[tuple[int, int]]],
        footpaths: list[list[tuple[int, int, int]]],
        build_ms: int,
    ) -> None:
        self.service_day = service_day
        self.zip_mtime = zip_mtime
        self.stations = stations
        self.patterns = patterns
        self.station_patterns = station_patterns
        # footpaths[s] = [(neighbor_station_idx, walk_secs, dist_m), ...]
        self.footpaths = footpaths
        self.build_ms = build_ms
        self._by_norm: dict[str, int] = {s.norm_name: s.idx for s in stations}

    def resolve_station(self, query: str) -> StationNode | None:
        """Trouve la station logique correspondant à un nom (exact puis tolérant)."""
        q = norm(query)
        if not q:
            return None
        exact = self._by_norm.get(q)
        if exact is not None:
            return self.stations[exact]
        # Préférence : correspondance exacte par tokens/abréviations ou préfixe
        candidates = [s for s in self.stations if fuzzy_match(query, s.name)]
        if not candidates:
            return None
        candidates.sort(key=lambda s: (abs(len(s.norm_name) - len(q)), len(s.name)))
        return candidates[0]

    def _sec_to_iso(self, secs: int) -> str:
        base = datetime(
            self.service_day.year,
            self.service_day.month,
            self.service_day.day,
            tzinfo=TZ_LYON,
        )
        return (base + timedelta(seconds=secs)).isoformat()

    def _run_raptor(
        self,
        origin_idx: int,
        dest_idx: int,
        start_transit_sec: int,
        max_transfers: int,
    ) -> tuple[int, list[tuple]] | None:
        """Exécute RAPTOR et retourne (arrival_sec, raw_steps) ou None."""
        n_stations = len(self.stations)
        max_rounds = max(1, max_transfers + 1)

        best_arr = [INF] * n_stations
        round_arr: list[list[int]] = [[INF] * n_stations for _ in range(max_rounds + 1)]
        # parent[k][s] = tuple décrivant comment on atteint s au round k
        parents: list[dict[int, tuple]] = [{} for _ in range(max_rounds + 1)]

        # Round 0 : station d'origine + stations accessibles à pied autour
        best_arr[origin_idx] = start_transit_sec
        round_arr[0][origin_idx] = start_transit_sec
        marked: set[int] = {origin_idx}

        for nb, walk_s, dist_m in self.footpaths[origin_idx]:
            arr_nb = start_transit_sec + walk_s
            if arr_nb < best_arr[nb]:
                best_arr[nb] = arr_nb
                round_arr[0][nb] = arr_nb
                parents[0][nb] = ("walk", origin_idx, walk_s, dist_m, start_transit_sec, arr_nb)
                marked.add(nb)

        station_patterns = self.station_patterns
        patterns = self.patterns
        footpaths = self.footpaths

        # Borne supérieure de recherche (4 h après départ) pour éviter de scanner toute la journée
        horizon_sec = start_transit_sec + 4 * 3600

        for k in range(1, max_rounds + 1):
            prev_round = round_arr[k - 1]
            curr_round = round_arr[k]
            curr_parents = parents[k]

            # Collecte les motifs desservant les stations marquées (position la plus tôt)
            queue: dict[int, int] = {}
            for s in marked:
                for p_idx, pos in station_patterns[s]:
                    old_pos = queue.get(p_idx)
                    if old_pos is None or pos < old_pos:
                        queue[p_idx] = pos

            if not queue:
                break

            transit_marked: set[int] = set()
            dest_cutoff = min(best_arr[dest_idx], horizon_sec)

            for p_idx, start_pos in queue.items():
                pat = patterns[p_idx]
                stops = pat.stops
                trips = pat.trips
                dep_cols = pat.dep_cols

                cur_trip_idx = -1
                cur_dep_times: tuple[int, ...] = ()
                cur_arr_times: tuple[int, ...] = ()
                board_pos = -1
                board_time = INF

                for pos in range(start_pos, len(stops)):
                    s = stops[pos]

                    # 1. Descente possible du véhicule courant
                    if cur_trip_idx != -1:
                        arr_t = cur_arr_times[pos]
                        if arr_t < best_arr[s] and arr_t < dest_cutoff:
                            best_arr[s] = arr_t
                            curr_round[s] = arr_t
                            curr_parents[s] = (
                                "transit",
                                stops[board_pos],
                                p_idx,
                                cur_trip_idx,
                                board_pos,
                                pos,
                                board_time,
                                arr_t,
                            )
                            transit_marked.add(s)
                            if s == dest_idx:
                                dest_cutoff = arr_t

                    # 2. Montée possible sur un véhicule plus tôt depuis le round précédent
                    prev_t = prev_round[s]
                    if prev_t < dest_cutoff:
                        # Au round 1 (premier transport), on est déjà sur le quai ;
                        # aux rounds suivants, on applique la marge de correspondance
                        # sauf si on vient déjà d'arriver via une marche inter-stations.
                        prev_parent = parents[k - 1].get(s)
                        need_transfer = k > 1 and (
                            prev_parent is None or prev_parent[0] != "walk"
                        )
                        earliest_board = prev_t + (
                            TRANSFER_SAME_STATION_S if need_transfer else 0
                        )
                        if cur_trip_idx == -1 or earliest_board < cur_dep_times[pos]:
                            col = dep_cols[pos]
                            ci = bisect_left(col, (earliest_board, -1))
                            if ci < len(col):
                                cand_dep, cand_tidx = col[ci]
                                if cand_dep < dest_cutoff and (
                                    cur_trip_idx == -1
                                    or cand_dep < cur_dep_times[pos]
                                ):
                                    cur_trip_idx = cand_tidx
                                    cur_dep_times, cur_arr_times, _ = trips[cand_tidx]
                                    board_pos = pos
                                    board_time = cand_dep

            if not transit_marked:
                break

            # 3. Relaxation des correspondances pédestres depuis les stations atteintes en transport
            next_marked = set(transit_marked)
            for s in transit_marked:
                base_t = curr_round[s]
                for nb, walk_s, dist_m in footpaths[s]:
                    arr_nb = base_t + walk_s
                    if arr_nb < best_arr[nb] and arr_nb < dest_cutoff:
                        best_arr[nb] = arr_nb
                        curr_round[nb] = arr_nb
                        curr_parents[nb] = (
                            "walk",
                            s,
                            walk_s,
                            dist_m,
                            base_t,
                            arr_nb,
                        )
                        next_marked.add(nb)
                        if nb == dest_idx:
                            dest_cutoff = arr_nb

            marked = next_marked

        # Sélection du meilleur round à destination (compromis temps / correspondances)
        best_round = -1
        best_score = INF
        for k in range(0, max_rounds + 1):
            arr_t = round_arr[k][dest_idx]
            if arr_t >= INF:
                continue
            transfers = max(0, k - 1)
            score = arr_t + transfers * TRANSFER_SCORE_PENALTY_S
            if score < best_score:
                best_score = score
                best_round = k

        if best_round < 0:
            return None

        # Reconstruction de la chaîne d'étapes
        raw_steps: list[tuple] = []
        s = dest_idx
        k = best_round
        guard = 0
        while not (s == origin_idx and k == 0) and guard < 20:
            guard += 1
            step = parents[k].get(s)
            if step is None:
                # Si la station a été héritée d'un round antérieur
                if k > 0 and round_arr[k - 1][s] == round_arr[k][s]:
                    k -= 1
                    continue
                return None
            raw_steps.append(step)
            if step[0] == "walk":
                s = step[1]
            else:
                s = step[1]
                k -= 1
        raw_steps.reverse()
        return round_arr[best_round][dest_idx], raw_steps

    def plan_single(
        self,
        origin: StationNode,
        dest: StationNode,
        depart_sec: int,
        walk_origin_min: int = 0,
        walk_dest_min: int = 0,
        max_transfers: int = 3,
    ) -> dict[str, Any] | None:
        """Calcule l'itinéraire optimal pour un instant de départ donné."""
        walk_origin_s = max(0, walk_origin_min) * 60
        walk_dest_s = max(0, walk_dest_min) * 60
        # Petite marge de sécurité (30 s) quand on arrive à pied au quai
        board_margin_s = BOARDING_BUFFER_S if walk_origin_s > 0 else 0

        # Cas particulier : même station ou très proche à pied
        if origin.idx == dest.idx:
            total_s = walk_origin_s + walk_dest_s
            return {
                "depart_demande": self._sec_to_iso(depart_sec),
                "depart_conseille": self._sec_to_iso(depart_sec),
                "arrivee": self._sec_to_iso(depart_sec + total_s),
                "duree_min": round(total_s / 60),
                "trajet_min": round(total_s / 60),
                "attente_min": 0,
                "correspondances": 0,
                "marche_total_min": walk_origin_min + walk_dest_min,
                "lignes": [],
                "temps_reel": False,
                "retard": None,
                "etapes": [],
                "_first_transit_dep_sec": None,
                "_leave_sec": depart_sec,
            }

        res = self._run_raptor(
            origin.idx,
            dest.idx,
            depart_sec + walk_origin_s + board_margin_s,
            max_transfers,
        )

        # Alternative 100 % à pied si les deux stations sont à moins de 1,2 km
        direct_walk_s: int | None = None
        direct_dist_m: int | None = None
        if (
            origin.lat is not None
            and origin.lon is not None
            and dest.lat is not None
            and dest.lon is not None
        ):
            dist = _haversine_m(origin.lat, origin.lon, dest.lat, dest.lon)
            if dist <= MAX_DIRECT_WALK_M:
                direct_dist_m = int(round(dist))
                direct_walk_s = max(60, int(dist / WALK_SPEED_MPS))

        if res is None:
            if direct_walk_s is None:
                return None
            arr_s = depart_sec + walk_origin_s + direct_walk_s + walk_dest_s
            return {
                "depart_demande": self._sec_to_iso(depart_sec),
                "depart_conseille": self._sec_to_iso(depart_sec),
                "arrivee": self._sec_to_iso(arr_s),
                "duree_min": max(1, round((arr_s - depart_sec) / 60)),
                "trajet_min": max(1, round((arr_s - depart_sec) / 60)),
                "attente_min": 0,
                "correspondances": 0,
                "marche_total_min": round((arr_s - depart_sec) / 60),
                "lignes": [],
                "temps_reel": False,
                "retard": None,
                "etapes": [
                    {
                        "type": "walk",
                        "depart": origin.name,
                        "arrivee": dest.name,
                        "heure_depart": self._sec_to_iso(depart_sec + walk_origin_s),
                        "heure_arrivee": self._sec_to_iso(
                            depart_sec + walk_origin_s + direct_walk_s
                        ),
                        "duree_min": max(1, round(direct_walk_s / 60)),
                        "distance_m": direct_dist_m,
                    }
                ],
                "_first_transit_dep_sec": None,
                "_leave_sec": depart_sec,
            }

        transit_arr_s, raw_steps = res

        # Calcul du "départ conseillé" (partir au plus tard sans rater le 1er transport)
        first_transit_idx = next(
            (i for i, st in enumerate(raw_steps) if st[0] == "transit"), None
        )
        initial_walk_s = 0
        first_transit_dep_sec: int | None = None
        if first_transit_idx is not None:
            first_transit_dep_sec = raw_steps[first_transit_idx][6]
            for st in raw_steps[:first_transit_idx]:
                if st[0] == "walk":
                    initial_walk_s += st[2]
            leave_sec = max(
                depart_sec,
                first_transit_dep_sec - walk_origin_s - initial_walk_s - board_margin_s,
            )
        else:
            leave_sec = depart_sec

        final_arr_s = transit_arr_s + walk_dest_s

        # Construction des étapes lisibles
        etapes: list[dict[str, Any]] = []
        lignes: list[str] = []
        walk_total_s = walk_origin_s + walk_dest_s

        if walk_origin_s > 0:
            etapes.append(
                {
                    "type": "walk",
                    "depart": "Départ",
                    "arrivee": origin.name,
                    "heure_depart": self._sec_to_iso(leave_sec),
                    "heure_arrivee": self._sec_to_iso(leave_sec + walk_origin_s),
                    "duree_min": walk_origin_min,
                    "distance_m": None,
                }
            )

        transit_count = 0
        for idx_step, st in enumerate(raw_steps):
            if st[0] == "walk":
                _, from_s, walk_s, dist_m, t_start, t_end = st
                # Trouve la station cible (étape suivante ou destination)
                if idx_step + 1 < len(raw_steps):
                    to_s = raw_steps[idx_step + 1][1]
                else:
                    to_s = dest.idx
                if idx_step < (first_transit_idx or 0) and first_transit_dep_sec is not None:
                    t_start = leave_sec + walk_origin_s
                    t_end = t_start + walk_s
                walk_total_s += walk_s
                etapes.append(
                    {
                        "type": "walk",
                        "depart": self.stations[from_s].name,
                        "arrivee": self.stations[to_s].name,
                        "heure_depart": self._sec_to_iso(t_start),
                        "heure_arrivee": self._sec_to_iso(t_end),
                        "duree_min": max(1, round(walk_s / 60)),
                        "distance_m": dist_m,
                    }
                )
            else:
                _, from_s, p_idx, trip_idx, b_pos, a_pos, b_time, a_time = st
                pat = self.patterns[p_idx]
                _, _, headsign = pat.trips[trip_idx]
                to_s = pat.stops[a_pos]
                transit_count += 1
                if pat.route_code not in lignes:
                    lignes.append(pat.route_code)
                etapes.append(
                    {
                        "type": "transit",
                        "ligne": pat.route_code,
                        "mode": pat.mode,
                        "couleur": pat.color,
                        "direction": headsign or self.stations[pat.stops[-1]].name,
                        "depart": self.stations[from_s].name,
                        "arrivee": self.stations[to_s].name,
                        "heure_depart": self._sec_to_iso(b_time),
                        "heure_arrivee": self._sec_to_iso(a_time),
                        "duree_min": max(1, round((a_time - b_time) / 60)),
                        "arrets": max(1, a_pos - b_pos),
                        "temps_reel": False,
                        "retard": None,
                    }
                )

        if walk_dest_s > 0:
            etapes.append(
                {
                    "type": "walk",
                    "depart": dest.name,
                    "arrivee": "Arrivée",
                    "heure_depart": self._sec_to_iso(transit_arr_s),
                    "heure_arrivee": self._sec_to_iso(final_arr_s),
                    "duree_min": walk_dest_min,
                    "distance_m": None,
                }
            )

        return {
            "depart_demande": self._sec_to_iso(depart_sec),
            "depart_conseille": self._sec_to_iso(leave_sec),
            "arrivee": self._sec_to_iso(final_arr_s),
            "duree_min": max(1, round((final_arr_s - depart_sec) / 60)),
            "trajet_min": max(1, round((final_arr_s - leave_sec) / 60)),
            "attente_min": max(0, round((leave_sec - depart_sec) / 60)),
            "correspondances": max(0, transit_count - 1),
            "marche_total_min": round(walk_total_s / 60),
            "lignes": lignes,
            "temps_reel": False,
            "retard": None,
            "etapes": etapes,
            "_first_transit_dep_sec": first_transit_dep_sec,
            "_leave_sec": leave_sec,
        }

    def plan_journeys(
        self,
        origin_name: str,
        dest_name: str,
        depart_dt: datetime,
        walk_origin_min: int = 0,
        walk_dest_min: int = 0,
        max_transfers: int = 3,
        count: int = 4,
    ) -> list[dict[str, Any]]:
        """Retourne les `count` prochains itinéraires distincts à partir de `depart_dt`."""
        origin = self.resolve_station(origin_name)
        dest = self.resolve_station(dest_name)
        if origin is None or dest is None:
            return []

        base = datetime(
            self.service_day.year,
            self.service_day.month,
            self.service_day.day,
            tzinfo=TZ_LYON,
        )
        depart_sec = int((depart_dt.astimezone(TZ_LYON) - base).total_seconds())
        journeys: list[dict[str, Any]] = []
        seen_sigs: set[tuple] = set()
        cursor = depart_sec

        for _ in range(count * 3):
            if len(journeys) >= count:
                break
            j = self.plan_single(
                origin, dest, cursor, walk_origin_min, walk_dest_min, max_transfers
            )
            if j is None:
                break
            sig = tuple(
                (e.get("ligne"), e.get("heure_depart"), e.get("heure_arrivee"))
                for e in j["etapes"]
                if e["type"] == "transit"
            )
            if sig not in seen_sigs:
                seen_sigs.add(sig)
                journeys.append(j)
            first_dep = j.get("_first_transit_dep_sec")
            if first_dep is None:
                break
            next_cursor = first_dep - max(0, walk_origin_min) * 60 + 60
            if next_cursor <= cursor:
                cursor += 120
            else:
                cursor = next_cursor

        return journeys

    def compute_scenarios(
        self,
        origin_name: str,
        dest_name: str,
        now_dt: datetime,
        offsets: tuple[int, ...] = ROUTE_SCENARIO_OFFSETS,
        walk_origin_min: int = 0,
        walk_dest_min: int = 0,
        max_transfers: int = 3,
    ) -> list[dict[str, Any]]:
        """Calcule « si je pars maintenant / dans +5 / +10 / +15 / +30 / +60 min ».

        Optimisation : si un décalage tombe avant le `depart_conseille` du
        trajet déjà calculé, le même trajet reste optimal (zéro recalcul RAPTOR).
        """
        origin = self.resolve_station(origin_name)
        dest = self.resolve_station(dest_name)
        if origin is None or dest is None:
            return []

        base = datetime(
            self.service_day.year,
            self.service_day.month,
            self.service_day.day,
            tzinfo=TZ_LYON,
        )
        now_sec = int((now_dt.astimezone(TZ_LYON) - base).total_seconds())
        scenarios: list[dict[str, Any]] = []
        last_j: dict[str, Any] | None = None

        for offset_min in offsets:
            target_sec = now_sec + offset_min * 60
            if (
                last_j is not None
                and last_j.get("_leave_sec") is not None
                and target_sec <= last_j["_leave_sec"]
            ):
                j = dict(last_j)
                arr_dt = datetime.fromisoformat(j["arrivee"])
                req_dt = base + timedelta(seconds=target_sec)
                leave_sec = j["_leave_sec"]
                j["depart_demande"] = req_dt.isoformat()
                j["duree_min"] = max(1, round((arr_dt - req_dt).total_seconds() / 60))
                j["attente_min"] = max(0, round((leave_sec - target_sec) / 60))
            else:
                j = self.plan_single(
                    origin,
                    dest,
                    target_sec,
                    walk_origin_min,
                    walk_dest_min,
                    max_transfers,
                )
                if j is None:
                    continue
                last_j = j

            scenarios.append(
                {
                    "offset_min": offset_min,
                    "depart_demande": j["depart_demande"],
                    "depart_conseille": j["depart_conseille"],
                    "arrivee": j["arrivee"],
                    "duree_min": j["duree_min"],
                    "trajet_min": j["trajet_min"],
                    "attente_min": j["attente_min"],
                    "correspondances": j["correspondances"],
                    "lignes": j["lignes"],
                    "etapes": j["etapes"],
                }
            )
        return scenarios


def strip_internal_fields(journey: dict[str, Any]) -> dict[str, Any]:
    """Retire les clés internes préfixées `_` avant exposition en attribut HA."""
    return {k: v for k, v in journey.items() if not k.startswith("_")}


def build_daily_graph(zip_path: str, service_day: date) -> DailyTransitGraph:
    """Compile le graphe RAPTOR du jour depuis `GTFS_TCL.ZIP` (exécuté en executor)."""
    t0 = time.monotonic()
    zip_mtime = os.path.getmtime(zip_path)
    prev_day = service_day - timedelta(days=1)
    next_day = service_day + timedelta(days=1)

    with zipfile.ZipFile(zip_path) as z:

        def dict_reader(name: str):
            return csv.DictReader(
                io.TextIOWrapper(z.open(name), encoding="utf-8-sig")
            )

        # 1. Calendriers : services actifs pour J-1, J, J+1
        weekdays = (
            "monday",
            "tuesday",
            "wednesday",
            "thursday",
            "friday",
            "saturday",
            "sunday",
        )
        services_raw: dict[str, tuple[set[int], date, date, set[date], set[date]]] = {}
        try:
            for row in dict_reader("calendar.txt"):
                sid = row.get("service_id", "")
                if not sid:
                    continue
                days = {i for i, d in enumerate(weekdays) if row.get(d) == "1"}
                services_raw[sid] = (
                    days,
                    _parse_gtfs_date(row.get("start_date")),
                    _parse_gtfs_date(row.get("end_date")),
                    set(),
                    set(),
                )
        except KeyError:
            pass

        try:
            for row in dict_reader("calendar_dates.txt"):
                sid = row.get("service_id", "")
                if not sid:
                    continue
                if sid not in services_raw:
                    services_raw[sid] = (set(), date.min, date.max, set(), set())
                d = _parse_gtfs_date(row.get("date"))
                if row.get("exception_type") == "1":
                    services_raw[sid][3].add(d)
                else:
                    services_raw[sid][4].add(d)
        except KeyError:
            pass

        def is_active(sid: str, target: date) -> bool:
            svc = services_raw.get(sid)
            if svc is None:
                return False
            days, start, end, added, removed = svc
            if target in removed:
                return False
            if target in added:
                return True
            return start <= target <= end and target.weekday() in days

        active_prev = {sid for sid in services_raw if is_active(sid, prev_day)}
        active_curr = {sid for sid in services_raw if is_active(sid, service_day)}
        active_next = {sid for sid in services_raw if is_active(sid, next_day)}

        # 2. Stations : regroupement par parent_station puis nom normalisé
        raw_stops: dict[str, tuple[str, float | None, float | None, str]] = {}
        for row in dict_reader("stops.txt"):
            sid = row.get("stop_id")
            name = (row.get("stop_name") or "").strip()
            if not sid or not name:
                continue
            try:
                lat = float(row["stop_lat"]) if row.get("stop_lat") else None
                lon = float(row["stop_lon"]) if row.get("stop_lon") else None
            except ValueError:
                lat, lon = None, None
            raw_stops[sid] = (name, lat, lon, (row.get("parent_station") or "").strip())

        station_groups: dict[str, dict[str, Any]] = {}
        stop_id_to_norm: dict[str, str] = {}
        for sid, (name, lat, lon, parent_id) in raw_stops.items():
            canonical_name = (
                raw_stops[parent_id][0] if parent_id in raw_stops else name
            )
            n = norm(canonical_name)
            if not n:
                continue
            stop_id_to_norm[sid] = n
            grp = station_groups.get(n)
            if grp is None:
                grp = station_groups[n] = {
                    "name": canonical_name,
                    "lats": [],
                    "lons": [],
                    "stop_ids": [],
                }
            grp["stop_ids"].append(sid)
            if lat is not None and lon is not None and (lat != 0 or lon != 0):
                grp["lats"].append(lat)
                grp["lons"].append(lon)

        stations: list[StationNode] = []
        norm_to_idx: dict[str, int] = {}
        for idx, (n, grp) in enumerate(sorted(station_groups.items())):
            norm_to_idx[n] = idx
            avg_lat = (
                sum(grp["lats"]) / len(grp["lats"]) if grp["lats"] else None
            )
            avg_lon = (
                sum(grp["lons"]) / len(grp["lons"]) if grp["lons"] else None
            )
            stations.append(
                StationNode(
                    idx=idx,
                    name=grp["name"],
                    norm_name=n,
                    lat=avg_lat,
                    lon=avg_lon,
                    stop_ids=tuple(grp["stop_ids"]),
                )
            )
        stop_id_to_station: dict[str, int] = {
            sid: norm_to_idx[n] for sid, n in stop_id_to_norm.items()
        }

        # 3. Correspondances pédestres via grille spatiale O(N)
        cell_lat = 0.004  # ~445 m
        cell_lon = 0.0055  # ~430 m à Lyon (45.76°N)
        grid: dict[tuple[int, int], list[int]] = {}
        for st in stations:
            if st.lat is None or st.lon is None:
                continue
            gx = int(st.lat / cell_lat)
            gy = int(st.lon / cell_lon)
            grid.setdefault((gx, gy), []).append(st.idx)

        footpaths: list[list[tuple[int, int, int]]] = [[] for _ in stations]
        for st in stations:
            if st.lat is None or st.lon is None:
                continue
            gx = int(st.lat / cell_lat)
            gy = int(st.lon / cell_lon)
            nearby: list[tuple[float, int]] = []
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for other_idx in grid.get((gx + dx, gy + dy), ()):
                        if other_idx == st.idx:
                            continue
                        other = stations[other_idx]
                        dist = _haversine_m(st.lat, st.lon, other.lat, other.lon)
                        if dist <= MAX_WALK_TRANSFER_M:
                            nearby.append((dist, other_idx))
            if nearby:
                nearby.sort()
                footpaths[st.idx] = [
                    (
                        other_idx,
                        max(90, int(dist / WALK_SPEED_MPS) + WALK_TRANSFER_BUFFER_S),
                        int(round(dist)),
                    )
                    for dist, other_idx in nearby[:MAX_FOOTPATHS_PER_STATION]
                ]

        # 4. Lignes (routes.txt)
        routes: dict[str, tuple[str, str, str, str]] = {}
        for row in dict_reader("routes.txt"):
            rid = row.get("route_id")
            if not rid:
                continue
            code = (row.get("route_short_name") or rid).strip()
            long_name = (row.get("route_long_name") or code).strip()
            mode = _classify_mode(code, row.get("route_type") or "")
            color = _normalize_gtfs_color(row.get("route_color"), code)
            routes[rid] = (code, long_name, mode, color)

        # 5. Courses actives (J-1, J, J+1)
        # trip_id -> (route_id, headsign, flags_bitmask)
        # bit 1 = prev, bit 2 = curr, bit 4 = next
        trip_meta: dict[str, tuple[str, str, int]] = {}
        for row in dict_reader("trips.txt"):
            tid = row.get("trip_id")
            rid = row.get("route_id")
            sid = row.get("service_id", "")
            if not tid or rid not in routes:
                continue
            flags = (
                (1 if sid in active_prev else 0)
                | (2 if sid in active_curr else 0)
                | (4 if sid in active_next else 0)
            )
            if flags:
                trip_meta[tid] = (rid, (row.get("trip_headsign") or "").strip(), flags)

        # 6. Lecture rapide de stop_times.txt (un seul passage, csv.reader indexé)
        trip_stops: dict[str, list[tuple[int, int, int, int]]] = {}
        with io.TextIOWrapper(
            z.open("stop_times.txt"), encoding="utf-8-sig", newline=""
        ) as st_file:
            raw_reader = csv.reader(st_file)
            header = next(raw_reader, None)
            if header:
                col = {name.strip(): idx for idx, name in enumerate(header)}
                i_trip = col.get("trip_id")
                i_stop = col.get("stop_id")
                i_seq = col.get("stop_sequence")
                i_arr = col.get("arrival_time")
                i_dep = col.get("departure_time")
                if i_trip is not None and i_stop is not None:
                    min_len = max(
                        i
                        for i in (i_trip, i_stop, i_seq, i_arr, i_dep)
                        if i is not None
                    ) + 1
                    for row in raw_reader:
                        if len(row) < min_len:
                            continue
                        tid = row[i_trip]
                        if tid not in trip_meta:
                            continue
                        s_idx = stop_id_to_station.get(row[i_stop])
                        if s_idx is None:
                            continue
                        dep_s = _parse_gtfs_time(
                            row[i_dep] if i_dep is not None else ""
                        )
                        arr_s = _parse_gtfs_time(
                            row[i_arr] if i_arr is not None else ""
                        )
                        if dep_s is None and arr_s is None:
                            continue
                        if dep_s is None:
                            dep_s = arr_s
                        if arr_s is None:
                            arr_s = dep_s
                        try:
                            seq = int(row[i_seq]) if i_seq is not None else 0
                        except ValueError:
                            seq = 0
                        trip_stops.setdefault(tid, []).append(
                            (seq, s_idx, arr_s, dep_s)  # type: ignore[arg-type]
                        )

        # 7. Regroupement en motifs (RoutePattern)
        pattern_map: dict[
            tuple[str, tuple[int, ...]],
            list[tuple[tuple[int, ...], tuple[int, ...], str]],
        ] = {}

        for tid, st_list in trip_stops.items():
            if len(st_list) < 2:
                continue
            st_list.sort(key=lambda x: x[0])
            # Dédoublonne les arrêts consécutifs appartenant à la même station
            stops_seq: list[int] = []
            arr_seq: list[int] = []
            dep_seq: list[int] = []
            for _, s_idx, arr_s, dep_s in st_list:
                if stops_seq and stops_seq[-1] == s_idx:
                    dep_seq[-1] = max(dep_seq[-1], dep_s)
                    continue
                stops_seq.append(s_idx)
                arr_seq.append(arr_s)
                dep_seq.append(dep_s)
            if len(stops_seq) < 2:
                continue

            rid, headsign, flags = trip_meta[tid]
            key = (rid, tuple(stops_seq))
            bucket = pattern_map.setdefault(key, [])

            # Service J-1 après minuit (>= 24 h) ramené sur J (00:00..04:00)
            if (flags & 1) and dep_seq[-1] >= 86400:
                bucket.append(
                    (
                        tuple(t - 86400 for t in dep_seq),
                        tuple(t - 86400 for t in arr_seq),
                        headsign,
                    )
                )
            # Service du jour J
            if flags & 2:
                bucket.append((tuple(dep_seq), tuple(arr_seq), headsign))
            # Service J+1 tôt le matin (< 08:00) décalé de +24 h pour les requêtes tardives
            if (flags & 4) and dep_seq[0] < 8 * 3600:
                bucket.append(
                    (
                        tuple(t + 86400 for t in dep_seq),
                        tuple(t + 86400 for t in arr_seq),
                        headsign,
                    )
                )

        patterns: list[RoutePattern] = []
        station_patterns: list[list[tuple[int, int]]] = [[] for _ in stations]

        for (rid, stops_tuple), p_trips in pattern_map.items():
            if not p_trips:
                continue
            p_idx = len(patterns)
            p_trips.sort(key=lambda t: t[0][0])
            # Construit une colonne de départs triée par arrêt pour bisect_left O(log T)
            n_pos = len(stops_tuple)
            dep_cols: list[list[tuple[int, int]]] = [
                sorted((p_trips[ti][0][pos], ti) for ti in range(len(p_trips)))
                for pos in range(n_pos)
            ]
            code, long_name, mode, color = routes[rid]
            patterns.append(
                RoutePattern(
                    idx=p_idx,
                    route_code=code,
                    route_name=long_name,
                    mode=mode,
                    color=color,
                    stops=stops_tuple,
                    trips=p_trips,
                    dep_cols=dep_cols,
                )
            )
            for pos, s_idx in enumerate(stops_tuple):
                station_patterns[s_idx].append((p_idx, pos))

    build_ms = int((time.monotonic() - t0) * 1000)
    _LOGGER.info(
        "Graphe itinéraires TCL compilé pour %s en %d ms : %d stations, %d motifs",
        service_day,
        build_ms,
        len(stations),
        len(patterns),
    )
    return DailyTransitGraph(
        service_day=service_day,
        zip_mtime=zip_mtime,
        stations=stations,
        patterns=patterns,
        station_patterns=station_patterns,
        footpaths=footpaths,
        build_ms=build_ms,
    )


class TCLTransitRouter:
    """Gestionnaire asynchrone du graphe d'itinéraires (paresseux et partagé)."""

    def __init__(self, hass: HomeAssistant, gtfs: TCLGtfsSchedule) -> None:
        self._hass = hass
        self._gtfs = gtfs
        self._lock = asyncio.Lock()
        self._graph: DailyTransitGraph | None = None
        self._loading = False
        self._last_error: str | None = None

    @property
    def status(self) -> dict[str, Any]:
        g = self._graph
        return {
            "ready": g is not None,
            "loading": self._loading,
            "service_day": g.service_day.isoformat() if g else None,
            "stations_count": len(g.stations) if g else 0,
            "patterns_count": len(g.patterns) if g else 0,
            "build_ms": g.build_ms if g else None,
            "last_error": self._last_error,
        }

    async def async_get_graph(
        self, target_day: date | None = None
    ) -> DailyTransitGraph | None:
        """Retourne le graphe compilé pour `target_day` (le construit si besoin)."""
        day = target_day or dt_util.now(TZ_LYON).date()
        zip_path = self._gtfs.zip_path

        if (
            self._graph is not None
            and self._graph.service_day == day
            and os.path.exists(zip_path)
            and os.path.getmtime(zip_path) == self._graph.zip_mtime
        ):
            return self._graph

        async with self._lock:
            # Double-vérification sous le verrou
            if (
                self._graph is not None
                and self._graph.service_day == day
                and os.path.exists(zip_path)
                and os.path.getmtime(zip_path) == self._graph.zip_mtime
            ):
                return self._graph

            self._loading = True
            try:
                ensured = await self._gtfs.async_ensure_downloaded()
                if not ensured or not os.path.exists(ensured):
                    self._last_error = "Archive GTFS indisponible"
                    return None
                graph = await self._hass.async_add_executor_job(
                    build_daily_graph, ensured, day
                )
                self._graph = graph
                self._last_error = None
                return graph
            except Exception as err:  # noqa: BLE001
                self._last_error = str(err)
                _LOGGER.warning("Construction du graphe itinéraires impossible : %s", err)
                return None
            finally:
                self._loading = False

    def async_schedule_warmup(self) -> None:
        """Prépare le graphe en tâche de fond sans bloquer le démarrage de HA."""
        if self._graph is not None or self._loading:
            return
        self._hass.async_create_background_task(
            self.async_get_graph(), name="tcl_router_warmup"
        )

    async def async_plan_route(
        self,
        origin: str,
        destination: str,
        depart_dt: datetime | None = None,
        walk_origin_min: int = 0,
        walk_dest_min: int = 0,
        max_transfers: int = 3,
        count: int = 4,
    ) -> list[dict[str, Any]]:
        """Calcule les prochains itinéraires entre deux stations TCL."""
        when = (depart_dt or dt_util.now(TZ_LYON)).astimezone(TZ_LYON)
        graph = await self.async_get_graph(when.date())
        if graph is None:
            return []
        raw = await self._hass.async_add_executor_job(
            graph.plan_journeys,
            origin,
            destination,
            when,
            walk_origin_min,
            walk_dest_min,
            max_transfers,
            count,
        )
        return [strip_internal_fields(j) for j in raw]

    async def async_compute_route_snapshot(
        self,
        origin: str,
        destination: str,
        walk_origin_min: int = 0,
        walk_dest_min: int = 0,
        max_transfers: int = 3,
        offsets: tuple[int, ...] = ROUTE_SCENARIO_OFFSETS,
        count: int = 5,
    ) -> dict[str, Any]:
        """Calcule à la fois les prochains départs et les scénarios « +X min »."""
        now = dt_util.now(TZ_LYON)
        graph = await self.async_get_graph(now.date())
        if graph is None:
            return {
                "ready": False,
                "itineraires": [],
                "scenarios": [],
                "origine_resolue": origin,
                "destination_resolue": destination,
            }

        def _compute() -> dict[str, Any]:
            orig_node = graph.resolve_station(origin)
            dest_node = graph.resolve_station(destination)
            if orig_node is None or dest_node is None:
                return {
                    "ready": True,
                    "error": (
                        f"Station introuvable : "
                        f"{origin if orig_node is None else destination}"
                    ),
                    "itineraires": [],
                    "scenarios": [],
                    "origine_resolue": orig_node.name if orig_node else origin,
                    "destination_resolue": dest_node.name if dest_node else destination,
                }
            journeys = [
                strip_internal_fields(j)
                for j in graph.plan_journeys(
                    orig_node.name,
                    dest_node.name,
                    now,
                    walk_origin_min,
                    walk_dest_min,
                    max_transfers,
                    count,
                )
            ]
            scenarios = graph.compute_scenarios(
                orig_node.name,
                dest_node.name,
                now,
                offsets,
                walk_origin_min,
                walk_dest_min,
                max_transfers,
            )
            # Si un temps de marche au départ est configuré, calcule aussi le
            # prochain départ direct depuis la station (sans marche), uniquement
            # s'il part plus tôt que le premier itinéraire réaliste.
            prochain_direct = None
            if walk_origin_min > 0:
                direct_list = graph.plan_journeys(
                    orig_node.name,
                    dest_node.name,
                    now,
                    walk_origin_min=0,
                    walk_dest_min=walk_dest_min,
                    max_transfers=max_transfers,
                    count=1,
                )
                if direct_list:
                    cand = strip_internal_fields(direct_list[0])
                    first_real_dep = None
                    if journeys:
                        leg0 = next(
                            (e for e in journeys[0].get("etapes", []) if e.get("type") == "transit"),
                            None,
                        )
                        first_real_dep = leg0.get("heure_depart") if leg0 else None
                    cand_leg0 = next(
                        (e for e in cand.get("etapes", []) if e.get("type") == "transit"),
                        None,
                    )
                    cand_dep = cand_leg0.get("heure_depart") if cand_leg0 else None
                    if cand_dep and (not first_real_dep or cand_dep < first_real_dep):
                        prochain_direct = cand

            return {
                "ready": True,
                "itineraires": journeys,
                "prochain_direct": prochain_direct,
                "scenarios": scenarios,
                "origine_resolue": orig_node.name,
                "destination_resolue": dest_node.name,
            }

        return await self._hass.async_add_executor_job(_compute)
