"""Config flow TCL : arrêt BIV (mode → ligne → station → direction) OU itinéraire A → B.

Supporte également :
  - réutilisation transparente du client en cache lors de l'ajout d'une entrée ;
  - ré-authentification (reauth) avec mise à jour de toutes les entrées du compte ;
  - reconfiguration (reconfigure) de l'arrêt, de l'itinéraire ou des identifiants ;
  - options dédiées selon le type d'entrée (arrêt BIV ou itinéraire A → B).
"""
from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import KNOWN_DIRECTIONS, TCLApiClient, TCLApiError, TCLAuthError
from .const import (
    CONF_ALERTS,
    CONF_DEPARTURE_COUNT,
    CONF_DESTINATION,
    CONF_DIRECTION,
    CONF_ENTRY_TYPE,
    CONF_LINE,
    CONF_LINE_COLOR,
    CONF_LINE_NAME,
    CONF_MAX_TRANSFERS,
    CONF_MODE,
    CONF_ORIGIN,
    CONF_PASSWORD,
    CONF_ROUTE_NAME,
    CONF_SCAN_INTERVAL,
    CONF_SIRI,
    CONF_STATION,
    CONF_STOP_IDS,
    CONF_USERNAME,
    CONF_WALK_DESTINATION,
    CONF_WALK_ORIGIN,
    CONF_WALK_TIME,
    DEFAULT_DEPARTURE_COUNT,
    DEFAULT_MAX_TRANSFERS,
    DEFAULT_ROUTE_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_WALK_TIME,
    DIRECTION_ALL,
    DOMAIN,
    ENTRY_TYPE_ROUTE,
    ENTRY_TYPE_STOP,
    FALLBACK_COLORS,
    MAX_DEPARTURE_COUNT,
    MAX_TRANSFERS_LIMIT,
    MAX_WALK_TIME,
    MODES,
    get_departure_count,
    get_max_transfers,
    get_walk_destination,
    get_walk_origin,
    get_walk_time,
    is_route_entry,
)
from .gtfs import fuzzy_match, norm

_LOGGER = logging.getLogger(__name__)


def _all_directions_label(hass: HomeAssistant) -> str:
    """Libellé localisé pour l'option « Toutes les directions »."""
    lang = (getattr(hass.config, "language", "") or "fr").lower()
    if lang.startswith("en"):
        return "All directions"
    return "Toutes les directions"


def _make_unique_id(line: str, station: str, direction: str | None) -> str:
    return f"{line}_{station}_{direction or 'all'}".lower().replace(" ", "_")


def _make_title(line: str, station: str, direction: str | None) -> str:
    return f"{line} {station} → {direction or 'toutes directions'}"


def _make_route_unique_id(origin: str, destination: str) -> str:
    return f"route_{norm(origin)}_{norm(destination)}".replace(" ", "_")


def _make_route_title(
    origin: str, destination: str, route_name: str | None = None
) -> str:
    label = (route_name or "").strip()
    return f"Trajet {label}" if label else f"Trajet {origin} → {destination}"


def _get_cached_client(
    hass: HomeAssistant, username: str, password: str
) -> TCLApiClient | None:
    """Retourne le client déjà en cache pour ce compte s'il existe."""
    domain_data = hass.data.get(DOMAIN)
    if not isinstance(domain_data, dict):
        return None
    clients = domain_data.get("clients")
    if not isinstance(clients, dict):
        return None
    return clients.get((username, password))


