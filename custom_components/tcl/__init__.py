"""Intégration TCL (Transports en Commun Lyonnais) pour Home Assistant.

Données temps réel (tclpassagearret + SIRI Lite), alertes trafic, horaires
théoriques GTFS et calculateur d'itinéraire local (RAPTOR) :
data.grandlyon.com (compte gratuit requis). Sert et enregistre aussi les
cartes Lovelace `tcl-biv-card` et `tcl-route-card` automatiquement.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from pathlib import Path

import aiohttp
import voluptuous as vol

from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID, Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from .api import TCLApiClient
from .const import (
    CONF_PASSWORD,
    CONF_USERNAME,
    DEFAULT_MAX_TRANSFERS,
    DOMAIN,
    MAX_TRANSFERS_LIMIT,
    MAX_WALK_TIME,
    SERVICE_PLAN_ROUTE,
    SERVICE_REFRESH,
    is_route_entry,
)
from .coordinator import TCLCoordinator, TCLRouteCoordinator
from .gtfs import TCLGtfsSchedule, TZ_LYON
from .router import TCLTransitRouter

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR]
CARD_URL_BASE = "/tcl-biv-card"
CARD_FILENAMES = ("tcl-biv-card.js", "tcl-route-card.js")

TCLConfigEntry = ConfigEntry

# Configuration uniquement via l'interface (pas de YAML)
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

REFRESH_SERVICE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTITY_ID): cv.entity_ids,
    }
)

PLAN_ROUTE_SERVICE_SCHEMA = vol.Schema(
    {
        vol.Required("origin"): cv.string,
        vol.Required("destination"): cv.string,
        vol.Optional("depart_in_minutes", default=0): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=720)
        ),
        vol.Optional("depart_at"): cv.string,
        vol.Optional("walk_origin", default=0): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=MAX_WALK_TIME)
        ),
        vol.Optional("walk_destination", default=0): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=MAX_WALK_TIME)
        ),
        vol.Optional("max_transfers", default=DEFAULT_MAX_TRANSFERS): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=MAX_TRANSFERS_LIMIT)
        ),
        vol.Optional("count", default=3): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=6)
        ),
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Sert les cartes Lovelace, les enregistre et expose les services TCL."""
    integration = await async_get_integration(hass, DOMAIN)

    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                CARD_URL_BASE,
                str(Path(__file__).parent / "www"),
                # Pas de cache long : si l'URL versionnée n'a pas pu être
                # mise à jour, le navigateur doit quand même recharger la carte.
                cache_headers=False,
            )
        ]
    )

    for filename in CARD_FILENAMES:
        card_url = f"{CARD_URL_BASE}/{filename}?v={integration.version}"
        try:
            await _async_register_lovelace_resource(hass, filename, card_url)
        except Exception as err:  # noqa: BLE001 - la carte ne doit pas bloquer le reste
            _LOGGER.warning(
                "Impossible d'enregistrer la ressource Lovelace %s : %s "
                "(ajoutez-la manuellement dans Paramètres → Tableaux de bord "
                "→ Ressources)",
                card_url,
                err,
            )

    _register_services(hass)
    return True


def _parse_depart_dt(depart_in_minutes: int, depart_at: str | None):
    now = dt_util.now(TZ_LYON)
    if depart_at:
        text = depart_at.strip()
        parts = text.split(":")
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            h, m = int(parts[0]), int(parts[1])
            if 0 <= h <= 23 and 0 <= m <= 59:
                candidate = now.replace(hour=h, minute=m, second=0, microsecond=0)
                if candidate < now - timedelta(minutes=2):
                    candidate += timedelta(days=1)
                return candidate
    return now + timedelta(minutes=max(0, depart_in_minutes))


def _register_services(hass: HomeAssistant) -> None:
    """Enregistre les services tcl.refresh et tcl.plan_route (idempotent)."""
    if not hass.services.has_service(DOMAIN, SERVICE_REFRESH):

        async def _async_handle_refresh(call: ServiceCall) -> None:
            entity_ids: list[str] | None = call.data.get(ATTR_ENTITY_ID)
            coordinators: list[TCLCoordinator | TCLRouteCoordinator] = []

            if entity_ids:
                registry = er.async_get(hass)
                entry_ids = {
                    reg.config_entry_id
                    for eid in entity_ids
                    if (reg := registry.async_get(eid)) is not None
                    and reg.config_entry_id is not None
                }
                for entry_id in entry_ids:
                    entry = hass.config_entries.async_get_entry(entry_id)
                    coord = getattr(entry, "runtime_data", None) if entry else None
                    if isinstance(coord, (TCLCoordinator, TCLRouteCoordinator)):
                        coordinators.append(coord)
            else:
                for entry in hass.config_entries.async_entries(DOMAIN):
                    coord = getattr(entry, "runtime_data", None)
                    if isinstance(coord, (TCLCoordinator, TCLRouteCoordinator)):
                        coordinators.append(coord)

            if not coordinators:
                return

            for client in {c.client for c in coordinators}:
                client.invalidate_caches()
            await asyncio.gather(
                *(c.async_request_refresh() for c in coordinators),
                return_exceptions=True,
            )

        hass.services.async_register(
            DOMAIN,
            SERVICE_REFRESH,
            _async_handle_refresh,
            schema=REFRESH_SERVICE_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_PLAN_ROUTE):

        async def _async_handle_plan_route(call: ServiceCall) -> ServiceResponse:
            domain_data = hass.data.get(DOMAIN) or {}
            router: TCLTransitRouter | None = domain_data.get("router")
            if router is None:
                return {
                    "ready": False,
                    "error": "Aucune entrée TCL configurée",
                    "itineraires": [],
                }

            origin = call.data["origin"]
            destination = call.data["destination"]
            depart_dt = _parse_depart_dt(
                call.data.get("depart_in_minutes", 0),
                call.data.get("depart_at"),
            )
            journeys = await router.async_plan_route(
                origin,
                destination,
                depart_dt=depart_dt,
                walk_origin_min=call.data.get("walk_origin", 0),
                walk_dest_min=call.data.get("walk_destination", 0),
                max_transfers=call.data.get("max_transfers", DEFAULT_MAX_TRANSFERS),
                count=call.data.get("count", 3),
            )
            return {
                "ready": router.status["ready"],
                "origin": origin,
                "destination": destination,
                "depart_demande": depart_dt.isoformat(),
                "itineraires": journeys,
            }

        hass.services.async_register(
            DOMAIN,
            SERVICE_PLAN_ROUTE,
            _async_handle_plan_route,
            schema=PLAN_ROUTE_SERVICE_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )


