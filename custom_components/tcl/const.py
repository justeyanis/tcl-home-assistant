"""Constantes pour l'intégration TCL."""
from __future__ import annotations

DOMAIN = "tcl"

# Type d'entrée de configuration (arrêt BIV ou itinéraire A → B)
CONF_ENTRY_TYPE = "entry_type"
ENTRY_TYPE_STOP = "stop"
ENTRY_TYPE_ROUTE = "route"

# Champs communs et arrêt (BIV)
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_MODE = "mode"
CONF_LINE = "line"
CONF_LINE_NAME = "line_name"
CONF_LINE_COLOR = "line_color"
CONF_STATION = "station"
CONF_STOP_IDS = "stop_ids"
CONF_DIRECTION = "direction"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_DEPARTURE_COUNT = "departure_count"
CONF_WALK_TIME = "walk_time"  # temps de marche jusqu'à l'arrêt (minutes)
CONF_SIRI = "realtime_siri"  # temps réel étendu (SIRI estimated-timetables)
CONF_ALERTS = "traffic_alerts"  # alertes trafic de la ligne

# Champs itinéraire (calculateur A → B)
CONF_ORIGIN = "origin"
CONF_DESTINATION = "destination"
CONF_ROUTE_NAME = "route_name"
CONF_WALK_ORIGIN = "walk_origin"  # marche avant la station de départ (min)
CONF_WALK_DESTINATION = "walk_destination"  # marche après la station d'arrivée (min)
CONF_MAX_TRANSFERS = "max_transfers"

DIRECTION_ALL = "__all__"

MODE_METRO = "metro"
MODE_FUNICULAIRE = "funiculaire"
MODE_TRAM = "tram"
MODE_BUS = "bus"

MODES = [MODE_METRO, MODE_FUNICULAIRE, MODE_TRAM, MODE_BUS]

DEFAULT_SCAN_INTERVAL = 60  # secondes
DEFAULT_ROUTE_SCAN_INTERVAL = 120  # secondes (itinéraires)
DEFAULT_DEPARTURE_COUNT = 3  # nombre de sensors "Départ #N" par défaut
DEFAULT_WALK_TIME = 0  # minutes (0 = désactivé)
DEFAULT_MAX_TRANSFERS = 3
MAX_DEPARTURE_COUNT = 10
MAX_DEPARTURES_ATTR = 10  # nombre de départs dans l'attribut "departures"
MAX_WALK_TIME = 60  # minutes
MAX_TRANSFERS_LIMIT = 4

ROUTE_SCENARIO_OFFSETS = (0, 5, 10, 15, 20, 30, 45, 60)  # minutes

SERVICE_REFRESH = "refresh"
SERVICE_PLAN_ROUTE = "plan_route"


def is_route_entry(entry) -> bool:
    """True si l'entrée de configuration est un itinéraire A → B."""
    return entry.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_ROUTE


def get_departure_count(entry) -> int:
    """Nombre de départs (= d'entités créées) configuré pour une entrée.

    Les options (modifiables après coup) priment sur la valeur choisie
    lors de la configuration initiale.
    """
    return int(
        entry.options.get(
            CONF_DEPARTURE_COUNT,
            entry.data.get(CONF_DEPARTURE_COUNT, DEFAULT_DEPARTURE_COUNT),
        )
    )


def get_walk_time(entry) -> int:
    """Temps de marche (minutes) configuré pour une entrée (0 = désactivé)."""
    return max(
        0,
        int(
            entry.options.get(
                CONF_WALK_TIME,
                entry.data.get(CONF_WALK_TIME, DEFAULT_WALK_TIME),
            )
        ),
    )


def get_walk_origin(entry) -> int:
    """Temps de marche au départ d'un itinéraire (minutes)."""
    return max(
        0,
        int(
            entry.options.get(
                CONF_WALK_ORIGIN,
                entry.data.get(CONF_WALK_ORIGIN, DEFAULT_WALK_TIME),
            )
        ),
    )


def get_walk_destination(entry) -> int:
    """Temps de marche à l'arrivée d'un itinéraire (minutes)."""
    return max(
        0,
        int(
            entry.options.get(
                CONF_WALK_DESTINATION,
                entry.data.get(CONF_WALK_DESTINATION, DEFAULT_WALK_TIME),
            )
        ),
    )


def get_max_transfers(entry) -> int:
    """Nombre maximal de correspondances pour un itinéraire."""
    return max(
        0,
        min(
            MAX_TRANSFERS_LIMIT,
            int(
                entry.options.get(
                    CONF_MAX_TRANSFERS,
                    entry.data.get(CONF_MAX_TRANSFERS, DEFAULT_MAX_TRANSFERS),
                )
            ),
        ),
    )


ATTR_DEPARTURES = "departures"
ATTR_STATION = "station"
ATTR_LINE = "ligne"
ATTR_LINE_NAME = "ligne_nom"
ATTR_LINE_COLOR = "couleur"
ATTR_MODE = "mode"
ATTR_DIRECTION = "direction"
ATTR_TCL_BIV = "tcl_biv"
ATTR_TCL_ROUTE = "tcl_route"
ATTR_ALERTS = "alertes"
ATTR_WALK_TIME = "temps_marche"
ATTR_LEAVE_IN = "partir_dans"

# Couleurs officielles du réseau unifié TCL (rebranding sept. 2025,
# harmonisées avec les SVG tcl.fr). Fallback si l'API ne fournit pas le
# champ "couleur" ; la couleur de l'API reste prioritaire.
FALLBACK_COLORS: dict[str, str] = {
    "A": "#E03389",
    "B": "#0075BC",
    "C": "#F59B00",
    "D": "#009E49",
    "F1": "#8AB927",
    "F2": "#8AB927",
    "T1": "#8C368C",
    "T2": "#8C368C",
    "T3": "#8C368C",
    "T4": "#8C368C",
    "T5": "#8C368C",
    "T6": "#8C368C",
    "T7": "#8C368C",
    "T8": "#8C368C",
    "T9": "#8C368C",
    "T10": "#8C368C",
    "RX": "#B61B29",
}