class TCLConfigFlow(ConfigFlow, domain=DOMAIN):
    """Assistant de configuration de l'intégration TCL."""

    VERSION = 1

    def __init__(self) -> None:
        self._client: TCLApiClient | None = None
        self._data: dict[str, Any] = {}
        self._lines: list[dict] = []
        self._stations: dict[str, list[str]] = {}
        self._all_stations: list[str] = []
        self._directions: list[str] = []
        self._reauth_entry: ConfigEntry | None = None
        self._reconfigure_entry: ConfigEntry | None = None

    # ------------------------------------------------------------------
    # Étape 1 : identifiants data.grandlyon.com
    # ------------------------------------------------------------------
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        # Ajout d'une entrée supplémentaire : réutilise les identifiants (et le
        # client en cache avec ses arrêts/lignes déjà chargés) pour sauter
        # l'étape d'authentification instantanément.
        if user_input is None:
            for entry in self._async_current_entries(include_ignore=False):
                username = entry.data.get(CONF_USERNAME)
                password = entry.data.get(CONF_PASSWORD)
                if not username or not password:
                    continue
                cached = _get_cached_client(self.hass, username, password)
                if cached is not None:
                    self._client = cached
                    self._data[CONF_USERNAME] = username
                    self._data[CONF_PASSWORD] = password
                    return await self.async_step_entry_type()

                client = TCLApiClient(
                    async_get_clientsession(self.hass), username, password
                )
                try:
                    await client.async_validate_credentials()
                except TCLApiError:
                    break  # identifiants stockés invalides -> formulaire
                self._client = client
                self._data[CONF_USERNAME] = username
                self._data[CONF_PASSWORD] = password
                return await self.async_step_entry_type()

        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            password = user_input[CONF_PASSWORD]
            self._client = TCLApiClient(
                async_get_clientsession(self.hass), username, password
            )
            try:
                await self._client.async_validate_credentials()
            except TCLAuthError:
                errors["base"] = "invalid_auth"
            except TCLApiError:
                errors["base"] = "cannot_connect"
            else:
                self._data[CONF_USERNAME] = username
                self._data[CONF_PASSWORD] = password
                return await self.async_step_entry_type()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.EMAIL)
                    ),
                    vol.Required(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    # ------------------------------------------------------------------
    # Choix du type : Arrêt / Ligne (BIV) ou Itinéraire (A → B)
    # ------------------------------------------------------------------
    async def async_step_entry_type(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="entry_type",
            menu_options=["mode", "route"],
        )

    # ------------------------------------------------------------------
    # Parcours Itinéraire (A → B)
    # ------------------------------------------------------------------
    async def async_step_route(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if not self._all_stations and self._client is not None:
            try:
                self._all_stations = await self._client.async_get_all_station_names()
            except TCLApiError as err:
                _LOGGER.debug("Liste des stations indisponible : %s", err)
                self._all_stations = []

        if user_input is not None:
            origin = str(user_input[CONF_ORIGIN]).strip()
            destination = str(user_input[CONF_DESTINATION]).strip()
            route_name = str(user_input.get(CONF_ROUTE_NAME) or "").strip()
            walk_origin = int(user_input.get(CONF_WALK_ORIGIN, DEFAULT_WALK_TIME))
            walk_dest = int(user_input.get(CONF_WALK_DESTINATION, DEFAULT_WALK_TIME))
            max_transfers = int(
                user_input.get(CONF_MAX_TRANSFERS, DEFAULT_MAX_TRANSFERS)
            )

            if not origin or not destination:
                errors["base"] = "no_stations"
            elif norm(origin) == norm(destination):
                errors["base"] = "same_station"
            else:
                data = {
                    CONF_USERNAME: self._data[CONF_USERNAME],
                    CONF_PASSWORD: self._data[CONF_PASSWORD],
                    CONF_ENTRY_TYPE: ENTRY_TYPE_ROUTE,
                    CONF_ORIGIN: origin,
                    CONF_DESTINATION: destination,
                    CONF_ROUTE_NAME: route_name or f"{origin} → {destination}",
                    CONF_WALK_ORIGIN: walk_origin,
                    CONF_WALK_DESTINATION: walk_dest,
                    CONF_MAX_TRANSFERS: max_transfers,
                }
                unique_id = _make_route_unique_id(origin, destination)
                title = _make_route_title(origin, destination, route_name)

                if self._reconfigure_entry is not None:
                    entry = self._reconfigure_entry
                    conflict = any(
                        other.entry_id != entry.entry_id
                        and other.unique_id == unique_id
                        for other in self._async_current_entries(include_ignore=False)
                    )
                    if conflict:
                        errors["base"] = "already_configured"
                    else:
                        new_options = dict(entry.options)
                        new_options[CONF_WALK_ORIGIN] = walk_origin
                        new_options[CONF_WALK_DESTINATION] = walk_dest
                        new_options[CONF_MAX_TRANSFERS] = max_transfers
                        self.hass.config_entries.async_update_entry(
                            entry,
                            data=data,
                            options=new_options,
                            title=title,
                            unique_id=unique_id,
                        )
                        await self.hass.config_entries.async_reload(entry.entry_id)
                        return self.async_abort(reason="reconfigure_successful")
                else:
                    await self.async_set_unique_id(unique_id)
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(title=title, data=data)

        entry = self._reconfigure_entry
        default_origin = entry.data.get(CONF_ORIGIN) if entry else None
        default_dest = entry.data.get(CONF_DESTINATION) if entry else None
        default_name = entry.data.get(CONF_ROUTE_NAME, "") if entry else ""
        default_wo = get_walk_origin(entry) if entry else DEFAULT_WALK_TIME
        default_wd = get_walk_destination(entry) if entry else DEFAULT_WALK_TIME
        default_tr = get_max_transfers(entry) if entry else DEFAULT_MAX_TRANSFERS

        station_options = [
            SelectOptionDict(value=s, label=s) for s in self._all_stations
        ]
        station_selector = (
            SelectSelector(
                SelectSelectorConfig(
                    options=station_options,
                    mode=SelectSelectorMode.DROPDOWN,
                    custom_value=True,
                )
            )
            if station_options
            else TextSelector()
        )

        orig_key = (
            vol.Required(CONF_ORIGIN, default=default_origin)
            if default_origin
            else vol.Required(CONF_ORIGIN)
        )
        dest_key = (
            vol.Required(CONF_DESTINATION, default=default_dest)
            if default_dest
            else vol.Required(CONF_DESTINATION)
        )

        return self.async_show_form(
            step_id="route",
            data_schema=vol.Schema(
                {
                    orig_key: station_selector,
                    dest_key: station_selector,
                    vol.Optional(CONF_ROUTE_NAME, default=default_name): TextSelector(),
                    vol.Optional(CONF_WALK_ORIGIN, default=default_wo): NumberSelector(
                        NumberSelectorConfig(
                            min=0,
                            max=MAX_WALK_TIME,
                            step=1,
                            unit_of_measurement="min",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Optional(
                        CONF_WALK_DESTINATION, default=default_wd
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=0,
                            max=MAX_WALK_TIME,
                            step=1,
                            unit_of_measurement="min",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Optional(
                        CONF_MAX_TRANSFERS, default=default_tr
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=0,
                            max=MAX_TRANSFERS_LIMIT,
                            step=1,
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                }
            ),
            errors=errors,
        )

    # ------------------------------------------------------------------
    # Parcours Arrêt BIV : Étape 2 — mode de transport
    # ------------------------------------------------------------------
    async def async_step_mode(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        self._data[CONF_ENTRY_TYPE] = ENTRY_TYPE_STOP
        if user_input is not None:
            self._data[CONF_MODE] = user_input[CONF_MODE]
            try:
                assert self._client is not None
                self._lines = await self._client.async_get_lines(
                    user_input[CONF_MODE]
                )
            except TCLAuthError:
                errors["base"] = "invalid_auth"
            except TCLApiError:
                errors["base"] = "cannot_connect"
            else:
                if not self._lines:
                    errors["base"] = "no_lines"
                else:
                    return await self.async_step_line()

        default_mode = (
            self._reconfigure_entry.data.get(CONF_MODE)
            if self._reconfigure_entry
            else None
        )
        mode_key = (
            vol.Required(CONF_MODE, default=default_mode)
            if default_mode in MODES
            else vol.Required(CONF_MODE)
        )
        return self.async_show_form(
            step_id="mode",
            data_schema=vol.Schema(
                {
                    mode_key: SelectSelector(
                        SelectSelectorConfig(
                            options=MODES,
                            mode=SelectSelectorMode.LIST,
                            translation_key="mode",
                        )
                    )
                }
            ),
            errors=errors,
        )

    # ------------------------------------------------------------------
    # Étape 3 : ligne
    # ------------------------------------------------------------------
    async def async_step_line(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            code = user_input[CONF_LINE]
            line = next((l for l in self._lines if l["code"] == code), None)
            self._data[CONF_LINE] = code
            self._data[CONF_LINE_NAME] = line["name"] if line else code
            self._data[CONF_LINE_COLOR] = (
                (line and line["color"])
                or FALLBACK_COLORS.get(code.upper(), "#B0B0B0")
            )
            try:
                assert self._client is not None
                self._stations = await self._client.async_get_stations_for_line(code)
            except TCLAuthError:
                errors["base"] = "invalid_auth"
            except TCLApiError:
                errors["base"] = "cannot_connect"
            else:
                if not self._stations:
                    errors["base"] = "no_stations"
                else:
                    return await self.async_step_station()

        options = [
            SelectOptionDict(
                value=l["code"],
                label=(
                    f"{l['code']} — {l['name']}"
                    if l["name"] != l["code"]
                    else l["code"]
                ),
            )
            for l in self._lines
        ]
        line_codes = {l["code"] for l in self._lines}
        default_line = (
            self._reconfigure_entry.data.get(CONF_LINE)
            if self._reconfigure_entry
            else None
        )
        line_key = (
            vol.Required(CONF_LINE, default=default_line)
            if default_line in line_codes
            else vol.Required(CONF_LINE)
        )
        return self.async_show_form(
            step_id="line",
            data_schema=vol.Schema(
                {
                    line_key: SelectSelector(
                        SelectSelectorConfig(
                            options=options, mode=SelectSelectorMode.DROPDOWN
                        )
                    )
                }
            ),
            errors=errors,
        )

    # ------------------------------------------------------------------
    # Étape 4 : station
    # ------------------------------------------------------------------
    async def async_step_station(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            station = user_input[CONF_STATION]
            self._data[CONF_STATION] = station
            self._data[CONF_STOP_IDS] = self._stations[station]
            try:
                assert self._client is not None
                self._directions = await self._client.async_get_directions(
                    self._stations[station], self._data[CONF_LINE]
                )
            except TCLApiError as err:
                _LOGGER.warning(
                    "Impossible de récupérer les directions pour %s (%s) : %s",
                    station,
                    self._data[CONF_LINE],
                    err,
                )
                self._directions = []
            _LOGGER.info(
                "Directions proposées pour %s (%s) : %s",
                station,
                self._data[CONF_LINE],
                self._directions,
            )
            return await self.async_step_direction()

        options = [
            SelectOptionDict(value=name, label=name) for name in self._stations
        ]
        default_station = (
            self._reconfigure_entry.data.get(CONF_STATION)
            if self._reconfigure_entry
            else None
        )
        station_key = (
            vol.Required(CONF_STATION, default=default_station)
            if default_station in self._stations
            else vol.Required(CONF_STATION)
        )
        return self.async_show_form(
            step_id="station",
            data_schema=vol.Schema(
                {
                    station_key: SelectSelector(
                        SelectSelectorConfig(
                            options=options, mode=SelectSelectorMode.DROPDOWN
                        )
                    )
                }
            ),
            errors=errors,
        )

    # ------------------------------------------------------------------
    # Étape 5 : direction, nombre de départs, temps de marche
    # ------------------------------------------------------------------
    async def async_step_direction(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            direction = user_input[CONF_DIRECTION]
            self._data[CONF_DIRECTION] = (
                None if direction in (DIRECTION_ALL, "") else direction
            )
            self._data[CONF_DEPARTURE_COUNT] = int(
                user_input[CONF_DEPARTURE_COUNT]
            )
            self._data[CONF_WALK_TIME] = int(
                user_input.get(CONF_WALK_TIME, DEFAULT_WALK_TIME)
            )
            unique_id = _make_unique_id(
                self._data[CONF_LINE],
                self._data[CONF_STATION],
                self._data[CONF_DIRECTION],
            )
            title = _make_title(
                self._data[CONF_LINE],
                self._data[CONF_STATION],
                self._data[CONF_DIRECTION],
            )

            # Mode reconfiguration : met à jour l'entrée existante
            if self._reconfigure_entry is not None:
                entry = self._reconfigure_entry
                conflict = any(
                    other.entry_id != entry.entry_id and other.unique_id == unique_id
                    for other in self._async_current_entries(include_ignore=False)
                )
                if conflict:
                    errors["base"] = "already_configured"
                else:
                    new_options = dict(entry.options)
                    if CONF_DEPARTURE_COUNT in new_options:
                        new_options[CONF_DEPARTURE_COUNT] = self._data[
                            CONF_DEPARTURE_COUNT
                        ]
                    if CONF_WALK_TIME in new_options or self._data[CONF_WALK_TIME] > 0:
                        new_options[CONF_WALK_TIME] = self._data[CONF_WALK_TIME]
                    self.hass.config_entries.async_update_entry(
                        entry,
                        data=self._data,
                        options=new_options,
                        title=title,
                        unique_id=unique_id,
                    )
                    await self.hass.config_entries.async_reload(entry.entry_id)
                    return self.async_abort(reason="reconfigure_successful")
            else:
                await self.async_set_unique_id(unique_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=title, data=self._data)

        default_dir = (
            (self._reconfigure_entry.data.get(CONF_DIRECTION) or DIRECTION_ALL)
            if self._reconfigure_entry
            else DIRECTION_ALL
        )
        default_count = (
            get_departure_count(self._reconfigure_entry)
            if self._reconfigure_entry
            else DEFAULT_DEPARTURE_COUNT
        )
        default_walk = (
            get_walk_time(self._reconfigure_entry)
            if self._reconfigure_entry
            else DEFAULT_WALK_TIME
        )

        options = [
            SelectOptionDict(
                value=DIRECTION_ALL, label=_all_directions_label(self.hass)
            )
        ]
        options += [SelectOptionDict(value=d, label=f"→ {d}") for d in self._directions]
        if (
            default_dir != DIRECTION_ALL
            and not any(o["value"] == default_dir for o in options)
        ):
            options.append(SelectOptionDict(value=default_dir, label=f"→ {default_dir}"))

        return self.async_show_form(
            step_id="direction",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_DIRECTION, default=default_dir
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=options,
                            mode=SelectSelectorMode.DROPDOWN,
                            custom_value=True,
                        )
                    ),
                    vol.Required(
                        CONF_DEPARTURE_COUNT, default=default_count
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=1,
                            max=MAX_DEPARTURE_COUNT,
                            step=1,
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Optional(
                        CONF_WALK_TIME, default=default_walk
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=0,
                            max=MAX_WALK_TIME,
                            step=1,
                            unit_of_measurement="min",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                }
            ),
            errors=errors,
        )

    # ------------------------------------------------------------------
    # Ré-authentification (identifiants expirés ou modifiés)
    # ------------------------------------------------------------------
    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Déclenchée automatiquement par HA sur ConfigEntryAuthFailed."""
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._reauth_entry
        old_username = entry.data.get(CONF_USERNAME, "") if entry else ""

        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            password = user_input[CONF_PASSWORD]
            client = TCLApiClient(
                async_get_clientsession(self.hass), username, password
            )
            try:
                await client.async_validate_credentials()
            except TCLAuthError:
                errors["base"] = "invalid_auth"
            except TCLApiError:
                errors["base"] = "cannot_connect"
            else:
                await self._async_update_account_credentials(
                    old_username, username, password
                )
                return self.async_abort(reason="reauth_successful")

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME, default=old_username): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.EMAIL)
                    ),
                    vol.Required(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    async def _async_update_account_credentials(
        self, old_username: str, username: str, password: str
    ) -> None:
        """Met à jour les identifiants sur toutes les entrées partageant ce compte."""
        to_reload: list[str] = []
        for other in self._async_current_entries(include_ignore=False):
            if (
                other.data.get(CONF_USERNAME) == old_username
                or (self._reauth_entry and other.entry_id == self._reauth_entry.entry_id)
                or (
                    self._reconfigure_entry
                    and other.entry_id == self._reconfigure_entry.entry_id
                )
            ):
                new_data = {
                    **other.data,
                    CONF_USERNAME: username,
                    CONF_PASSWORD: password,
                }
                self.hass.config_entries.async_update_entry(other, data=new_data)
                to_reload.append(other.entry_id)

        for entry_id in to_reload:
            await self.hass.config_entries.async_reload(entry_id)

    # ------------------------------------------------------------------
    # Reconfiguration depuis l'UI HA (menu ⋮ → Reconfigurer)
    # ------------------------------------------------------------------
    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Propose de modifier l'arrêt / l'itinéraire ou les identifiants."""
        self._reconfigure_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        if self._reconfigure_entry and is_route_entry(self._reconfigure_entry):
            return self.async_show_menu(
                step_id="reconfigure_route_menu",
                menu_options=["reconfigure_route", "reconfigure_auth"],
            )
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=["reconfigure_stop", "reconfigure_auth"],
        )

    async def async_step_reconfigure_stop(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._reconfigure_entry
        assert entry is not None
        username = entry.data[CONF_USERNAME]
        password = entry.data[CONF_PASSWORD]
        self._data = {CONF_USERNAME: username, CONF_PASSWORD: password}
        self._client = _get_cached_client(self.hass, username, password) or TCLApiClient(
            async_get_clientsession(self.hass), username, password
        )
        return await self.async_step_mode()

    async def async_step_reconfigure_route(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._reconfigure_entry
        assert entry is not None
        username = entry.data[CONF_USERNAME]
        password = entry.data[CONF_PASSWORD]
        self._data = {CONF_USERNAME: username, CONF_PASSWORD: password}
        self._client = _get_cached_client(self.hass, username, password) or TCLApiClient(
            async_get_clientsession(self.hass), username, password
        )
        return await self.async_step_route()

    async def async_step_reconfigure_auth(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._reconfigure_entry
        old_username = entry.data.get(CONF_USERNAME, "") if entry else ""

        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            password = user_input[CONF_PASSWORD]
            client = TCLApiClient(
                async_get_clientsession(self.hass), username, password
            )
            try:
                await client.async_validate_credentials()
            except TCLAuthError:
                errors["base"] = "invalid_auth"
            except TCLApiError:
                errors["base"] = "cannot_connect"
            else:
                await self._async_update_account_credentials(
                    old_username, username, password
                )
                return self.async_abort(reason="reconfigure_successful")

        return self.async_show_form(
            step_id="reconfigure_auth",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME, default=old_username): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.EMAIL)
                    ),
                    vol.Required(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    # ------------------------------------------------------------------
    # Options
    # ------------------------------------------------------------------
    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> "TCLOptionsFlow":
        return TCLOptionsFlow()


class TCLOptionsFlow(OptionsFlow):
    """Options : arrêt BIV ou itinéraire A → B."""

    def _direction_options(self) -> list[SelectOptionDict]:
        entry = self.config_entry
        current = entry.data.get(CONF_DIRECTION)
        line = str(entry.data.get(CONF_LINE, "")).strip().upper()
        seen: dict[str, None] = {}

        def add(direction: str | None) -> None:
            # Dédoublonnage tolérant (« St-Priest » ~ « Saint-Priest »)
            if direction and not any(fuzzy_match(direction, d) for d in seen):
                seen[direction] = None

        add(current)
        coordinator = getattr(entry, "runtime_data", None)
        for dep in getattr(coordinator, "data", None) or []:
            add(dep.get("destination"))
        gtfs = getattr(coordinator, "gtfs", None)
        if gtfs is not None:
            for headsign in gtfs.directions_for(entry.data[CONF_STATION], line):
                add(headsign)
        for known in KNOWN_DIRECTIONS.get(line, ()):
            add(known)
        options = [
            SelectOptionDict(
                value=DIRECTION_ALL, label=_all_directions_label(self.hass)
            )
        ]
        options += [SelectOptionDict(value=d, label=f"→ {d}") for d in seen]
        return options

    def _apply_direction(self, direction: str) -> str | None:
        """Change la direction (stockée dans data) sans recréer l'entrée."""
        entry = self.config_entry
        new = None if direction in (DIRECTION_ALL, "") else direction
        if new == entry.data.get(CONF_DIRECTION):
            return None
        data = {**entry.data, CONF_DIRECTION: new}
        title = _make_title(data[CONF_LINE], data[CONF_STATION], new)
        unique_id = _make_unique_id(data[CONF_LINE], data[CONF_STATION], new)
        for other in self.hass.config_entries.async_entries(DOMAIN):
            if other.entry_id != entry.entry_id and other.unique_id == unique_id:
                return "already_configured"
        self.hass.config_entries.async_update_entry(
            entry, data=data, title=title, unique_id=unique_id
        )
        return None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if is_route_entry(self.config_entry):
            return await self.async_step_route_options(user_input)

        errors: dict[str, str] = {}
        if user_input is not None:
            direction = user_input.pop(CONF_DIRECTION, DIRECTION_ALL)
            err = self._apply_direction(direction)
            if err:
                errors["base"] = err
            else:
                user_input[CONF_DEPARTURE_COUNT] = int(
                    user_input[CONF_DEPARTURE_COUNT]
                )
                user_input[CONF_WALK_TIME] = int(
                    user_input.get(CONF_WALK_TIME, DEFAULT_WALK_TIME)
                )
                return self.async_create_entry(title="", data=user_input)

        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_DIRECTION,
                        default=self.config_entry.data.get(CONF_DIRECTION)
                        or DIRECTION_ALL,
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=self._direction_options(),
                            mode=SelectSelectorMode.DROPDOWN,
                            custom_value=True,
                        )
                    ),
                    vol.Required(
                        CONF_SCAN_INTERVAL,
                        default=options.get(
                            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
                        ),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=15,
                            max=600,
                            step=5,
                            unit_of_measurement="s",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        CONF_DEPARTURE_COUNT,
                        default=get_departure_count(self.config_entry),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=1,
                            max=MAX_DEPARTURE_COUNT,
                            step=1,
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        CONF_WALK_TIME,
                        default=get_walk_time(self.config_entry),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=0,
                            max=MAX_WALK_TIME,
                            step=1,
                            unit_of_measurement="min",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        CONF_SIRI, default=options.get(CONF_SIRI, True)
                    ): BooleanSelector(),
                    vol.Required(
                        CONF_ALERTS, default=options.get(CONF_ALERTS, True)
                    ): BooleanSelector(),
                }
            ),
            errors=errors,
        )

    async def async_step_route_options(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self.config_entry
        if user_input is not None:
            new_name = str(user_input.pop(CONF_ROUTE_NAME, "") or "").strip()
            if new_name and new_name != entry.data.get(CONF_ROUTE_NAME):
                new_data = {**entry.data, CONF_ROUTE_NAME: new_name}
                title = _make_route_title(
                    entry.data[CONF_ORIGIN], entry.data[CONF_DESTINATION], new_name
                )
                self.hass.config_entries.async_update_entry(
                    entry, data=new_data, title=title
                )
            user_input[CONF_WALK_ORIGIN] = int(user_input[CONF_WALK_ORIGIN])
            user_input[CONF_WALK_DESTINATION] = int(user_input[CONF_WALK_DESTINATION])
            user_input[CONF_MAX_TRANSFERS] = int(user_input[CONF_MAX_TRANSFERS])
            return self.async_create_entry(title="", data=user_input)

        options = entry.options
        return self.async_show_form(
            step_id="route_options",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_ROUTE_NAME,
                        default=entry.data.get(CONF_ROUTE_NAME, ""),
                    ): TextSelector(),
                    vol.Required(
                        CONF_WALK_ORIGIN,
                        default=get_walk_origin(entry),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=0,
                            max=MAX_WALK_TIME,
                            step=1,
                            unit_of_measurement="min",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        CONF_WALK_DESTINATION,
                        default=get_walk_destination(entry),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=0,
                            max=MAX_WALK_TIME,
                            step=1,
                            unit_of_measurement="min",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        CONF_MAX_TRANSFERS,
                        default=get_max_transfers(entry),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=0,
                            max=MAX_TRANSFERS_LIMIT,
                            step=1,
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        CONF_SCAN_INTERVAL,
                        default=options.get(
                            CONF_SCAN_INTERVAL, DEFAULT_ROUTE_SCAN_INTERVAL
                        ),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=30,
                            max=600,
                            step=15,
                            unit_of_measurement="s",
                            mode=NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        CONF_ALERTS, default=options.get(CONF_ALERTS, True)
                    ): BooleanSelector(),
                }
            ),
        )
