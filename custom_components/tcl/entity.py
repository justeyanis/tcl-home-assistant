"""Entités de base TCL : appareils communs (arrêt BIV ou itinéraire A → B)."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_DESTINATION,
    CONF_DIRECTION,
    CONF_LINE,
    CONF_LINE_NAME,
    CONF_ORIGIN,
    CONF_ROUTE_NAME,
    CONF_STATION,
    DOMAIN,
)
from .coordinator import TCLCoordinator, TCLRouteCoordinator


class TCLEntity(CoordinatorEntity[TCLCoordinator]):
    """Entité rattachée à l'appareil « TCL <ligne> <station> → <direction> »."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: TCLCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry
        line = entry.data[CONF_LINE]
        direction = entry.data.get(CONF_DIRECTION)
        # La ligne fait partie du nom : une même station peut être desservie
        # par plusieurs lignes configurées séparément (ex. Debourg : B et T1).
        device_name = f"TCL {line} {entry.data[CONF_STATION]}"
        if direction:
            device_name += f" → {direction}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=device_name,
            manufacturer="SYTRAL / TCL",
            model=entry.data.get(CONF_LINE_NAME) or f"Ligne {line}",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def active_departures(self) -> list[dict]:
        """Départs non supprimés (les suppressions restent dans l'attribut)."""
        return [d for d in (self.coordinator.data or []) if not d.get("annule")]

    @property
    def next_catchable_departure(self) -> dict | None:
        """Premier départ actif accessible compte tenu du temps de marche."""
        walk = self.coordinator.walk_time
        for dep in self.active_departures:
            if dep["delai"] >= walk:
                return dep
        return None


class TCLRouteEntity(CoordinatorEntity[TCLRouteCoordinator]):
    """Entité rattachée à l'appareil « TCL Trajet <Nom> »."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: TCLRouteCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._entry = entry
        origin = entry.data[CONF_ORIGIN]
        dest = entry.data[CONF_DESTINATION]
        label = entry.data.get(CONF_ROUTE_NAME) or f"{origin} → {dest}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=f"TCL Trajet {label}",
            manufacturer="SYTRAL / TCL",
            model=f"{origin} → {dest}",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def primary_journey(self) -> dict | None:
        data = self.coordinator.data or {}
        journeys = data.get("itineraires") or []
        return journeys[0] if journeys else None
