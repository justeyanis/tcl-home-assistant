"""Diagnostics Home Assistant pour l'intégration TCL Lyon."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_PASSWORD, CONF_USERNAME
from .coordinator import TCLCoordinator, TCLRouteCoordinator

TO_REDACT = {CONF_USERNAME, CONF_PASSWORD}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Retourne les données de diagnostic (identifiants masqués)."""
    coordinator = getattr(entry, "runtime_data", None)
    data: dict[str, Any] = {
        "entry": {
            "title": entry.title,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
    }
    if isinstance(coordinator, TCLRouteCoordinator):
        snap = coordinator.data or {}
        data["coordinator"] = {
            "type": "route",
            "last_update_success": coordinator.last_update_success,
            "origin": coordinator.origin,
            "destination": coordinator.destination,
            "walk_origin": coordinator.walk_origin,
            "walk_destination": coordinator.walk_destination,
            "max_transfers": coordinator.max_transfers,
            "itineraries_count": len(snap.get("itineraires", [])),
            "scenarios_count": len(snap.get("scenarios", [])),
            "alerts_count": len(coordinator.alerts),
            "itineraires": snap.get("itineraires", []),
            "alerts": coordinator.alerts,
        }
        data["router"] = coordinator.router.status
        data["client"] = coordinator.client.diagnostic_summary()
    elif isinstance(coordinator, TCLCoordinator):
        data["coordinator"] = {
            "type": "stop",
            "last_update_success": coordinator.last_update_success,
            "update_interval_s": (
                coordinator.update_interval.total_seconds()
                if coordinator.update_interval
                else None
            ),
            "departure_count": coordinator.departure_count,
            "walk_time": coordinator.walk_time,
            "use_siri": coordinator.use_siri,
            "use_alerts": coordinator.use_alerts,
            "siri_status": coordinator.siri_status,
            "departures_count": len(coordinator.data or []),
            "departures": coordinator.data or [],
            "alerts_count": len(coordinator.alerts),
            "alerts": coordinator.alerts,
        }
        data["client"] = coordinator.client.diagnostic_summary()
        if coordinator.gtfs is not None:
            data["gtfs"] = coordinator.gtfs.status
    return data