async def _async_register_lovelace_resource(
    hass: HomeAssistant, filename: str, url: str
) -> None:
    """Ajoute (ou met à jour) la ressource module d'une carte Lovelace."""
    lovelace = hass.data.get("lovelace")
    if lovelace is None:
        _LOGGER.debug("Lovelace pas encore initialisé : ressource non gérée")
        return

    def _attr(obj: object, name: str):
        if isinstance(obj, dict):
            return obj.get(name)
        return getattr(obj, name, None)

    # `resource_mode` depuis HA 2025 (l'ancien attribut `mode` a disparu)
    mode = _attr(lovelace, "resource_mode") or _attr(lovelace, "mode")
    if mode != "storage":
        _LOGGER.debug("Lovelace en mode YAML : ressource %s non gérée", url)
        return

    resources = _attr(lovelace, "resources")
    if resources is None:
        return
    if not resources.loaded:
        await resources.async_load()
        resources.loaded = True

    base = f"{CARD_URL_BASE}/{filename}"
    stem = filename.removesuffix(".js")
    found = False
    for item in list(resources.async_items()):
        item_url = item.get("url") or ""
        if base in item_url:
            found = True
            if item_url != url:
                await resources.async_update_item(item["id"], {"url": url})
                _LOGGER.info("Ressource Lovelace mise à jour : %s", url)
        elif stem in item_url:
            # Ancienne copie manuelle (ex. /local/tcl-biv-card.js) : supprimée
            await resources.async_delete_item(item["id"])
            _LOGGER.warning(
                "Ancienne ressource de carte supprimée : %s (remplacée par %s)",
                item_url,
                url,
            )

    if not found:
        await resources.async_create_item({"res_type": "module", "url": url})
        _LOGGER.info("Ressource Lovelace enregistrée : %s", url)


async def async_setup_entry(hass: HomeAssistant, entry: TCLConfigEntry) -> bool:
    """Initialise une entrée de configuration TCL (arrêt BIV ou itinéraire)."""
    session = async_get_clientsession(hass)
    domain_data = hass.data.setdefault(DOMAIN, {})
    _register_services(hass)

    # Un client par compte, partagé entre les entrées : ses caches (arrêts,
    # alertes, flux SIRI par ligne) évitent les requêtes en double.
    clients: dict = domain_data.setdefault("clients", {})
    client_refs: dict[tuple[str, str], set[str]] = domain_data.setdefault(
        "client_refs", {}
    )
    credentials = (entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD])
    client = clients.get(credentials)
    if client is None:
        client = clients[credentials] = TCLApiClient(session, *credentials)
    client_refs.setdefault(credentials, set()).add(entry.entry_id)

    # Instance GTFS + routeur RAPTOR partagés entre toutes les entrées
    auth = aiohttp.BasicAuth(
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        encoding="utf-8",
    )
    if "gtfs" not in domain_data:
        domain_data["gtfs"] = TCLGtfsSchedule(hass, session, auth)
    else:
        domain_data["gtfs"].update_auth(auth)

    if "router" not in domain_data:
        domain_data["router"] = TCLTransitRouter(hass, domain_data["gtfs"])

    if is_route_entry(entry):
        coordinator: TCLCoordinator | TCLRouteCoordinator = TCLRouteCoordinator(
            hass, entry, client, domain_data["router"]
        )
    else:
        coordinator = TCLCoordinator(hass, entry, client, domain_data["gtfs"])

    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: TCLConfigEntry) -> None:
    """Recharge l'entrée quand les options changent."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: TCLConfigEntry) -> bool:
    """Décharge une entrée de configuration et nettoie les références client."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        domain_data = hass.data.get(DOMAIN)
        if isinstance(domain_data, dict):
            credentials = (entry.data.get(CONF_USERNAME), entry.data.get(CONF_PASSWORD))
            refs: dict = domain_data.get("client_refs", {})
            entry_ids = refs.get(credentials)
            if entry_ids is not None:
                entry_ids.discard(entry.entry_id)
                if not entry_ids:
                    refs.pop(credentials, None)
                    domain_data.get("clients", {}).pop(credentials, None)
    return unloaded
