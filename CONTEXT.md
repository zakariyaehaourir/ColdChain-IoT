# CONTEXT — Cold Chain Monitoring

> Document de contexte du projet. **À relire avant toute session de code.**
> À créer à la racine du dépôt sous le nom `CONTEXT.md` (le contenu ci-dessous est prêt à être copié tel quel).
> Il distingue **l'existant réel du dépôt** de la **cible validée**. Le cahier des charges initial reste une source fonctionnelle, mais ses endpoints/technos ne décrivent pas l'existant.

---

## 1. Objectif du projet

Surveiller les réfrigérateurs de laboratoire qui contiennent des réactifs devant rester entre **2 °C et 8 °C**. Au-delà de **10 heures cumulées hors plage**, les réactifs sont compromis.

Le système :
- reçoit en continu des mesures de température et d'humidité envoyées par des nœuds ESP8266 ;
- détecte les sorties de plage, les capteurs défaillants et les nœuds hors ligne ;
- ouvre un incident par frigo et alerte selon une **escalade à 3 niveaux** avec relances toutes les 20 minutes ;
- enregistre chaque action dans une **timeline/chat interne** par incident ;
- permet aux opérateurs de faire un **acquittement de réception** (« Je prends en charge ») dans le chat/application/mobile ;
- fournit un tableau de bord multi-frigos, des graphiques, un historique, et une administration.

Interface en français, responsive, utilisable sur téléphone. MVP d'abord, extensions ensuite.

---

## 2. Stack et contraintes

