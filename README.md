# Cold Chain Monitoring

Surveillance des réfrigérateurs de laboratoire (2–8 °C) : ingestion des mesures de nœuds IoT (HTTP/MQTT), détection d'incidents (température, capteur, hors ligne), escalade progressive N1 → N2 → N3 → Direction (N4, si configurée) avec relances toutes les 20 min, acquittement, chat interne par incident, tableau de bord multi-frigos, graphiques, historique paginé + export CSV.

Stack : Django fullstack (templates + Tailwind v4 + JS vanilla, pas de React), SQLite, fuseau `Africa/Casablanca`, interface en français. Voir `CONTEXT.md` pour les décisions d'architecture et les règles métier.

## Installation (local)

```bash
python -m venv .venv
# Windows : .venv\Scripts\activate — Linux/macOS : source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-dev.txt   # outils qualité (optionnel)
cp .env.example .env                   # puis adapter les valeurs (SECRET_KEY, e-mail, Telegram…)
python manage.py migrate
python manage.py seed_demo             # comptes de démo + frigos + nœuds
python manage.py runserver
```

Autres services (workers), dans des terminaux séparés :

```bash
python manage.py run_alert_engine      # escalade, seuils, retries de notifications
python manage.py run_mqtt              # écoute MQTT (broker mosquitto)
```

Redémarrer le CSS après modification des templates/classes Tailwind :

```bash
npm install
npm run build:css
```

## Comptes de démonstration

`seed_demo` crée (mot de passe à la création uniquement, défaut `coldchain-demo`, modifiable via `SEED_DEMO_PASSWORD`) :

| Utilisateur | Rôle | Usage |
|---|---|---|
| `admin` | Administrateur Django | `/admin/` et application (login par nom d'utilisateur **ou** e-mail) |
| `op1` / `op2` / `op3` | Opérateurs N1/N2/N3 | connexion applicative avec nom d'utilisateur (ou e-mail) + mot de passe créés par l'admin |
| `direction` | Direction (N4) | membre optionnel de la chaîne d'escalade, notifié à +60 min |

L'application s'ouvre sur la page de connexion (`/login/`). Chaque opérateur dispose d'un compte Django créé par un administrateur dans `/admin/` et se connecte avec son nom d'utilisateur (ou e-mail) et son mot de passe ; après connexion, il arrive directement sur son tableau de bord. La déconnexion se fait depuis la barre de navigation (`/logout/`). Chaque utilisateur peut modifier téléphone, topic ntfy et réception e-mail sur `/profile/`.

Un lien personnel signé reste disponible en option pour un accès sans mot de passe (page « Liens opérateurs » de l'administration, ou) :

```bash
python manage.py shell
>>> from core.models import User
>>> from core.services.operator_access import OperatorAccessService
>>> print(OperatorAccessService().build_url(User.objects.get(username="op1")))
```

Le lien ouvre une session scopée (7 jours par défaut) vers le tableau de bord.

## Administration (`/admin/` uniquement)

Frigos (nom, emplacement, seuils — chaque changement de seuil est journalisé dans `EventLog`), nœuds (action « Générer une nouvelle clé API » : affichée **une seule fois**, seul le hash est stocké), chaînes d'escalade par frigo, profils/utilisateurs, journal d'événements en lecture seule.

## Simulation

Scénario complet sur un nœud existant (mesure normale → hors plage → escalade N1/N2/N3/N4 → retour en plage, horloge simulée) :

```bash
python manage.py seed_demo
python manage.py simulate_measurements --device-id FRIGO-A-01
python manage.py simulate_measurements --device-id FRIGO-A-01 --interval 2   # pause de 2 s entre étapes
```

## Tests & qualité

```bash
python manage.py test core.test
python -m ruff check .
python manage.py check
python manage.py makemigrations --check --dry-run
```

## Docker (développement)

```bash
docker compose up --build
```

Services : `web`, `mosquitto`, `mqtt_listener`, `alert_engine`. L'image (`infra/Dockerfile`) démarre le serveur de développement ; en production, servir avec Gunicorn derrière un reverse-proxy TLS (voir ci-dessous).

## Production (checklist — à appliquer lors du déploiement, pas automatiquement)

Aucun déploiement n'est déclenché depuis `develop` ou une PR : le CD ne publie que sur merge vers `main` ou release GitHub (voir `CONTEXT.md` §7).

1. `.env` de production : `DEBUG=False`, `SECRET_KEY` forte et dédiée, `ALLOWED_HOSTS` restreint au domaine, `CSRF_TRUSTED_ORIGINS=https://<domaine>`, `APP_BASE_URL=https://<domaine>`.
2. HTTPS : activer `SECURE_SSL_REDIRECT=True`, `SESSION_COOKIE_SECURE=True`, `CSRF_COOKIE_SECURE=True`, `SECURE_HSTS_SECONDS=31536000` derrière le reverse-proxy TLS.
3. Servir via Gunicorn (dépendance déjà dans `requirements.txt`) :
   ```bash
   python manage.py collectstatic
   gunicorn config.wsgi:application --bind 127.0.0.1:8000 --workers 3
   ```
4. Lancer les workers `run_alert_engine` et `run_mqtt` comme services séparés (supervision systemd/Docker).
5. Sauvegarder `db.sqlite3` régulièrement (SQLite convient au MVP mono-instance).

## Tableau de bord et gestion des incidents

Après mise à jour du projet, appliquer la migration et collecter les fichiers
statiques pour un déploiement existant.

```sh
python manage.py migrate
python manage.py collectstatic --noinput
```

Le tableau de bord actualise ses mesures toutes les 15 secondes quand l’onglet
est visible. La console affiche les 180 derniers relevés par frigo dans une
fenêtre de six heures. Sélectionner un frigo dans le registre affiche son
capteur, ses dernières mesures, sa fiche d’incident et son modèle 3D.
Les graphiques utilisent Chart.js et les appareils interactifs
utilisent Three.js. Basecoat fournit des composants HTML sur les mêmes
templates Django. Les fichiers de Basecoat 1.0.0, Chart.js 4.4.9 et
Three.js 0.180.0 sont inclus dans `static/` pour un usage sans CDN.
La 3D interactive requiert WebGL. Une illustration de remplacement reste
visible en son absence.

Pour les frigos existants, ajouter le responsable comme membre actif **Direction
(N4)** dans la chaîne d’escalade de chaque frigo depuis l’administration Django.
Vérifier son canal de notification et laisser le moteur d’alertes tourner avec
`python manage.py run_alert_engine`. Les tours cumulatifs ont lieu à l’ouverture
(N1), à +20 min (N1–N2), à +40 min (N1–N3) puis à +60 min (N1–N4) lorsque le
responsable est configuré. La commande `seed_demo` configure trois frigos,
un capteur par frigo et un compte `direction` pour les essais locaux.

L’opérateur peut prendre en charge l’incident et publier ses observations.
Pour un incident de température, une mesure valide et revenue dans la plage
du frigo clôture automatiquement l’incident et arrête les relances.
