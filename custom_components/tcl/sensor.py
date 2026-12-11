"""Sensors TCL : départs BIV (#0, #1…) et calculateur d'itinéraire A → B."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import TCLConfigEntry
from .const import (
    ATTR_ALERTS,
    ATTR_DEPARTURES,
    ATTR_DIRECTION,
    ATTR_LEAVE_IN,
    ATTR_LINE,
    ATTR_LINE_COLOR,
    ATTR_LINE_NAME,
    ATTR_MODE,
    ATTR_STATION,
    ATTR_TCL_BIV,
    ATTR_TCL_ROUTE,
    ATTR_WALK_TIME,
    CONF_DESTINATION,
    CONF_DIRECTION,
    CONF_LINE,
    CONF_LINE_COLOR,
    CONF_LINE_NAME,
    CONF_MODE,
    CONF_ORIGIN,
    CONF_ROUTE_NAME,
    CONF_STATION,
    MAX_DEPARTURES_ATTR,
    get_departure_count,
    get_walk_time,
    is_route_entry,
)
from .coordinator import TCLCoordinator, TCLRouteCoordinator
from .entity import TCLEntity, TCLRouteEntity

MODE_ICONS = {
    "bus": "mdi:bus",
    "tram": "mdi:tram",
    "funiculaire": "mdi:gondola",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TCLConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Crée les sensors pour un arrêt BIV ou un itinéraire A → B."""
    if is_route_entry(entry):
        route_coord: TCLRouteCoordinator = entry.runtime_data
        async_add_entities(
            [
                TCLRouteArrivalSensor(route_coord, entry),
                TCLRouteDurationSensor(route_coord, entry),
                TCLRouteLeaveSensor(route_coord, entry),
            ]
        )
        return

    coordinator: TCLCoordinator = entry.runtime_data
    count = get_departure_count(entry)
    walk_time = get_walk_time(entry)

    # Purge les entités excédentaires si le nombre a été réduit ou si
    # le temps de marche a été désactivé.
    registry = er.async_get(hass)
    prefix = f"{entry.entry_id}_departure_"
    leave_uid = f"{entry.entry_id}_leave_time"
    for reg_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if reg_entry.unique_id == leave_uid and walk_time <= 0:
            registry.async_remove(reg_entry.entity_id)
            continue
        if not reg_entry.unique_id.startswith(prefix):
            continue
        suffix = reg_entry.unique_id.removeprefix(prefix)
        if suffix.isdigit() and int(suffix) > count:
            registry.async_remove(reg_entry.entity_id)

    entities: list[SensorEntity] = [
        TCLDepartureSensor(coordinator, entry, rank) for rank in range(1, count + 1)
    ]
    entities.append(TCLNextDepartureTimeSensor(coordinator, entry))
    if walk_time > 0:
        entities.append(TCLLeaveTimeSensor(coordinator, entry))
    async_add_entities(entities)


# ---------------------------------------------------------------------------
# Sensors arrêt (BIV)
# ---------------------------------------------------------------------------
class TCLDepartureSensor(TCLEntity, SensorEntity):
    """Départ de rang N. Nommé '#0' pour le prochain, '#1' pour le suivant…"""

    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_suggested_display_precision = 0

    def __init__(
        self, coordinator: TCLCoordinator, entry: TCLConfigEntry, rank: int
    ) -> None:
        super().__init__(coordinator, entry)
        self._rank = rank
        self._attr_unique_id = f"{entry.entry_id}_departure_{rank}"
        self._attr_name = f"#{rank - 1}"
        self._attr_icon = MODE_ICONS.get(
            entry.data.get(CONF_MODE, ""), "mdi:subway-variant"
        )

    @property
    def _departure(self) -> dict | None:
        data = self.active_departures
        if len(data) >= self._rank:
            return data[self._rank - 1]
        return None

    @property
    def native_value(self) -> int | None:
        dep = self._departure
        return dep["delai"] if dep else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        entry = self._entry
        walk_time = self.coordinator.walk_time
        attrs: dict[str, Any] = {
            ATTR_STATION: entry.data[CONF_STATION],
            ATTR_LINE: entry.data[CONF_LINE],
            ATTR_LINE_NAME: entry.data.get(CONF_LINE_NAME),
            ATTR_LINE_COLOR: entry.data.get(CONF_LINE_COLOR),
            ATTR_MODE: entry.data.get(CONF_MODE),
            ATTR_DIRECTION: entry.data.get(CONF_DIRECTION),
            "rang": self._rank - 1,
        }
        dep = self._departure
        if dep:
            attrs.update(
                {
                    "destination": dep["destination"],
                    "delai_texte": dep["delai_texte"],
                    "heure": dep["heure"],
                    "heure_theorique": dep.get("heure_theorique"),
                    "retard": dep.get("retard"),
                    "temps_reel": dep["temps_reel"],
                    "source": dep.get("source"),
                }
            )
            if walk_time > 0:
                attrs["accessible"] = dep["delai"] >= walk_time
        if self._rank == 1:
            # Marqueur pour l'auto-découverte par la carte tcl-biv-card
            attrs[ATTR_TCL_BIV] = True
            attrs[ATTR_DEPARTURES] = [
                {k: v for k, v in d.items() if k != "course"}
                for d in (self.coordinator.data or [])[:MAX_DEPARTURES_ATTR]
            ]
            attrs[ATTR_ALERTS] = self.coordinator.alerts
            attrs["temps_reel_siri"] = self.coordinator.siri_status
            if walk_time > 0:
                attrs[ATTR_WALK_TIME] = walk_time
                catchable = self.next_catchable_departure
                attrs[ATTR_LEAVE_IN] = (
                    max(0, catchable["delai"] - walk_time)
                    if catchable is not None
                    else None
                )
        return attrs


