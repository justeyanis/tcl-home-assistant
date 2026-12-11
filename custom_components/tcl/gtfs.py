"""Horaires théoriques GTFS TCL.

Complète le temps réel (tclpassagearret) quand celui-ci est vide, typiquement
la nuit : permet d'afficher les premiers départs du lendemain.

Le fichier GTFS officiel est téléchargé en streaming avec les mêmes
identifiants data.grandlyon.com (licence Mobilités) et ré-indexé uniquement
pour les stations/lignes configurées, en tâche de fond.
"""
from __future__ import annotations

import asyncio
import csv
import io
import logging
import os
import time
import unicodedata
import zipfile
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)

# Les horaires TCL (GTFS et temps réel) sont exprimés en heure de Lyon,
# indépendamment du fuseau configuré dans Home Assistant.
TZ_LYON = ZoneInfo("Europe/Paris")

GTFS_URL = (
    "https://download.data.grandlyon.com/files/rdata/"
    "tcl_sytral.tcltheorique/GTFS_TCL.ZIP"
)
MAX_AGE_SECONDS = 7 * 24 * 3600  # re-téléchargement hebdomadaire
FAILURE_COOLDOWN_SECONDS = 30 * 60  # éviter de réessayer toutes les 60 s
DOWNLOAD_TIMEOUT = aiohttp.ClientTimeout(total=900, sock_read=120)
DOWNLOAD_CHUNK_SIZE = 65536
PREWARM_DEBOUNCE_SECONDS = 2.0


def norm(value: str | None) -> str:
    """Normalisation tolérante : accents, casse, ponctuation."""
    if not value:
        return ""
    text = unicodedata.normalize("NFD", str(value))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = "".join(c if c.isalnum() else " " for c in text.casefold())
    return " ".join(text.split())


# Abréviations des girouettes/BIV TCL ("St-Genis-Laval Hôp. Sud",
# "Vieux Lyon Cat. St-Jean", "Eurexpo Entrée Princ.", "Meyzieu Z.i."…).
_ABBREVIATIONS = {
    "st": "saint",
    "ste": "sainte",
    "hop": "hopital",
    "cat": "cathedrale",
    "princ": "principale",
    "gde": "grande",
    "gd": "grand",
    "av": "avenue",
    "bd": "boulevard",
    "pl": "place",
    "rte": "route",
    "lyc": "lycee",
    "univ": "universite",
}


def _tokens(value: str | None) -> tuple[str, ...]:
    return tuple(_ABBREVIATIONS.get(t, t) for t in norm(value).split())


def fuzzy_match(a: str, b: str) -> bool:
    """Comparaison tolérante : accents, casse, abréviations, mots manquants.

    Les destinations affichées sont souvent abrégées : « St-Genis-Laval
    Hôp. Sud » doit correspondre à « Saint-Genis-Laval Hôpital Lyon Sud ».
    Après normalisation et expansion des abréviations, on accepte si une
    chaîne contient l'autre, ou si tous les mots de la plus courte
    apparaissent dans la plus longue.
    """
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    sa, sb = " ".join(ta), " ".join(tb)
    if sa in sb or sb in sa:
        return True
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return set(small) <= set(big)


def _parse_gtfs_time(value: str) -> int | None:
    """'25:04:00' -> secondes depuis minuit (peut dépasser 24 h)."""
    if not value:
        return None
    parts = value.strip().split(":")
    if len(parts) != 3:
        return None
    try:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    except ValueError:
        return None


def _parse_gtfs_date(value: str | None) -> date:
    try:
        return datetime.strptime((value or "").strip(), "%Y%m%d").date()
    except ValueError:
        return date.min


