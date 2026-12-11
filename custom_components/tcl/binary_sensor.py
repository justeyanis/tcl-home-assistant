"""Capteur binaire « Perturbation » : alertes trafic (ligne BIV ou itinéraire)."""
from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import TCLConfigEntry
from .api import alert_level
from .const import ATTR_ALERTS, CONF_LINE, is_route_entry
from .coordinator import TCLCoordinator, TCLRouteCoordinator
from .entity import TCLEntity, TCLRouteEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TCLConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Crée (ou purge) le capteur de perturbation selon l'option alertes."""
    coordinator = entry.runtime_data
    if coordinator.use_alerts:
        if is_route_entry(entry):
            async_add_entities([TCLRouteDisruptionBinarySensor(coordinator, entry)])
        else:
            async_add_entities([TCLDisruptionBinarySensor(coordinator, entry)])
        return

    # Purge l'entité orpheline si les alertes viennent d'être désactivées
    registry = er.async_get(hass)
    target_uid = f"{entry.entry_id}_disruption"
    for reg_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if reg_entry.unique_id == target_uid:
            registry.async_remove(reg_entry.entity_id)


class TCLDisruptionBinarySensor(TCLEntity, BinarySensorEntity):
    """Allumé tant qu'une perturbation (hors simple information) est en cours.

    Les alertes de type « Information » (ex. ascenseur en travaux pendant
    des semaines) restent listées dans les attributs et sur la carte, mais
    n'allument pas le capteur.
    """

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "disruption"

    def __init__(self, coordinator: TCLCoordinator, entry: TCLConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_disruption"

    @property
    def is_on(self) -> bool:
        return any(alert_level(a) >= 1 for a in self.coordinator.alerts)

    @property
    def icon(self) -> str:
        return "mdi:alert" if self.is_on else "mdi:check-circle-outline"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        alerts = self.coordinator.alerts
        max_level = max((alert_level(a) for a in alerts), default=0)
        return {
            "ligne": self._entry.data[CONF_LINE],
            "nombre": len(alerts),
            "gravite": max_level,
            "titre": alerts[0]["titre"] if alerts else None,
            ATTR_ALERTS: alerts,
        }


class TCLRouteDisruptionBinarySensor(TCLRouteEntity, BinarySensorEntity):
    """Allumé si au moins une ligne empruntée par l'itinéraire est perturbée."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "disruption"

    def __init__(
        self, coordinator: TCLRouteCoordinator, entry: TCLConfigEntry
    ) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_disruption"

    @property
    def is_on(self) -> bool:
        return any(alert_level(a) >= 1 for a in self.coordinator.alerts)

    @property
    def icon(self) -> str:
        return "mdi:alert" if self.is_on else "mdi:check-circle-outline"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        alerts = self.coordinator.alerts
        max_level = max((alert_level(a) for a in alerts), default=0)
        j = self.primary_journey
        return {
            "lignes": j.get("lignes", []) if j else [],
            "nombre": len(alerts),
            "gravite": max_level,
            "titre": alerts[0]["titre"] if alerts else None,
            ATTR_ALERTS: alerts,
        }