class TCLNextDepartureTimeSensor(TCLEntity, SensorEntity):
    """Heure du prochain départ (horodatage) : pratique pour les automatisations."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "next_departure"
    _attr_icon = "mdi:clock-outline"

    def __init__(self, coordinator: TCLCoordinator, entry: TCLConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_next_time"

    @property
    def native_value(self) -> datetime | None:
        for dep in self.active_departures:
            if dep.get("heure"):
                try:
                    return datetime.fromisoformat(dep["heure"])
                except ValueError:
                    continue
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        dep = next(iter(self.active_departures), None)
        if not dep:
            return {}
        return {
            "destination": dep["destination"],
            "retard": dep.get("retard"),
            "temps_reel": dep["temps_reel"],
        }


class TCLLeaveTimeSensor(TCLEntity, SensorEntity):
    """Heure à laquelle partir de chez soi pour attraper le prochain passage."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "leave_time"
    _attr_icon = "mdi:walk"

    def __init__(self, coordinator: TCLCoordinator, entry: TCLConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_leave_time"

    @property
    def native_value(self) -> datetime | None:
        dep = self.next_catchable_departure
        if not dep or not dep.get("heure"):
            return None
        try:
            dep_dt = datetime.fromisoformat(dep["heure"])
        except ValueError:
            return None
        return dep_dt - timedelta(minutes=self.coordinator.walk_time)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        walk_time = self.coordinator.walk_time
        dep = self.next_catchable_departure
        if not dep:
            return {ATTR_WALK_TIME: walk_time, ATTR_LEAVE_IN: None}
        return {
            ATTR_WALK_TIME: walk_time,
            ATTR_LEAVE_IN: max(0, dep["delai"] - walk_time),
            "heure_depart": dep.get("heure"),
            "destination": dep["destination"],
            "retard": dep.get("retard"),
            "temps_reel": dep["temps_reel"],
        }


# ---------------------------------------------------------------------------
# Sensors itinéraire (A → B)
# ---------------------------------------------------------------------------
class TCLRouteArrivalSensor(TCLRouteEntity, SensorEntity):
    """Heure d'arrivée estimée si l'on part maintenant (porte les scénarios +X min)."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "route_arrival"
    _attr_icon = "mdi:flag-checkered"

    def __init__(
        self, coordinator: TCLRouteCoordinator, entry: TCLConfigEntry
    ) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_route_arrival"

    @property
    def native_value(self) -> datetime | None:
        j = self.primary_journey
        if not j or not j.get("arrivee"):
            return None
        try:
            return datetime.fromisoformat(j["arrivee"])
        except ValueError:
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        entry = self._entry
        j = self.primary_journey
        return {
            ATTR_TCL_ROUTE: True,
            "nom": entry.data.get(CONF_ROUTE_NAME)
            or f"{entry.data[CONF_ORIGIN]} → {entry.data[CONF_DESTINATION]}",
            "depart": data.get("origine_resolue") or entry.data[CONF_ORIGIN],
            "arrivee_station": data.get("destination_resolue")
            or entry.data[CONF_DESTINATION],
            "marche_depart": self.coordinator.walk_origin,
            "marche_arrivee": self.coordinator.walk_destination,
            "correspondances_max": self.coordinator.max_transfers,
            "duree_min": j.get("duree_min") if j else None,
            "trajet_min": j.get("trajet_min") if j else None,
            "attente_min": j.get("attente_min") if j else None,
            "correspondances": j.get("correspondances") if j else None,
            "lignes": j.get("lignes") if j else [],
            "depart_conseille": j.get("depart_conseille") if j else None,
            "temps_reel": j.get("temps_reel", False) if j else False,
            "retard": j.get("retard") if j else None,
            "itineraires": data.get("itineraires", []),
            "prochain_direct": data.get("prochain_direct"),
            "scenarios": data.get("scenarios", []),
            ATTR_ALERTS: self.coordinator.alerts,
            "pret": data.get("ready", False),
            "erreur": data.get("error"),
        }


class TCLRouteDurationSensor(TCLRouteEntity, SensorEntity):
    """Durée totale porte-à-porte (en minutes) si l'on part maintenant."""

    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_suggested_display_precision = 0
    _attr_translation_key = "route_duration"
    _attr_icon = "mdi:map-clock-outline"

    def __init__(
        self, coordinator: TCLRouteCoordinator, entry: TCLConfigEntry
    ) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_route_duration"

    @property
    def native_value(self) -> int | None:
        j = self.primary_journey
        return j.get("duree_min") if j else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        j = self.primary_journey
        if not j:
            return {}
        return {
            "trajet_min": j.get("trajet_min"),
            "attente_min": j.get("attente_min"),
            "correspondances": j.get("correspondances"),
            "lignes": j.get("lignes", []),
            "arrivee": j.get("arrivee"),
            "temps_reel": j.get("temps_reel", False),
            "retard": j.get("retard"),
        }


class TCLRouteLeaveSensor(TCLRouteEntity, SensorEntity):
    """Heure conseillée de départ de chez soi pour le prochain itinéraire."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "leave_time"
    _attr_icon = "mdi:walk"

    def __init__(
        self, coordinator: TCLRouteCoordinator, entry: TCLConfigEntry
    ) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_route_leave"

    @property
    def native_value(self) -> datetime | None:
        j = self.primary_journey
        if not j or not j.get("depart_conseille"):
            return None
        try:
            return datetime.fromisoformat(j["depart_conseille"])
        except ValueError:
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        j = self.primary_journey
        if not j:
            return {}
        return {
            "attente_min": j.get("attente_min"),
            "arrivee": j.get("arrivee"),
            "duree_min": j.get("duree_min"),
            "lignes": j.get("lignes", []),
        }