class TCLGtfsSchedule:
    """Index GTFS partagé entre toutes les entrées de configuration."""

    def __init__(
        self,
        hass: HomeAssistant,
        session: aiohttp.ClientSession,
        auth: aiohttp.BasicAuth,
    ) -> None:
        self._hass = hass
        self._session = session
        self._auth = auth
        self._path = hass.config.path("tcl_gtfs.zip")
        self._lock = asyncio.Lock()
        self._loading = False
        self._last_error: str | None = None
        self._last_error_ts: float = 0.0
        self._last_built_ts: float = 0.0
        self._interests: set[tuple[str, str]] = set()
        self._built_for: set[tuple[str, str]] = set()
        # (station_norm, line_norm) -> [(secondes, service_id, destination)]
        self._index: dict[tuple[str, str], list[tuple[int, str, str]]] = {}
        # service_id -> (jours actifs 0-6, début, fin, ajouts, retraits)
        self._services: dict[
            str, tuple[set[int], date, date, set[date], set[date]]
        ] = {}

    def update_auth(self, auth: aiohttp.BasicAuth) -> None:
        """Met à jour les identifiants (ex. après ré-authentification)."""
        self._auth = auth
        # Réinitialise un éventuel cooldown d'erreur lié à l'ancien mot de passe
        self._last_error_ts = 0.0

    def register(self, station: str, line: str, prewarm: bool = False) -> None:
        """Déclare un couple (station, ligne) à inclure dans l'index GTFS."""
        key = (norm(station), norm(line))
        added = key not in self._interests
        self._interests.add(key)
        if prewarm and (added or not self.ready):
            self._schedule_load(debounce=PREWARM_DEBOUNCE_SECONDS)

    @property
    def zip_path(self) -> str:
        """Chemin absolu de l'archive GTFS locale."""
        return self._path

    async def async_ensure_downloaded(self) -> str | None:
        """Garantit la présence d'un fichier GTFS à jour (sans bloquer en cas d'erreur)."""
        age = (
            time.time() - os.path.getmtime(self._path)
            if os.path.exists(self._path)
            else None
        )
        if age is not None and age <= MAX_AGE_SECONDS:
            return self._path
        if (
            self._last_error_ts
            and time.monotonic() - self._last_error_ts < FAILURE_COOLDOWN_SECONDS
        ):
            return self._path if os.path.exists(self._path) else None
        async with self._lock:
            age = (
                time.time() - os.path.getmtime(self._path)
                if os.path.exists(self._path)
                else None
            )
            if age is None or age > MAX_AGE_SECONDS:
                try:
                    await self._async_download()
                    self._last_error = None
                    self._last_error_ts = 0.0
                except Exception as err:  # noqa: BLE001
                    self._last_error = str(err)
                    self._last_error_ts = time.monotonic()
                    _LOGGER.warning("Téléchargement GTFS impossible : %s", err)
                    return self._path if os.path.exists(self._path) else None
        return self._path

    @property
    def ready(self) -> bool:
        return bool(self._built_for) and self._built_for >= self._interests

    @property
    def status(self) -> dict:
        """État synthétique pour les diagnostics Home Assistant."""
        file_exists = os.path.exists(self._path)
        file_size_mb = (
            round(os.path.getsize(self._path) / 1e6, 1) if file_exists else 0.0
        )
        return {
            "ready": self.ready,
            "loading": self._loading,
            "interests_count": len(self._interests),
            "indexed_pairs": len(self._index),
            "services_count": len(self._services),
            "zip_present": file_exists,
            "zip_size_mb": file_size_mb,
            "last_error": self._last_error,
        }

    def _schedule_load(self, debounce: float = 0.0) -> None:
        if self._loading or not self._interests:
            return
        if (
            self._last_error_ts
            and time.monotonic() - self._last_error_ts < FAILURE_COOLDOWN_SECONDS
        ):
            return
        self._loading = True
        self._hass.async_create_background_task(
            self._async_load(debounce=debounce), name="tcl_gtfs_load"
        )

    async def _async_load(self, debounce: float = 0.0) -> None:
        try:
            if debounce > 0:
                await asyncio.sleep(debounce)
            async with self._lock:
                # Re-vérifier sous le verrou au cas où un chargement précédent
                # aurait déjà couvert tous les intérêts courants.
                if self.ready:
                    return
                age = (
                    time.time() - os.path.getmtime(self._path)
                    if os.path.exists(self._path)
                    else None
                )
                if age is None or age > MAX_AGE_SECONDS:
                    await self._async_download()
                # Snapshot des intérêts au moment de la construction
                target_interests = set(self._interests)
                index, services = await self._hass.async_add_executor_job(
                    self._build_index, target_interests
                )
                self._index = index
                self._services = services
                self._built_for = target_interests
                self._last_error = None
                self._last_error_ts = 0.0
                self._last_built_ts = time.monotonic()
                _LOGGER.info(
                    "Index GTFS construit : %d couples station/ligne, "
                    "%d services",
                    len(self._index),
                    len(self._services),
                )
        except Exception as err:  # noqa: BLE001 - ne jamais casser le temps réel
            self._last_error = str(err)
            self._last_error_ts = time.monotonic()
            _LOGGER.warning("Chargement GTFS impossible : %s", err)
        finally:
            self._loading = False
            # Si de nouvelles entrées se sont enregistrées pendant la construction,
            # lancer une passe complémentaire (hors erreur).
            if self._last_error is None and not self.ready and self._interests:
                self._schedule_load(debounce=1.0)

    async def _async_download(self) -> None:
        """Télécharge GTFS_TCL.ZIP en streaming vers un fichier temporaire atomique."""
        _LOGGER.info("Téléchargement du GTFS TCL (hebdomadaire)…")
        tmp_path = f"{self._path}.tmp"
        total_bytes = 0
        try:
            async with self._session.get(
                GTFS_URL, auth=self._auth, timeout=DOWNLOAD_TIMEOUT
            ) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"GTFS HTTP {resp.status}")

                def _open_tmp():
                    return open(tmp_path, "wb")

                f = await self._hass.async_add_executor_job(_open_tmp)
                try:
                    header_checked = False
                    async for chunk in resp.content.iter_chunked(
                        DOWNLOAD_CHUNK_SIZE
                    ):
                        if not chunk:
                            continue
                        if not header_checked:
                            header_checked = True
                            if not chunk[:2] == b"PK":
                                raise RuntimeError(
                                    "GTFS reçu invalide (pas un zip)"
                                )
                        await self._hass.async_add_executor_job(f.write, chunk)
                        total_bytes += len(chunk)
                finally:
                    await self._hass.async_add_executor_job(f.close)

            def _validate_and_replace() -> None:
                with zipfile.ZipFile(tmp_path) as zf:
                    names = set(zf.namelist())
                    required = {"routes.txt", "trips.txt", "stops.txt", "stop_times.txt"}
                    missing = required - names
                    if missing:
                        raise RuntimeError(
                            f"Archive GTFS incomplète (manque {sorted(missing)})"
                        )
                os.replace(tmp_path, self._path)

            await self._hass.async_add_executor_job(_validate_and_replace)
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise

        _LOGGER.info("GTFS TCL téléchargé : %.1f Mo", total_bytes / 1e6)

    # ------------------------------------------------------------------
    # Construction de l'index (exécutée dans l'executor)
    # ------------------------------------------------------------------
    def _build_index(
        self, interests: set[tuple[str, str]]
    ) -> tuple[
        dict[tuple[str, str], list[tuple[int, str, str]]],
        dict[str, tuple[set[int], date, date, set[date], set[date]]],
    ]:
        wanted_lines = {line for _, line in interests}
        wanted_stations = {station for station, _ in interests}
        index: dict[tuple[str, str], list[tuple[int, str, str]]] = {}
        services: dict[
            str, tuple[set[int], date, date, set[date], set[date]]
        ] = {}

        with zipfile.ZipFile(self._path) as z:

            def dict_reader(name: str):
                return csv.DictReader(
                    io.TextIOWrapper(z.open(name), encoding="utf-8-sig")
                )

            # 1. Routes retenues
            route_to_line: dict[str, str] = {}
            for row in dict_reader("routes.txt"):
                # route_id peut différer du nom commercial (RX/"Rhônexpress")
                candidates = {
                    norm(row.get("route_short_name")),
                    norm(row.get("route_id")),
                }
                matched = candidates & wanted_lines
                if matched:
                    route_to_line[row["route_id"]] = matched.pop()

            if not route_to_line:
                return index, services

            # 2. Courses (trips) des lignes retenues
            trips: dict[str, tuple[str, str, str]] = {}
            used_services: set[str] = set()
            for row in dict_reader("trips.txt"):
                line = route_to_line.get(row.get("route_id", ""))
                if line:
                    service_id = row.get("service_id", "")
                    trips[row["trip_id"]] = (
                        line,
                        service_id,
                        row.get("trip_headsign", "") or "",
                    )
                    if service_id:
                        used_services.add(service_id)

            if not trips:
                return index, services

            # 3. Arrêts correspondant aux stations demandées
            # Correspondance exacte privilégiée ; repli sur inclusion/fuzzy si
            # une station n'a aucune correspondance exacte.
            exact_stops: dict[str, set[str]] = {s: set() for s in wanted_stations}
            fuzzy_stops: dict[str, set[str]] = {s: set() for s in wanted_stations}
            for row in dict_reader("stops.txt"):
                stop_id = row.get("stop_id")
                if not stop_id:
                    continue
                name = norm(row.get("stop_name"))
                if not name:
                    continue
                if name in exact_stops:
                    exact_stops[name].add(stop_id)
                else:
                    for station in wanted_stations:
                        if station in name or name in station:
                            fuzzy_stops[station].add(stop_id)

            stop_to_stations: dict[str, list[str]] = {}
            for station in wanted_stations:
                matched_ids = exact_stops[station] or fuzzy_stops[station]
                for stop_id in matched_ids:
                    stop_to_stations.setdefault(stop_id, []).append(station)

            if not stop_to_stations:
                return index, services

            # 4. stop_times.txt : lecteur CSV indexé (bien plus rapide que
            # DictReader sur des millions de lignes)
            with io.TextIOWrapper(
                z.open("stop_times.txt"), encoding="utf-8-sig", newline=""
            ) as st_file:
                raw_reader = csv.reader(st_file)
                header = next(raw_reader, None)
                if header:
                    col = {name.strip(): idx for idx, name in enumerate(header)}
                    i_trip = col.get("trip_id")
                    i_stop = col.get("stop_id")
                    i_dep = col.get("departure_time")
                    i_arr = col.get("arrival_time")
                    if i_trip is not None and i_stop is not None:
                        min_len = max(
                            idx
                            for idx in (i_trip, i_stop, i_dep, i_arr)
                            if idx is not None
                        ) + 1
                        for row in raw_reader:
                            if len(row) < min_len:
                                continue
                            stations = stop_to_stations.get(row[i_stop])
                            if stations is None:
                                continue
                            trip = trips.get(row[i_trip])
                            if trip is None:
                                continue
                            time_str = (
                                (row[i_dep] if i_dep is not None else "")
                                or (row[i_arr] if i_arr is not None else "")
                            )
                            secs = _parse_gtfs_time(time_str)
                            if secs is None:
                                continue
                            line, service_id, headsign = trip
                            for station in stations:
                                if (station, line) in interests:
                                    index.setdefault((station, line), []).append(
                                        (secs, service_id, headsign)
                                    )

            # 5. Calendriers (uniquement les services utilisés)
            weekdays = (
                "monday",
                "tuesday",
                "wednesday",
                "thursday",
                "friday",
                "saturday",
                "sunday",
            )
            try:
                for row in dict_reader("calendar.txt"):
                    sid = row.get("service_id", "")
                    if sid not in used_services:
                        continue
                    days = {i for i, day in enumerate(weekdays) if row.get(day) == "1"}
                    services[sid] = (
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
                    if sid not in used_services:
                        continue
                    if sid not in services:
                        services[sid] = (set(), date.min, date.max, set(), set())
                    day = _parse_gtfs_date(row.get("date"))
                    if row.get("exception_type") == "1":
                        services[sid][3].add(day)
                    else:
                        services[sid][4].add(day)
            except KeyError:
                pass

        for entries in index.values():
            entries.sort()
        return index, services

    def _service_active(self, service_id: str, day: date) -> bool:
        service = self._services.get(service_id)
        if service is None:
            return False
        days, start, end, added, removed = service
        if day in removed:
            return False
        if day in added:
            return True
        return start <= day <= end and day.weekday() in days

    # ------------------------------------------------------------------
    # Requête
    # ------------------------------------------------------------------
    async def async_get_departures(
        self,
        station: str,
        line_code: str,
        direction: str | None = None,
        count: int = 6,
    ) -> list[dict]:
        """Prochains départs théoriques (liste vide tant que l'index charge)."""
        self.register(station, line_code)
        if not self.ready:
            self._schedule_load()
            return []

        entries = self._index.get((norm(station), norm(line_code)), [])
        if not entries:
            return []

        now = dt_util.now(TZ_LYON)
        horizon = now + timedelta(hours=36)
        results: list[dict] = []

        for offset in (-1, 0, 1):
            day = (now + timedelta(days=offset)).date()
            base = datetime(day.year, day.month, day.day, tzinfo=TZ_LYON)
            for secs, service_id, headsign in entries:
                if offset == -1 and secs < 86400:
                    continue  # seuls les horaires >24h débordent sur aujourd'hui
                dep_dt = base + timedelta(seconds=secs)
                if dep_dt <= now or dep_dt > horizon:
                    continue
                if direction and not fuzzy_match(direction, headsign):
                    continue
                if not self._service_active(service_id, day):
                    continue
                delai = int((dep_dt - now).total_seconds() // 60)
                results.append(
                    {
                        "ligne": line_code,
                        "destination": headsign,
                        "delai": delai,
                        "delai_texte": dep_dt.strftime("%H:%M"),
                        "heure": dep_dt.isoformat(),
                        "heure_theorique": dep_dt.isoformat(),
                        "retard": None,
                        "annule": False,
                        "temps_reel": False,
                        "source": "gtfs",
                        "course": None,
                    }
                )

        results.sort(key=lambda d: (d["delai"], d["heure"]))
        return results[:count]

    def directions_for(self, station: str, line_code: str) -> list[str]:
        """Destinations connues du GTFS pour ce couple station/ligne."""
        entries = self._index.get((norm(station), norm(line_code)), [])
        seen: dict[str, None] = {}
        for _, _, headsign in entries:
            if headsign:
                seen.setdefault(headsign, None)
        return list(seen)