- **Backend + UI : Django fullstack** (vues Django + templates + Django REST Framework pour les endpoints JSON/ingestion). Pas de React, pas de SPA.
- **Front : templates Django + Tailwind CSS v4 (CLI déjà en place) + CSS existant + JavaScript vanilla** (fetch/polling). Composants Basecoat + graphiques Chart.js + modèle 3D Three.js **vendorisés localement** (aucun CDN), sans dépendance React.
- **Base : SQLite** (code compatible PostgreSQL via l'ORM).
- **Auth** (décision utilisateur révisée) : les **opérateurs disposent d'un compte Django** créé par l'admin dans `/admin/` et se connectent sur `/login/` avec nom d'utilisateur (ou e-mail) + mot de passe (backend `EmailBackend` + backend username Django). Les liens personnels signés (`/access/<token>/`, session scopée sans `User` connecté) restent un accès optionnel de secours. SimpleJWT réservé à d'éventuels clients API externes.
- **Langue : français** — fuseau `Africa/Casablanca`.
- **POO Python**, principes **SOLID**, design patterns, couplage faible, extensibilité par plugins.
- **Un ticket = un commit/PR**, jamais tout le projet dans un seul commit.

---

## 3. Existant réel du dépôt (à ne pas confondre avec la cible)

### Stack et infra actuelles
- Django 6.x, DRF, SQLite, `django-environ`, `paho-mqtt`, `requests`, `premailer`.
- Tailwind v4 via `npm run build:css` (`core/static/core/css/tailwind.input.css` → `tailwind.css`).
- Docker Compose : `mosquitto` (broker MQTT), `web` (Django), `mqtt_listener` (`python manage.py run_mqtt`).
- Firmware ESP8266 (`firmware/sketch.ino`) : lit DHT11 et publie sur MQTT `coldchain/sensors` le payload `{"temp":…,"hum":…}`.

### Modèle actuel
- Modèles cible (CC-02) : `Profile`, `Fridge`, `Device`, `EscalationChain`, `Measurement`, `Incident`, `IncidentEvent`, `Notification`, `EventLog`, avec contraintes (un seul incident actif par frigo, niveaux 1–4 depuis la migration `0005`, index mesure). Les lignes existantes de `FridgeSensor` ont été copiées vers `Measurement` (frigo « Frigo laboratoire (migré) », nœud `FRIGO-LAB-01`).
- `core.models.FridgeSensor` (legacy : `temp`, `hum`, `dt`) n'est plus alimenté par l'ingestion ni par un endpoint ; seules les anciennes pages `/app/` et `/history/` le lisent encore jusqu'à CC-12/CC-16. Il sera supprimé ensuite.

### Endpoints et pages actuels
| Méthode | Route | Rôle actuel |
| --- | --- | --- |
| GET | `/` | Entrée application : redirige un visiteur non connecté vers `/login/?next=/`, un utilisateur connecté vers `/app/` (ou `next` sûr) |
| GET/POST | `/login/` | Connexion Django (`LoginView`, `login.html`) : nom d'utilisateur ou e-mail + mot de passe ; redirige vers `next` sûr ou `/app/` |
| GET/POST | `/logout/` | Déconnexion (session Django et session opérateur par lien), redirige vers `/login/` |
| POST | `/api/measurements/` | Ingestion nœud (CC-04) : en-tête `X-Device-Key`, payload JSON `device_id`, `temperature`/`humidity` (ou `temp`/`hum`), `sensor_ok`, `firmware`. Réponses 201 / 400 / 401 / 404. Déclenche l'évaluation d'incident (CC-05) |
| GET | `/access/<token>/` | Accès opérateur sans mot de passe (CC-11) : valide le lien signé personnel, ouvre une session opérateur scopée, redirige vers `next` sûr ou `/app/` ; 403 si lien invalide/expiré ou compte inactif |
| POST | `/incidents/<int:pk>/ack/` | Acquittement (CC-09/CC-11) : acteur = utilisateur Django authentifié **ou opérateur en session par lien signé**, membre de la chaîne ou admin ; idempotent (premier acquittement conservé). JSON si `Accept: application/json` / `X-Requested-With`, sinon redirection `next` sûr ou `/app/` |
| GET/POST | `/ack/<token>/` | Page mobile d'acquittement (CC-09) via lien signé, limité au destinataire du token, bouton « Je prends en charge » ; usage unique (premier ack conservé, page « déjà pris en charge » ensuite) ; 400 si lien invalide/expiré, 403 si non autorisé |
| GET | `/app/` | Tableau de bord multi-frigos (CC-12) : cartes température et humidité + âge de la dernière synchro, statut (normal / hors plage / hors ligne / capteur), incident actif et compte à rebours d'excursion TEMP |
| GET | `/history/` | Historique paginé (CC-16) : mesures `Measurement` filtrées par frigo/date, portée par rôle, pagination Django (25/page) ; `?format=csv` exporte les mêmes filtres |
| GET | `/admin/` | Admin Django |

### Ingestion actuelle (CC-04)
- `MeasurementIngestionService` (`core/services/ingestion.py`) : point d'entrée unique, injection par constructeur (`ApiKeyService`, `MeasurementPayloadParser`, horloge, `IncidentService`). `ingest_from_device(payload, api_key)` pour HTTP, `ingest_from_mqtt(payload, default_device_id)` pour MQTT. Il crée la `Measurement` (horodatage serveur), évalue immédiatement les incidents dans la même transaction, et met à jour `Device.last_seen`, `status=ONLINE` et `firmware`.
- `MeasurementPayloadParser` (`core/dto.py`) valide le JSON, accepte `temperature`/`humidity` et les noms firmware `temp`/`hum`, `sensor_ok=false` accepté sans mesures, rejette valeurs non finies/mauvais types.
- `ApiKeyService` (`core/services/device_keys.py`) : clé aléatoire `secrets.token_urlsafe(32)`, stockée uniquement hachée en SHA-256 dans `Device.api_key_hash`, vérification `hmac.compare_digest`.
- `POST /api/measurements/` (`MeasurementIngestView`, `core/api.py`) : authentifie par `X-Device-Key`.
- Adaptateur MQTT `core/commands/run_mqtt.py` : appelle `ingest_from_mqtt`, `device_id` du payload sinon `settings.MQTT_DEFAULT_DEVICE_ID` (défaut `FRIGO-LAB-01`). Plus de création de `FridgeSensor` ni de signal depuis MQTT.
- L'ancien endpoint `/sensors/`, le signal `high_temperature_detected`, `core/receivers.py`, `core/signals.py` et `config/serializers.py` sont supprimés (CC-05).

### Incidents (CC-05)
- `core/services/incidents/rules.py` : interface `IncidentRule` (ABC) + règles actives `SensorRule`, `TemperatureRule`, `OfflineRule` (`triggers_at`, `is_time_based`). L'humidité est mesurée/affichée/historisée mais **ne déclenche aucun incident ni alerte** (décision utilisateur). Ordre de priorité : SENSOR > TEMP.
- `IncidentService` (`core/services/incidents/service.py`) : injection par constructeur (règles, horloge, `ExcursionCalculator`). `evaluate_measurement(measurement, now)` ouvre un incident (confirmation `fridge.confirm_after` mesures consécutives), rattache les mesures suivantes, ou termine l'incident au retour en plage / `sensor_ok=true` / mesure suivante pour OFFLINE (et peut immédiatement ouvrir un autre incident sur la même mesure). `detect_offline(now)` ouvre les incidents OFFLINE (appelé par le worker en CC-06). `excursion_duration(incident, now)` : durée pour TEMP seulement, 0 pour les autres types. Chaque ouverture/clôture crée un `IncidentEvent` et une entrée `EventLog`.

### Notifications et outbox (CC-07)
- `NotificationChannel` (ABC, `core/channels/base.py`) : `send(NotificationRequest) -> DeliveryResult` ; un canal retourne un échec (`DeliveryResult.failure`) sans lever d'exception.
- `ChannelRegistry` (`core/channels/registry.py`) : charge les canaux depuis `settings.NOTIFICATION_CHANNELS` (chemins pointés) ; ajouter un canal = nouvelle classe + entrée settings + test, sans modifier dispatcher/moteur. Rejette chemin invalide, classe abstraite, mauvaise classe ou `name` incohérent.
- Canaux MVP : `EmailChannel` (SMTP, template `temperature_alert.html` + bannière conservés, destinataire = utilisateur de la `Notification`, opt-out `Profile.receives_email`), `TelegramChannel` (Bot API, `chat_id` de la requête sinon `TELEGRAM_CHAT_ID`), `InAppChannel` (ajoute un `IncidentEvent` `NOTIFICATION_SENT` à la timeline).
- Canal plugin (CC-10) : `NtfyChannel` (`core/channels/ntfy.py`, `name="ntfy"`), enregistré uniquement via `NOTIFICATION_CHANNELS` — **aucune modification du dispatcher ni du moteur**. Publie en JSON sur l'API HTTP ntfy (`NTFY_BASE_URL`, défaut `https://ntfy.sh`, `NTFY_ACCESS_TOKEN` optionnel en Bearer), topic lu depuis `Profile.ntfy_topic` du destinataire (échec propre si absent/invalide), priorité 3/4/5 selon N1/N2/N3, action `view` « Je prends en charge » vers le lien signé `ack_url` ; statut/erreur enregistrés dans l'outbox comme tout canal.
- `NotificationDispatcher` (`core/services/dispatcher.py`) : écrit l'outbox (`enqueue`, `enqueue_for_recipients` : une ligne PENDING par destinataire et canal, e-mail ignoré si opt-out) ; `dispatch_pending(now, limit)` envoie les lignes PENDING et retente les FAILED jusqu'à `NOTIFICATION_MAX_ATTEMPTS` (défaut 5, colonne `Notification.attempts`), enregistre `SENT`/`FAILED`, `sent_at`, `error`. Requête `NotificationRequest` construite depuis l'incident, la dernière température, le destinataire et l'horloge.
- DTO : `NotificationRequest` et `DeliveryResult` dans `core/dto.py`.
- Ancien package `core/services/alerts/` et `AlertDispatchError` supprimés (remplacés par les canaux).

### Escalade et acquittement (CC-08)
- `EscalationPolicy` (ABC) + `ThreeLevelEscalationPolicy` / `DirectionEscalationPolicy` (`core/services/escalation/policy.py`) : décision pure `plan(incident, now) -> EscalationPlan(reminder_due, target_level, next_alert_at, thresholds)`. Cadence : N1 à T0, N1+N2 à +20 min, N1+N2+N3 à +40 min, puis **N1+N2+N3+N4 (Direction) à +60 min** si un membre actif N4 est configuré dans la chaîne du frigo, sinon plafond à N3 ; relances toutes les 20 min jusqu'au retour en plage ; pas de rattrapage en rafale si un tick est en retard (grille `started_at + 20 min × n`).
- Paliers d'excursion TEMP uniquement (`THRESHOLD_SPECS`) : 5 h, 8 h, 10 h — une seule fois chacun (`Incident.alerted_5h_at`, `alerted_8h_at`, `alerted_10h_at`), alerte tous les niveaux ; 10 h pose `compromised_at` (`incident.is_compromised`). OFFLINE/SENSOR : relances seulement, aucun palier. Un seuil et une relance sur le même tick ne créent qu'une seule tournée de notifications.
- `EscalationService` (`core/services/escalation/service.py`) : `process_due(now) -> EscalationSummary(at, incidents_processed, reminders, thresholds, notifications_enqueued)` ; verrouille chaque incident actif (`select_for_update`, `ended_at__isnull=True`), enfile via `NotificationDispatcher.enqueue_for_recipients` une ligne par opérateur actif de la chaîne (`EscalationChain` du frigo) et par canal, incrémente `current_level` (plafonné à 4 si Direction active, sinon 3), avance `next_alert_at`, écrit `IncidentEvent` (`ESCALATED`, `THRESHOLD_5H/8H/10H`) et `EventLog` (`incident_escalated`, `incident_threshold_reached`). `counts_by_operator(incident)` agrège les tours d'alerte par opérateur/niveau (N1×3, N2×2, N3×1, N4×1).
- `NotificationDispatcher.dispatch_pending` ignore les notifications dont l'incident est terminé (`incident__ended_at__isnull=True`) : une fois l'incident clos automatiquement, les envois en attente sont abandonnés.
- `IncidentAcknowledgementService` / `acknowledge_incident(incident, user, now=None)` (`core/services/escalation/ack.py`) : verrouille l'incident, refuse un incident terminé (`AckNotAllowedError`), autorise un membre de la chaîne du frigo ou un admin (`Profile.Role.ADMIN`/superuser), sinon `AckNotAllowedError` (`core/Exceptions/escalation_exceptions.py`). Premier acquittement seulement (`acked_by`/`acked_at`), crée `IncidentEvent` `ACK` et `EventLog` `incident_acked`. **L'acquittement n'arrête ni les relances ni l'escalade** (aucun changement de `next_alert_at`/`current_level`).
- **Clôture automatique uniquement** (décision utilisateur) : le retour en plage / la résolution par règle pose `ended_at` et `closed_at` (`closed_by` reste vide) ; `POST /incidents/<id>/close/` renvoie 403 « La clôture est automatique au retour à la normale. », `can_close_incident` retourne toujours `False`, le formulaire de clôture est retiré de l'UI, et `IncidentAdmin` rend `ended_at`/`closed_at`/`closed_by`/`close_comment` en lecture seule.

### Accès opérateur, rôles et permissions (CC-11, flux de connexion révisé)
- **Opérateurs avec compte Django** (décision utilisateur) : l'admin crée le compte de l'opérateur dans `/admin/` ; l'opérateur se connecte sur `/login/` avec son nom d'utilisateur ou son e-mail + son mot de passe. `LOGIN_URL = "login"`, `LOGIN_REDIRECT_URL = "home"`, `LOGOUT_REDIRECT_URL = "login"`. Toute page protégée visitée sans être connecté redirige vers `/login/?next=<url>` (JSON toujours en 403). La racine `/` redirige vers `/login/` si anonyme, sinon vers `/app/`.
- **Liens personnels signés (optionnels)** : `OperatorAccessService` (`core/services/operator_access.py`, `django.core.signing`, sel `coldchain.operator-access`, payload `{u, ts}`, validité `OPERATOR_LINK_MAX_AGE_SECONDS`, défaut 7 jours) ; `GET /access/<token>/` ouvre une session opérateur scopée (`SESSION_KEY="coldchain_operator_id"`) sans `_auth_user_id` ; la page admin `/operator-links/` liste ces liens. `get_session_operator(request)` résout l'opérateur actif ; `core/context_processors.py` expose `operator` aux templates.
- `core/permissions.py` : `get_actor(request)` (utilisateur Django authentifié sinon opérateur en session), `is_admin(user)` (superuser ou `Profile.Role.ADMIN`), `chain_levels`, `can_view_fridge`, `can_acknowledge` (membre de la chaîne ou admin), `can_close_incident` (N2/N3 ou admin), `accessible_fridges(user)`. `IncidentAcknowledgementService.is_allowed` délègue à `can_acknowledge`.
- Navigation `base.html` : menus Tableau de bord / Historique / Incidents / Profil, bouton Administration réservé au staff, nom + rôle, bouton Déconnexion (`POST /logout/`). Page `403.html` + `handler403` (`permission_denied_view`), JSON si requête JSON.
- Dashboard : `DashboardService` (`core/services/dashboard.py`) construit les cartes par frigo accessible (dernière mesure, incident actif, statut métier, compte à rebours d'excursion TEMP) et trie alertes/incidents puis frigos les plus récents d'abord. `dashboard.html` + `dashboard_metrics.html` + `fridge_card.html` forment une console : totaux, inspecteur du frigo sélectionné (Température/Humidité, capteur, incident, modèle 3D Three.js avec fallback), graphique Chart.js des 180 derniers relevés par frigo sur 6 h, registre des frigos. `dashboard.js` recharge le fragment `GET /app/?fragment=metrics` toutes les 15 s quand l'onglet est visible et bascule Température/Humidité ; `shell.js` gère le menu mobile.

### Acquittement web/mobile (CC-09)
- `AckLinkService` (`core/services/ack_links.py`) : `make_token(incident, user=None, now=None)` signe (`django.core.signing`, sel `coldchain.incident-ack`, payload `{i, u, ts}`) ; `parse_token(token, now=None) -> AckToken(incident_id, user_id)` vérifie signature et âge (`ACK_LINK_MAX_AGE_SECONDS`, défaut 7 jours) sinon `InvalidAckTokenError` ; `build_path` / `build_url` (base `APP_BASE_URL`, défaut `http://localhost:8000`). Jeton lié au destinataire, usage unique de fait : une fois `acked_at` posé, le lien n'affiche plus que le reçu.
- `POST /incidents/<int:pk>/ack/` (`incident_ack_view`) : acteur requis (`get_actor`, 403 sinon), permissions portées par `IncidentAcknowledgementService` (403 `AckNotAllowedError`), idempotent (`already_acknowledged`), JSON ou redirection.
- Page mobile `GET/POST /ack/<token>/` (`incident_ack_link_view`) sur `incident_ack_link.html` : résumé frigo/incident, bouton POST « Je prends en charge » avec CSRF, acquittement au nom du destinataire du jeton (sans login, ou utilisateur connecté si jeton sans destinataire), affichage « déjà pris en charge » ensuite ; 400 lien invalide/expiré, 403 hors chaîne.
- `NotificationRequest.ack_url` (CC-09) : `NotificationDispatcher.build_request` génère le lien signé par destinataire ; `EmailChannel` l'affiche dans le bouton du template et `TelegramChannel` l'ajoute en lien HTML.

### Historique paginé + CSV (CC-16)
- `MeasurementHistoryService` (`core/services/history.py`) : responsabilité unique de construire le queryset d'historique — portée limitée aux frigos accessibles de l'acteur (`accessible_fridges`, intersection donc aucun fuite via un filtre frigo hors périmètre), filtres frigo/date, tri `-received_at` ; `parse_history_filter` convertit les paramètres GET (date seule = jour entier en `Africa/Casablanca`, datetime ISO accepté, valeur invalide ignorée). Injection du fournisseur de frigos accessibles par constructeur.
- `GET /history/` (`history_view`, URL conservée) : acteur requis (admin connecté ou opérateur par lien signé) ; pagination Django 25/page ; formulaire filtre frigo + `date_from`/`date_to` ; `?format=csv` retourne un CSV (`historique-mesures.csv`, colonnes date/frigo/nœud/température/humidité/capteur_ok) avec **exactement les mêmes filtres et la même portée**.
- Détail frigo (CC-15 réparé) : routes `/fridges/<id>/` et JSON `/api/fridges/<id>/series/?from=&to=` (vue Django `fridge_series_view`, acteur autorisé sur le frigo requis, 404/403/400 explicites) ; page avec statistiques (agrégats SQL), filtres 24 h/7 j/30 j/perso, **2 graphiques Chart.js séparés** (`fridge-charts.js`) avec bande des seuils du frigo, Chart.js vendorisé localement (aucun CDN).

### Administration Django (CC-17)
- **Administration uniquement via `/admin/`** (décision utilisateur) : `Fridge`, `Device`, `EscalationChain`, `Profile` (+ profil inline dans l'admin `User`), `Measurement`, `Incident`, `IncidentEvent`, `Notification` et `EventLog` sont enregistrés.
- **Clé nœud** : action admin « Générer une nouvelle clé API » sur `Device` (`DeviceAdmin.generate_api_key`, service `ApiKeyService` injectable) — seul le hash SHA-256 est stocké, la clé en clair est affichée une seule fois via un message admin ; la clé générée fonctionne pour `POST /api/measurements/`.
- **Seuils journalisés** : toute modification de `temp_min`/`temp_max`/`hum_min`/`hum_max`/`max_excursion_h`/`offline_after_min`/`confirm_after` d'un frigo dans l'admin crée un `EventLog` (`fridge_thresholds_changed`, acteur = admin connecté, détails ancien/nouveau par champ) ; un enregistrement sans changement de seuil n'en crée pas.
- **Journal en lecture seule** : `EventLogAdmin` sans ajout/modification/suppression (page détail consultable, champs en lecture seule, aucun POST n'altère une entrée).

### Profil & canaux (CC-19)
- `GET/POST /profile/` (`profile_view`) : page libre-service pour tout acteur (admin connecté ou opérateur en session par lien signé), lien « Profil » dans la navigation, fil d'Ariane dédié. Edite **uniquement son propre** profil : `phone`, `ntfy_topic`, `receives_email` (coordonnées + canaux). Le nom d'utilisateur, l'e-mail et le `role` restent gérés dans `/admin/` (un POST avec `role=admin` est ignoré).
- `ProfileService` (`core/services/profile.py`) : liste blanche `EDITABLE_FIELDS`, injection sans état HTTP ; `ProfileForm` (`core/forms.py`) pour la validation ; message de confirmation après enregistrement (PRG).

### Simulation, documentation et préparation production (CC-20)
- `python manage.py simulate_measurements [--device-id X] [--interval S]` : scénario complet piloté par horloge simulée via les vrais services (`ColdChainScenarioSimulator`, `core/services/simulation.py`) — mesure normale → hors plage (incident TEMP) → ticks du moteur à +20/+40 min (escalade cumulative, compteurs N1×3/N2×2/N3×1) → retour en plage (incident terminé, silence ensuite). Refuse de démarrer si un incident actif existe sur le frigo ou si le nœud est inconnu ; `--interval` ajoute une pause réelle entre étapes pour démonstration.
- `README.md` : installation, comptes de démo (`seed_demo` crée désormais 3 frigos, `admin`, `op1`/`op2`/`op3` et `direction` N4), génération du lien opérateur, administration `/admin/`, simulation, tests, Docker dev, checklist production.
- **Préparation production sans déploiement** : `DEBUG` déjà piloté par env (défaut `False`) ; toggles HTTPS par env dans les settings (`SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SECURE_HSTS_SECONDS`, défauts `False`/`0` pour garder le dev HTTP local) ; `gunicorn` ajouté à `requirements.txt` avec la commande de service documentée dans le README (collectstatic + bind local derrière reverse-proxy TLS). Aucun déploiement n'a été effectué : ni push, ni exécution du CD, ni modification de `.github/workflows/cd.yml` pour ce ticket.

### Correctif révision incidents (post-CC-20, MQTT inchangé sur décision utilisateur)
- Les pages `/incidents/` et `/incidents/<id>/` livrées en CC-13/CC-14 étaient **cassées à l'exécution** (templates invalides, `order_by("-ended_at__isnull")` invalide, aucun test de rendu) : réécriture des templates, tri actifs d'abord via `F("ended_at").asc(nulls_first=True)`, liste **scopée par rôle** (`fridge__in=accessible_fridges(actor)`), filtres statut/frigo/dates dans un vrai formulaire GET.
- Ajoutés : `GET /incidents/<id>/timeline/?after=<id>` (polling JSON, même permission que le détail), bouton d'acquittement inline + compteurs par opérateur sur la page détail, `POST /incidents/<id>/close/` (`IncidentClosureService`, commentaire requis, N2/N3/admin, événement `CLOSED` + `EventLog` `incident_closed` ; la clôture ne termine pas l'escalade, seul le retour en plage pose `ended_at`). Le JS de polling construit les nœuds avec `textContent` (plus d'`innerHTML` sur les messages).
- `requirements.txt` épinglé aux versions vérifiées (`Django==6.1.2`, DRF, etc. ; `premailer`/`gunicorn` en planchers `>=` faute d'environnement local pour les épingler). L'image Docker continue d'utiliser `runserver` pour l'usage local Docker de l'utilisateur ; Gunicorn reste la voie production documentée au README.
- **MQTT laissé sans authentification** sur décision explicite de l'utilisateur (broker local en conteneur Docker) ; l'authentification MQTT reste une option CC-21.
- **Flux d'entrée opérateur** (retour utilisateur : pas de sélecteur « Qui êtes-vous ? ») : les opérateurs se connectent avec le compte et le mot de passe créés par l'admin dans `/admin/` via `/login/` (nom d'utilisateur ou e-mail). La page sélecteur `operator_picker.html` a été supprimée ; les liens signés `/access/<token>/` et la page admin `/operator-links/` restent disponibles en option. Alias `/profil/` conservé.
- **Dashboard refondu** : `fridge_card.html` invalide (Jinja) remplacé par un template Django valide ; chaque frigo affiche une carte Température et une carte Humidité avec l'âge de la dernière synchro, le statut hors ligne/hors plage/capteur, l'incident actif et le compte à rebours d'excursion TEMP. `DashboardService` évite les requêtes N+1 et trie les frigos par dernière synchro. `django.contrib.humanize` est déclarée et `tailwind.css` est recompilé (`npm run build:css`).

### Worker d'alertes (CC-06/CC-07/CC-08)
- `AlertEngine` (`core/services/alert_engine.py`) : `tick(now=None) -> TickResult(at, offline_opened, escalation_cycles, thresholds_triggered, notifications_enqueued, notifications_processed, notifications_sent, notifications_failed)` ; ordre du tick : `IncidentService.detect_offline` → `EscalationService.process_due` → `NotificationDispatcher.dispatch_pending`, idempotent sur plusieurs ticks. Les appareils du frigo passé hors ligne sont marqués `Device.status=OFFLINE` (remis `ONLINE` à la mesure suivante par l'ingestion).
- Commande `python manage.py run_alert_engine` (`--once`, `--interval`, défaut `settings.ALERT_ENGINE_INTERVAL_SECONDS=30`), arrêt propre sur Ctrl+C. Log stdout résumé par tick (incidents hors ligne, cycles d'escalade, seuils, notifications enfilées/envoyées/échouées).
- Service Docker Compose `alert_engine` (`python manage.py run_alert_engine`) ajouté dans `docker-compose.yml`.

### Tests actuels
- `core/test/` : modèles/migration/seed, ingestion HTTP + MQTT (`test_ingestion.py`, `test_mqtt.py`), règles et moteur d'incidents (`test_incidents.py`), worker et hors ligne (`test_alert_engine.py`), canaux et outbox (`test_notifications.py`, `test_email_template.py`, `test_ntfy.py`), escalade/acquittement/paliers/idempotence dont N4 Direction (`test_escalation.py`), page mobile et endpoint d'acquittement (`test_ack.py`), rôles/permissions + admin + liens signés optionnels (`test_auth.py`), dashboard et connexion (`test_dashboard.py`), détail frigo + graphiques (`test_fridges.py`), historique paginé + CSV (`test_history.py`), administration Django (`test_admin.py`), profil & canaux (`test_profile.py`), simulation (`test_simulation.py`), pages incidents (`test_incident_pages.py`), flux de connexion/liens opérateurs (`test_operator_links.py`), pages legacy. 288 tests verts.

### Dettes connues
- Page `/history/` migrée vers `Measurement` en CC-16 ; l'ancien modèle `FridgeSensor` ne sert plus qu'aux tests legacy de migration et sera supprimé lors d'un nettoyage ultérieur.
- Le dashboard filtre les frigos par `accessible_fridges(actor)` et la page admin `/operator-links/` expose les liens signés optionnels ; pas encore de lien d'accès envoyé automatiquement dans les notifications.
- Reliquats de l'ancienne clôture administrative (`IncidentClosureService`, `CloseIncidentForm`, `IncidentEvent.Kind.CLOSED`) conservés mais plus exposés par l'UI ; `POST /incidents/<id>/close/` répond 403 et redirige les anciens liens vers l'explication de clôture automatique.

---

## 4. Cible validée (décisions à respecter)

### 4.1 Ingestion
- Service unique d'ingestion, appelé par :
  - `POST /api/measurements/` avec en-tête `X-Device-Key` (cible canonique) ;
  - l'adaptateur MQTT existant (payload enrichi `device_id`/`sensor_ok` optionnels, nœud par défaut en fallback pour le firmware actuel).
- L'horodatage (`received_at`) est posé par le serveur. `sensor_ok=false` est accepté et signalé (incident capteur). Clé nœud invalide rejetée.

### 4.2 Incidents
- Types actifs : `TEMP`, `SENSOR` (capteur défaillant `sensor_ok=false`), `OFFLINE` (aucune mesure reçue depuis 45 min). `HUMIDITY` reste une valeur d'énumération pour extensibilité mais **aucune règle/alerte humidité n'est active**.
- Ouverture : température hors `temp_min/temp_max` du frigo, `sensor_ok=false`, ou aucune mesure depuis `offline_after_min` (45 min par défaut). Option par frigo : n'ouvrir qu'après N mesures consécutives (défaut 1, réglable à 2).
- **Un seul incident actif par frigo** (contrainte en base). Les mesures suivantes s'y rattachent.
- Retour en plage (ou mesure suivante pour OFFLINE, `sensor_ok=true` pour SENSOR) → `ended_at` et `closed_at` automatiques (seule clôture possible ; aucun acteur ne peut clôturer manuellement).
- **Excursion** : durée cumulée hors plage, **uniquement pour TEMP** (OFFLINE/SENSOR non comptés dans l'excursion). Affichage live + compte à rebours vers 10 h. Paliers 5 h / 8 h / 10 h ; à 10 h incident marqué « réactifs compromis ».

### 4.3 Escalade et acquittement (validé)
- Un cycle de relance toutes les **20 minutes** tant que l'incident est actif, même si un opérateur a acquitté :
  - `T0` : **N1** ;
  - `T0 + 20 min` : **N1 + N2** ;
  - `T0 + 40 min` : **N1 + N2 + N3** ;
  - `T0 + 60 min` : **N1 + N2 + N3 + N4 (Direction)** si un membre actif N4 est configuré, sinon plafond à N3 ;
  - ensuite toutes les 20 min : même niveau maximal.
- Chaque niveau s'ajoute, **N1 reste notifié jusqu'à la fin** de l'incident.
- **L'acquittement est un simple accusé de réception** : il enregistre qui a acquitté et quand, l'affiche dans la timeline/le chat, et **n'arrête ni les relances ni l'escalade**. Seul le retour en plage termine l'incident.
- Un acquittement est idempotent (le premier fait foi) et accepté pour tout membre de la chaîne du frigo ou admin.
- **Compteurs par incident et par opérateur** : ex. après 3 cycles, N1 ×3, N2 ×2, N3 ×1 ; déduits des lignes `Notification`.
- Paliers 5 h / 8 h : alerte immédiate à tous les niveaux (une seule fois). 10 h : `compromised` + alerte.

### 4.4 Canaux de notification (validé)
- **MVP** : e-mail (déjà fonctionnel), **Telegram** (déjà fonctionnel) et **in-app** (chat/timeline de l'incident). Les stratégies e-mail/Telegram existantes sont conservées et refactorées derrière l'interface commune.
- **Futur** : ntfy, SMS, appel vocal… ajoutés comme nouveaux canaux sans toucher au moteur d'escalade.
- Chaque envoi est une ligne `Notification` (outbox) : destinataire, niveau, canal, statut, erreur. Un dispatcher envoie, le worker retente les échecs.

### 4.5 Rôles et permissions
- Rôle global sur `Profile` : `admin` / `operator`.
- Les niveaux N1/N2/N3/N4 (Direction) sont portés par la **chaîne d'escalade du frigo** (`EscalationChain`), pas par le compte : un utilisateur peut être N1 sur un frigo et N2 sur un autre.
- Admin : tout ; modifie seuils, frigos, nœuds, chaînes, utilisateurs, consulte le journal.
- **Administration MVP via l'admin Django** : ajout des opérateurs, configuration des frigos/nœuds/chaînes/seuils et journal se font dans `/admin/` (pas de CRUD admin custom pour l'instant). Les opérateurs disposent de leur propre login applicatif (CC-11) pour le dashboard, les incidents, le chat et l'acquittement.
- Membre de la chaîne : voit son frigo, ses graphiques/historique, peut acquitter et commenter.
- Clôture : **automatique uniquement** (retour en plage / résolution) ; aucun rôle ne peut clôturer manuellement.

### 4.6 Chat interne et timeline
- Une page par incident : fil unique mêlant événements système (ouverture, alerte envoyée, escalade, ack, palier, retour en plage, clôture) et messages des opérateurs.
- Formulaire de message + bouton « Je prends en charge » inline sur chaque alerte et dans l'en-tête.
- Rafraîchissement par polling (~10 s) en JS vanilla ; WebSockets plus tard si besoin.
- Page mobile d'acquittement via lien signé à usage unique (`/ack/<token>/`).

### 4.7 Notification / UI
- Tableau de bord multi-frigos en console (registre, inspecteur du frigo sélectionné, modèle 3D, graphique 6 h/180 relevés, rafraîchissement 15 s), détail frigo avec **2 graphiques séparés** (température, humidité), bande 2–8 °C, filtres 24 h/7 j/30 j/perso, historique paginé + export CSV, profil. L'administration passe par l'admin Django (pas de CRUD custom au MVP).
- Bibliothèques locales/vendorisées dans `core/static/core/vendor/` (pas de CDN) : Basecoat 1.0.0, Chart.js 4.4.9, Three.js 0.180.0.

### 4.8 Moteur d'exécution
- Logique dans `core/services/` (pas de signaux ni de threads pour les alertes).
- Ingestion : évaluation immédiate (ouverture/retour en plage) dans une transaction.
- Worker : `manage.py run_alert_engine` (`--once` pour les tests, boucle 30–60 s sinon), service Docker `alert_engine`. Gère relances, escalade, paliers, hors ligne, retries. Chaque tick est idempotent.
- Horloge injectée (`now`) dans les services pour des tests déterministes.

---

## 5. Architecture POO, SOLID et extensibilité

### Couches
- `core/models/` : persistance Django uniquement.
- `core/services/` : orchestration applicative (`MeasurementIngestionService`, `IncidentService`, `AlertEngine`, `NotificationDispatcher`).
- `core/domain/` (ou `core/services/…`) : règles et politiques pures, sans dépendance HTTP.
- `core/channels/` : canaux de notification (plugins).
- `core/views/` + `core/templates/` + `core/static/` : présentation.

### Patterns imposés
- **Strategy + ABC** : toute variation de comportement passe par une interface abstraite :
  - `NotificationChannel` (ABC) : `channel` (nom), `send(request: NotificationRequest) -> DeliveryResult` ;
  - `IncidentRule` (ABC) : détecte un type d'incident à partir d'une mesure/du temps ;
  - `EscalationPolicy` (ABC) : calcule les destinataires/niveaux/échéance suivante pour un incident.
- **Registry / Factory config-driven** : `ChannelRegistry` construit les canaux actifs depuis `settings.NOTIFICATION_CHANNELS` (chemins pointés vers les classes). **Ajouter un canal = créer une classe qui implémente `NotificationChannel` + l'enregistrer dans les settings** (et un test) ; ni le moteur ni le dispatcher ne changent (OCP).
- **Dependency injection par constructeur** (avec valeurs par défaut) : les services reçoivent l'horloge, le registry, les policies ; facilite tests et remplacements.
- **DTO en dataclasses** (`MeasurementInput`, `NotificationRequest`, `DeliveryResult`, `IncidentEvaluation`) pour découpler les couches.
- **Services orientés objets** : pas de logique métier dans les vues, modèles ou signaux ; pas de fonctions utilitaires fourre-tout.
- **Single Responsibility** : un service = une responsabilité ; les règles métier sont dans les policies/rules, pas dans les canaux.
- **Ouvert/fermé** : étendre par ajout (nouveau canal, nouvelle règle, nouvelle politique), pas par modification du moteur.

### Exemple d'ajout d'un canal
1. Créer `NtfyChannel(NotificationChannel)` dans `core/channels/ntfy.py`.
2. Ajouter `"ntfy": "core.channels.ntfy.NtfyChannel"` dans `NOTIFICATION_CHANNELS` (.env/settings).
3. Écrire les tests du canal. Rien d'autre à modifier.

### Tests
- Django `TestCase`/`APIClient`, horloge injectée, canaux mockés, e-mail via backend `locmem`, HTTP via mocks.
- Tests de contrat communs pour tous les canaux. Tests de la timeline complète d'escalade, de l'acquittement, de l'excursion, des permissions, de la migration.

---

## 6. Commandes utiles

```bash
python manage.py migrate
python manage.py runserver
python manage.py run_mqtt                  # worker MQTT existant
python manage.py run_alert_engine         # cible (--once, boucle)
python manage.py seed_demo                # cible
python manage.py simulate_measurements    # cible
npm run build:css
docker compose up --build
```

---

## 7. CI/CD (GitHub Actions)

Workflows dans `.github/workflows/` :
- **`ci.yml`** (sur push `develop`/`main`, PR vers `develop`/`main`, manuel) :
  - `quality` : `ruff check .`, `manage.py check`, `makemigrations --check --dry-run` ;
  - `security` : `bandit` (code) + `pip-audit -r requirements.txt` (dépendances) ;
  - `tests` : suite Django complète (Python 3.12) ;
  - `docker` : build de l'image (`infra/Dockerfile`) sans push + smoke test `manage.py check` dans le conteneur.
- **`cd.yml`** : se déclenche **uniquement** après un CI réussi sur `main` (merge) ou sur publication d'une release GitHub. Publie l'image sur GHCR (`sha-<commit>`, `latest`, tag de release) puis job `deploy` (environnement `production`, squelette à brancher avec les secrets `DEPLOY_HOST`/`DEPLOY_USER`/`DEPLOY_SSH_KEY`). Jamais de déploiement depuis `develop` ou une PR.

Règles de branche : développement sur `develop` (ou branches `feat/*` → PR vers `develop`) ; `main` ne reçoit que les merges validés / releases. Outils locaux dans `requirements-dev.txt` ; config Ruff dans `pyproject.toml`.

---

## 8. Règles de collaboration

1. **Relire ce fichier** avant de commencer à coder et le mettre à jour si une décision change.
2. Toujours distinguer **existant** (section 3) et **cible** (section 4) ; ne pas supposer que les endpoints du cahier des charges existent déjà.
3. Un ticket = un commit/PR avec migration + tests ; pas de secret en dur ; UI en français.
4. Toute nouvelle variabilité passe par une interface + injection ; pas de `if canal == …` dans le moteur.
5. Ne pas casser l'existant sans migration de données ni remplacement testé.
