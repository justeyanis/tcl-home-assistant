# TCL Lyon pour Home Assistant

[![hacs][hacs-badge]][hacs-link]
[![Ajouter à HACS][hacs-repo-badge]][hacs-repo-link]
[![Version][version-badge]][releases-link]
[![Licence][license-badge]](LICENSE)

Intégration custom **TCL (Transports en Commun Lyonnais)** + cartes Lovelace **`tcl-biv-card`** (BIV métro jaune / LED tram-bus) et **`tcl-route-card`** (calculateur d'itinéraire interactif).

- **Temps réel haute performance** des métros, funiculaires, trams et bus : appels réseau **parallèles**, mise en cache mutualisée anti-tempête et **backoff adaptatif** sur le flux SIRI ;
- **Calculateur d'itinéraire local (RAPTOR sur GTFS)** : calcule votre **heure d'arrivée** à une destination TCL si vous partez **Maintenant** ou dans **+X minutes** (`+5`, `+10`, `+15`, `+30`, `+1h` ou curseur libre), avec correspondances à pied (≤ 400 m), temps réel sur le 1er transport et alertes trafic — **zéro clé API externe, zéro quota** ;
- **Retards** (`+3 min`), **passages supprimés** et **alertes trafic** de la ligne (capteur binaire « Perturbation » + bandeau défilant dépliable) ;
- **Temps de marche** : capteur horodaté **« Départ maison »** pour savoir exactement quand partir de chez soi + indicateur `🚶` sur la carte ;
- **Horaires théoriques GTFS** pré-indexés en tâche de fond (téléchargement en streaming, zéro pic mémoire) pour la nuit et fin de service ;
- **Ré-authentification & reconfiguration** natives dans l'interface, **diagnostics Home Assistant** intégrés et services **`tcl.refresh`** / **`tcl.plan_route`** ;
- **Cartes Lovelace v4** ultra-fluides (rendu incrémental sans scintillement, pause en onglet masqué, mode compact, sélecteurs de couleurs natifs).

Inspirée de [droso-hass/idfm](https://github.com/droso-hass/idfm) : ajout via l'interface avec un assistant **mode → ligne → station → direction**.

## Installation en un clic

[![Ouvrir dans HACS][hacs-repo-badge]][hacs-repo-link]

1. **Ajouter le dépôt à HACS** — cliquez sur le bouton ci-dessus (ou dans HACS : ⋮ → *Dépôts personnalisés* → collez `https://github.com/justeyanis/tcl-home-assistant`, catégorie *Intégration*), puis installez **TCL Lyon** et redémarrez Home Assistant.
2. **Ajouter l'intégration** — cliquez sur le bouton ci-dessous, ou **Paramètres → Appareils et services → Ajouter une intégration → « TCL Lyon »**.

   [![Ajouter l'intégration][config-flow-badge]][config-flow-link]

3. Suivre l'assistant : identifiants → mode → ligne → station → direction → nombre de départs & temps de marche.

La carte Lovelace **`tcl-biv-card` est servie et enregistrée automatiquement** par l'intégration : aucune ressource à ajouter à la main, aucun `?v=` à gérer. Elle apparaît directement dans le sélecteur de cartes (« TCL BIV Card »).

## Prérequis : compte data.grandlyon.com

Les passages temps réel TCL (dataset `tcl_sytral.tclpassagearret`) nécessitent une authentification (Basic Auth) :

1. Créer un compte sur [GrandLyon Connect](https://moncompte.grandlyon.com/login/).
2. Définir un mot de passe **pour la plateforme data** via [mot de passe oublié](https://data.grandlyon.com/portail/fr/mot-de-passe-oublie) (en étant déconnecté).
3. Identifiant = votre e-mail, mot de passe = celui défini à l'étape 2.

Si votre mot de passe change ou expire, Home Assistant vous propose automatiquement une **ré-authentification** qui met à jour **toutes** vos entrées TCL en une seule fois.

## L'intégration

Chaque entrée crée un appareil nommé `TCL <ligne> <station> → <direction>` avec **un nombre d'entités au choix** (1 à 10, demandé à la dernière étape de l'assistant) : `#0` (prochain départ), `#1`, `#2`… — par exemple `TCL B Debourg → Charpennes Charles Hernu #0` (état = minutes restantes). L'entité `#0` porte l'attribut `departures` (jusqu'à 10 prochains passages), `temps_marche`, `partir_dans` et le marqueur `tcl_biv: true` utilisé par la carte pour l'auto-découverte.

Chaque appareil comporte aussi :

| Entité | Rôle |
|---|---|
| `… Prochain départ` | **horodatage** du prochain passage (idéal pour les automatisations et l'affichage « à 18:42 ») |
| `… Départ maison` *(si temps de marche > 0)* | **horodatage** de l'heure à laquelle quitter chez soi pour attraper le premier passage accessible (attributs `temps_marche`, `partir_dans`, `heure_depart`) |
| `… Perturbation` *(binaire, si alertes activées)* | allumé tant qu'une **perturbation** est en cours sur la ligne (les simples « Information » sont listées sans l'allumer) ; attributs `titre`, `nombre`, `gravite` (0–3), `alertes` |

Attributs utiles des entités `#N` : `destination`, `heure`, `heure_theorique`, `retard` (minutes, si connu), `temps_reel` (estimation SAE ou simple horaire), `source` (`siri`, `tcl` ou `gtfs`), `accessible` (si temps de marche configuré). Un passage **supprimé** n'est jamais compté comme « prochain départ » mais reste visible sur la carte.

Dans les **options** de l'intégration (⚙ sur l'entrée), à tout moment :

- **changer la direction** sans supprimer/recréer l'entrée (liste des terminus observés + horaires théoriques, ou saisie libre) ;
- régler l'**intervalle de rafraîchissement** (60 s par défaut), le **nombre de départs** et le **temps de marche** (0 = désactivé) ;
- activer/désactiver le **temps réel étendu** (flux SIRI) et les **alertes trafic** (les entités inutilisées sont automatiquement purgées).

Depuis le menu **⋮ → Reconfigurer** d'une entrée, vous pouvez aussi changer de ligne/station/direction ou mettre à jour vos identifiants `data.grandlyon.com`.

**Ajouter un arrêt** sans se ré-authentifier : dès qu'une entrée existe, « Ajouter un service » sur la page de l'intégration réutilise instantanément le client en cache (arrêts et lignes déjà chargés) et démarre directement au choix du mode.

### Service `tcl.refresh`

Force le rafraîchissement immédiat des passages, itinéraires et alertes trafic (en contournant les caches courts) :

```yaml
action: tcl.refresh
data:
  entity_id:
    - sensor.tcl_b_debourg_charpennes_charles_hernu_0 # optionnel (vide = toutes les entrées TCL)
```

## Calculateur d'itinéraire (Trajet A → B)

Dans **Paramètres → Appareils et services → TCL Lyon → Ajouter un service**, choisissez **« Itinéraire (calculateur trajet A → B) »** :

- sélectionnez une **station de départ** et une **station d'arrivée** parmi tout le réseau TCL (métro, funiculaire, tram, bus + correspondances à pied ≤ 400 m) ;
- indiquez optionnellement un **nom de trajet** (*Maison → Bureau*), un **temps de marche au départ** et un **temps de marche à l'arrivée**.

Chaque itinéraire crée un appareil `TCL Trajet <Nom>` avec :

| Entité | Rôle |
|---|---|
| `… Arrivée estimée` | **horodatage** d'arrivée si vous partez maintenant (attributs `itineraires`, `scenarios` +0/+5/+10/+15/+20/+30/+45/+60 min, `lignes`, `alertes`, marqueur `tcl_route: true`) |
| `… Durée du trajet` | durée totale porte-à-porte en minutes |
| `… Départ maison` | **horodatage** du moment optimal pour quitter votre domicile sans attente inutile |
| `… Perturbation` *(binaire)* | allumé si **au moins une ligne** du trajet subit une perturbation |

### Carte Lovelace `tcl-route-card`

Servie et enregistrée **automatiquement** (`/tcl-biv-card/tcl-route-card.js`), sélectionnable sous **« TCL Itinéraire Card »** :

```yaml
type: custom:tcl-route-card
```

- Affiche en grand votre **heure d'arrivée estimée**, la **durée totale**, les **pastilles de lignes** et l'heure de **départ conseillé** ;
- Barre interactive **« Maintenant / +5 min / +10 min / +15 min / +30 min / +1h »** + **curseur libre jusqu'à +2 h** (instantané sur les scénarios pré-calculés, calcul live via `tcl.plan_route` pour tout autre décalage) ;
- **Détail des étapes** (marche, correspondances, nombre d'arrêts, retards temps réel) + **départs suivants** cliquables + **multi-destinations** en onglets si vous cochez plusieurs trajets ;
- Éditeur visuel 100 % intégré.

### Service `tcl.plan_route`

Permet de calculer un itinéraire à la volée dans un script, une automatisation ou un assistant vocal (retourne la réponse JSON avec `response_variable`) :

```yaml
action: tcl.plan_route
data:
  origin: "Debourg"
  destination: "Gare Part-Dieu Vivier Merle"
  depart_in_minutes: 15 # ou depart_at: "18:15"
  walk_origin: 4
  walk_destination: 2
response_variable: trajet
```

## La carte Lovelace

La carte est **servie et enregistrée automatiquement** par l'intégration (ressource `/tcl-biv-card/tcl-biv-card.js`, cache géré tout seul à chaque version). Ajoutez-la depuis le sélecteur de cartes du tableau de bord (**« TCL BIV Card »**) :

```yaml
type: custom:tcl-biv-card
```

> Tableaux de bord en mode **YAML** uniquement : l'auto-enregistrement ne s'applique pas, ajoutez la ressource à la main — `url: /tcl-biv-card/tcl-biv-card.js`, `type: module`.

La carte dispose d'un **éditeur graphique 100 % autonome** organisé en sections dépliables (filtre d'entités avec pastilles de ligne, sélecteurs de couleurs natifs + réinitialisation). Le YAML reste disponible pour tous les réglages.

Les **pictogrammes officiels des lignes** (SVG du site tcl.fr : mode + carré couleur de ligne) sont affichés dans le bandeau, avec repli automatique sur une pastille colorée si l'image ne charge pas (`line_icon: official | badge | none`).

Toutes les options YAML :

| Option | Défaut | Rôle |
|---|---|---|
| `entity` / `entities` | auto-découverte | une entité `#0` précise, ou une liste |
| `station` | — | station présélectionnée (auto-découverte) |
| `style` | `auto` | **force le rendu** : `metro` (panneau jaune) ou `tram` (LED orange) |
| `compact` | `false` | mode compact (idéal pour plusieurs cartes côte à côte) |
| `count` | `3` | nombre de départs affichés |
| `time_format` | `auto` | format des horaires : `auto` (min puis HH:MM), `minutes`, `time` (`14:32`), `both` (`4 min (14:32)`) |
| `walk_time` | auto capteur | temps de marche en minutes (atténue les départs trop proches et affiche `🚶 X m` / `🚶 Partir` sur le premier accessible) |
| `hide_missed` | `false` | masque les départs trop proches pour le `walk_time` |
| `tap_action` | `more-info` | action au clic sur le panneau : `more-info`, `refresh` (`tcl.refresh`) ou `none` |
| `title` | — | titre de carte optionnel |
| `show_selector` | `false` | sélecteur multi-stations (pilules cliquables jusqu'à 4 stations, menu déroulant au-delà) |
| `show_header` | `true` | bandeau direction |
| `show_station` | `false` | affiche le nom de la station au-dessus de la direction dans le bandeau |
| `show_refresh` | `false` | bouton discret de rafraîchissement immédiat dans le bandeau |
| `show_clock` / `show_date` | `true` | horloge (écran métro / pied tram) et date (tram) |
| `show_destination` | `true` | colonne destination (style tram uniquement) |
| `show_picto` | `true` | picto véhicule : uniquement quand la rame est à quai, à la place du délai (clignote) |
| `show_realtime` | `true` | pastille « ondes » sur les passages suivis en temps réel ; horaires purement théoriques atténués |
| `show_delay` | `true` | badge de retard (`+3`) et passages **SUPPRIMÉ** barrés |
| `show_alerts` | `true` | bandeau des alertes trafic : pause au survol, **un clic le déplie** (cause, ligne, période, message complet) |
| `show_approach` | `true` | tram/bus suivis en temps réel : « À L'APPROCHE » (< 2 min 30) puis « À QUAI » (< 1 min) avec le picto du véhicule (Citadis / bus) |
| `show_line` | `auto` | badge de ligne sur chaque rangée : `auto` (si plusieurs lignes), `true`, `false` |
| `line_icon` | `official` | pictogramme de ligne : `official` (SVG tcl.fr), `badge` (pastille), `none` |
| `header` | direction configurée | texte principal du bandeau |
| `header_prefix` | `Direction` | préfixe du bandeau |
| `via` | — | sous-texte à droite du bandeau, `\n` = saut de ligne |
| `labels` | `[Prochain, Suivant]` | libellés des rangs en style métro (le dernier se répète) |
| `line_color` | couleur de ligne | couleur de la pastille |
| `header_bg` | jaune / gris | fond du bandeau |
| `clock_color` | `#39e639` | horloge (métro) |
| `label_color` | `#ff7a1a` | libellés « Prochain / Suivant » |
| `value_color` | `#3dc473` | délais et picto |
| `led_color` | `#ffa61a` | LED tram |

Exemple reproduisant le BIV du funiculaire de Vieux Lyon :

```yaml
type: custom:tcl-biv-card
entity: sensor.tcl_f1_vieux_lyon_cat_st_jean_saint_just_0
style: metro
count: 2
header: SAINT-JUST
via: "par Minimes\nThéâtres romains"
```

### Exemples d'automatisations

Être prévenu exactement quand quitter la maison (avec `walk_time` configuré dans les options) :

```yaml
triggers:
  - trigger: time
    at: sensor.tcl_b_debourg_charpennes_charles_hernu_depart_maison
conditions:
  - condition: time
    after: "07:30:00"
    before: "08:30:00"
    weekday: [mon, tue, wed, thu, fri]
actions:
  - action: notify.mobile_app_mon_telephone
    data:
      message: "Il est temps de partir pour le métro B !"
```

Être alerté d'une perturbation (ou perturbation majeure uniquement avec `gravite >= 2`) :

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.tcl_b_debourg_charpennes_charles_hernu_perturbation
    to: "on"
actions:
  - action: notify.mobile_app_mon_telephone
    data:
      title: Perturbation métro B
      message: "{{ state_attr(trigger.entity_id, 'titre') }}"
```

> Les identifiants d'entités ci-dessus sont des exemples : reprenez ceux de votre appareil (Paramètres → Appareils et services → TCL Lyon).

## Horaires théoriques (GTFS)

Quand le temps réel est vide (la nuit, ou service terminé), l'intégration complète avec les horaires théoriques du GTFS officiel TCL, téléchargé automatiquement en streaming chaque semaine avec vos identifiants (fichier `tcl_gtfs.zip` dans votre dossier de config, ~50-100 Mo). L'index est pré-construit en tâche de fond au démarrage de manière mutualisée pour toutes vos entrées. Sur la carte, un départ à plus d'une heure s'affiche « HH:MM » plutôt qu'en minutes.

## Sources de données

| Source | Contenu | Rôle |
|---|---|---|
| SIRI Lite `estimated-timetables` | toutes les courses suivies par le SAE : heure théorique + estimée, suppressions | temps réel étendu (retards, plus de 2 passages) — backoff automatique si indisponible |
| `tcl_sytral.tclpassagearret` | 2 prochains passages par ligne et par arrêt, type E (estimé) / T (théorique) | temps réel de base |
| `tcl_sytral.tclalertetrafic_2` | alertes trafic (titre, message, début/fin) | capteur « Perturbation », bandeau de la carte (rafraîchi toutes les 5 min) |
| GTFS TCL | horaires théoriques | complément la nuit / en fin de service |

Les appels vers `tclpassagearret`, SIRI et les alertes sont exécutés **en parallèle** et fusionnés sans doublon (même course, ou même destination à ±90 s).

## Dépannage

1. **Diagnostics Home Assistant (recommandé)** : **Paramètres → Appareils et services → TCL Lyon → ⋮ → Télécharger les diagnostics**. Le fichier JSON (identifiants automatiquement masqués) inclut les tables découvertes, l'état SIRI, l'état de l'index GTFS, les derniers passages et les alertes.
2. Activez les logs debug si nécessaire :

```yaml
logger:
  logs:
    custom_components.tcl: debug
```

3. **Script CLI de diagnostic** (Python 3.9+, aucune dépendance) :

```bash
python diagnose.py --station "Charpennes" --ligne B --direction "St-Genis"
```

## Licence

[MIT](LICENSE). Ce projet est indépendant : non affilié à SYTRAL Mobilités, TCL ni la Métropole de Lyon. Les pictogrammes de lignes affichés proviennent du site public tcl.fr et restent la propriété de leurs ayants droit.

<!-- Liens & badges -->
[releases-link]: https://github.com/justeyanis/tcl-home-assistant/releases
[version-badge]: https://img.shields.io/github/v/release/justeyanis/tcl-home-assistant?label=version
[license-badge]: https://img.shields.io/github/license/justeyanis/tcl-home-assistant
[hacs-badge]: https://img.shields.io/badge/HACS-Custom-41BDF5.svg
[hacs-link]: https://github.com/hacs/integration
[hacs-repo-badge]: https://my.home-assistant.io/badges/hacs_repository.svg
[hacs-repo-link]: https://my.home-assistant.io/redirect/hacs_repository/?owner=justeyanis&repository=tcl-home-assistant&category=integration
[config-flow-badge]: https://my.home-assistant.io/badges/config_flow_start.svg
[config-flow-link]: https://my.home-assistant.io/redirect/config_flow_start/?domain=tcl
