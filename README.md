# 🎬 Anime Auto Publisher

Bot Telegram (Python 3.10+, Aiogram 3, PostgreSQL, APScheduler) qui détecte les nouveaux animes et épisodes via **AniList** et **Jikan (MyAnimeList)** et les publie automatiquement dans tes canaux Telegram, avec boutons interactifs et panneau d'administration intégré.

## Fonctionnalités

- Détection des **nouveaux épisodes** (planning AniList) et des **nouveaux animes** (AniList, secours Jikan).
- Enrichissement via Jikan : note, synopsis, lien de diffusion manquants.
- **Anti-doublons** : index uniques PostgreSQL (un épisode = une publication par canal).
- Publication **instantanée** ou **programmée** à des heures précises, avec plafond par passage.
- Publication avec image de couverture, repli automatique en texte si l'image est refusée.
- Boutons : ▶️ Regarder (lien officiel uniquement) · 📚 Informations · 🔔 S'abonner aux nouveautés (messages privés).
- **Chaînes personnalisées par utilisateur** (`/mychannels`) : tag, modèle de nom (`[@AnimeGalleryFR] Nom EP01 S1 VF`), miniature, envoi en vidéo ou en fichier, langue par défaut, genres.
- **Accès sur approbation** : un nouvel utilisateur doit demander l'accès, l'admin reçoit une notification avec ✅ Accepter / ❌ Refuser / 🚫 Bloquer.
- Panneau admin (`/admin`) : APIs, canaux, auto-publication, catégories, horaires, statistiques, modifier/supprimer une publication, ajout manuel d'un anime, gestion des admins.
- **Envoi de fichiers** avec détection automatique du nom, enchaînement, conversion MP4 (FFmpeg), destinations chaîne ou groupe, et lien direct limité aux sites libres de droits.
- Journalisation fichier + console (token masqué), erreurs API gérées (retry, backoff, 429, bascule entre sources).

## Architecture

```
anime_auto_publisher/
├── run.py                  point d'entrée
├── requirements.txt · .env.example · Dockerfile · docker-compose.yml · docker-compose.local-api.yml
├── scripts/botapi_tool.py   (check / logout du serveur Bot API local)
└── app/
    ├── main.py             assemblage (DB, bot, scheduler, routeurs)
    ├── config.py · constants.py · logger.py · utils.py
    ├── database/           models.py · session.py · repositories.py
    ├── services/           anilist.py · jikan.py · aggregator.py · http.py · links.py
    │                       text.py · translator.py · schemas.py · publisher.py · scheduler.py
    │                       naming.py (modèles de noms) · filesender.py (envoi fichier/vidéo)
    └── bot/                formatter.py · texts.py · keyboards.py · middlewares.py · states.py
        └── handlers/       user.py · callbacks.py · access.py (demandes d'accès) · channels.py (Mes chaînes) · admin.py
```

## 1. Créer le bot avec BotFather

1. Ouvre **@BotFather** → `/newbot` → choisis un nom puis un identifiant finissant par `bot`.
2. Copie le **token** → à mettre dans `BOT_TOKEN` (ne le partage jamais ; en cas de fuite : `/revoke`).
3. Facultatif : `/setdescription`, `/setuserpic`, `/setcommands` avec :
   ```
   start - Démarrer
   search - Chercher un anime
   latest - Dernières publications
   mysubs - Mes abonnements
   notifications - Annonces des nouveaux animes
   stop - Arrêter toutes mes notifications
   status - Mon compte
   mychannels - Gérer ma chaîne
   send - Envoyer un fichier dans ma chaîne
   fetch - Envoyer une vidéo depuis un lien autorisé
   cancel - Annuler l'action en cours
   help - Aide
   admin - Panneau administrateur
   ```
   (Le bot publie lui-même ce menu au démarrage ; les commandes admin ne sont visibles que par les admins.)
4. Ton **ID Telegram numérique** : écris à **@userinfobot** → à mettre dans `ADMIN_IDS`.
5. **Canal** : crée-le, puis *Administrateurs → Ajouter un administrateur* → ton bot, avec le droit **Publier des messages**.

## 2. PostgreSQL

### Windows
1. Installe PostgreSQL depuis <https://www.postgresql.org/download/windows/> (retiens le mot de passe de `postgres`).
2. Ouvre *SQL Shell (psql)* puis :
   ```sql
   CREATE USER anime_user WITH PASSWORD 'un_mot_de_passe_solide';
   CREATE DATABASE anime_bot OWNER anime_user;
   ```
3. Dans `.env` : `DB_HOST=127.0.0.1`, `DB_PORT=5432`, `DB_NAME=anime_bot`, `DB_USER=anime_user`, `DB_PASSWORD=...`

### Android (Termux)
```bash
pkg update && pkg upgrade -y
pkg install postgresql -y
mkdir -p $PREFIX/var/lib/postgresql
initdb $PREFIX/var/lib/postgresql
pg_ctl -D $PREFIX/var/lib/postgresql -l $PREFIX/var/lib/postgresql/logfile start
psql postgres -c "CREATE USER anime_user WITH PASSWORD 'un_mot_de_passe_solide';"
createdb -O anime_user anime_bot
```
(Après un redémarrage de Termux, relance la commande `pg_ctl ... start`.)

### Alternatives
- **Docker** : `docker compose up -d` démarre PostgreSQL + le bot (voir §5).
- **PostgreSQL hébergé** (Neon, Supabase, Railway…) : renseigne `DATABASE_URL`. Retire d'éventuels paramètres `channel_binding=...`.

Les tables sont créées automatiquement au premier démarrage.

## 3. Installation

### Windows (PowerShell)
```powershell
cd anime_auto_publisher
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env      # puis édite .env
py run.py
```

### Termux
```bash
pkg install python git clang make libffi openssl rust binutils -y
cd anime_auto_publisher
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt     # peut durer 10-20 min (compilation de asyncpg / pydantic-core)
cp .env.example .env && nano .env
termux-wake-lock                    # évite que Android endorme le processus
python run.py
```

### Linux / VPS
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env && nano .env
python run.py
```

## 4. Configuration (`.env`)

Voir `.env.example`. Obligatoires : `BOT_TOKEN`, `ADMIN_IDS`, et la base (`DB_*` ou `DATABASE_URL`).

## 5. Fonctionnement 24h/24

⚠️ Un téléphone (Termux) ou un PC personnel ne tiennent pas 24h/24 de façon fiable. Pour un bot permanent, utilise un VPS ou un hébergeur.

**Docker (recommandé)** — sur un VPS avec Docker :
```bash
cp .env.example .env && nano .env     # DB_PASSWORD obligatoire
docker compose up -d --build
docker compose logs -f bot
```
Les redémarrages sont automatiques (`restart: unless-stopped`).

**systemd (VPS Linux)** — `/etc/systemd/system/anime-bot.service` :
```ini
[Unit]
Description=Anime Auto Publisher
After=network-online.target postgresql.service

[Service]
WorkingDirectory=/opt/anime_auto_publisher
ExecStart=/opt/anime_auto_publisher/.venv/bin/python run.py
Restart=always
RestartSec=10
User=animebot

[Install]
WantedBy=multi-user.target
```
puis `sudo systemctl enable --now anime-bot`.

## 6. Utilisation

1. Envoie `/admin` au bot (en privé).
2. **📢 Canaux → Ajouter** : `@nom_du_canal`, ID `-100…` ou message transféré. Le bot vérifie ses droits.
3. **⚙️ Auto-publication** : active la publication, choisis le mode instantané ou programmé.
4. **⏰ Horaires** : par exemple `09:00, 13:30, 20:00` (mode programmé).
5. **🏷 Catégories** : filtre global ; chaque canal peut avoir ses propres catégories (prioritaires).
6. **🚀 Publier maintenant** : force une détection + publication.
7. `/settings` et `/set min_popularity 5000` : seuil de popularité, fenêtre de détection (`lookback_hours`), plafond par passage (`max_per_run`), durée « nouvel anime » (`new_anime_days`).

Les nouveautés sont vérifiées toutes les `POLL_INTERVAL_MINUTES` minutes (15 par défaut).

### Commandes utilisateur

| Commande | Rôle |
|---|---|
| `/start`, `/help` | accueil / aide |
| `/search <titre>` | chercher un anime dans la base, ouvrir sa fiche et s'abonner |
| `/latest` | derniers animes publiés |
| `/mysubs` | gérer mes abonnements |
| `/notifications` | annonces de nouveaux animes on/off |
| `/stop` | arrêter toutes mes notifications (confirmation) |
| `/status` | résumé de mon compte |
| `/mychannels`, `/send` | gérer ma chaîne (ou mon groupe) / y envoyer un fichier |
| `/fetch <lien>` | envoyer une vidéo depuis un lien direct d'un site autorisé (si activé) |
| `/cancel` | annuler une saisie en cours |

## 7. Accès au bot sur approbation

Par défaut, **personne ne peut utiliser le bot sans l'accord d'un administrateur** (les administrateurs de `ADMIN_IDS` et de la table `admins` ont toujours accès).

1. Un nouvel utilisateur écrit au bot (ou appuie sur un bouton d'une publication) : il voit « 🔒 Accès restreint » et un bouton **📨 Demander l'accès**.
2. Tous les administrateurs reçoivent une notification avec son nom, son @username et son ID, et trois boutons : **✅ Accepter · ❌ Refuser · 🚫 Bloquer**.
3. L'utilisateur est prévenu de la décision. Si plusieurs admins reçoivent la demande, le premier qui répond la traite (les autres voient « Déjà traité »).

**Panneau `/admin` → 🔐 Accès** : compteur de demandes en attente sur le menu, listes (en attente, approuvés, refusés, bloqués) avec boutons pour accepter, refuser ou **révoquer**, **accorder l'accès par ID** (même à quelqu'un qui n'a jamais écrit au bot), et un interrupteur pour **désactiver l'approbation** (bot ouvert à tous).

Conséquences :
- Un accès **révoqué ou refusé** met en pause les chaînes personnelles de l'utilisateur et stoppe ses notifications.
- Les utilisateurs **déjà présents** avant cette mise à jour sont conservés comme approuvés (migration automatique) ; seuls les nouveaux doivent demander l'accès.
- Les boutons des publications du canal (Informations, S'abonner) ouvrent le bot : un utilisateur non approuvé y voit la demande d'accès, puis doit re-cliquer après acceptation.

## 8. Chaînes personnalisées (`/mychannels`)

Chaque utilisateur peut ajouter **sa** chaîne et la personnaliser (maximum `MAX_CHANNELS_PER_USER`, 3 par défaut ; l'admin peut désactiver la fonction dans ⚙️ Auto-publication).

**Ajout** : le bot doit être administrateur de la chaîne **et** l'utilisateur aussi (vérifié via Telegram, pour qu'on ne puisse pas s'approprier la chaîne d'un autre).

**Réglages** : 🏷 tag (`@AnimeGalleryFR`) · ✏️ modèle de nom · 🖼 miniature · 🎬 vidéo / 📄 fichier · VF / VOSTFR / Auto · catégories · 👁 aperçu.

**Modèle de nom** — variables : `{tag}` `{title}` `{ep}` `{ep2}` `{season}` `{season2}` `{lang}` `{year}`.
Modèle par défaut : `[{tag}] {title} EP{ep2} S{season} {lang}` → `[@AnimeGalleryFR] Sousou no Frieren EP01 S1 VF`.
Selon la langue (`VOSTFR`, `VF`) le texte change ; si la langue est inconnue elle est **omise** (jamais devinée).

**Deux usages du modèle**
1. **Annonces automatiques** (image + synopsis + boutons) : le titre de la publication suit le modèle de la chaîne.
2. **📁 Envoyer un fichier / une vidéo** : l'utilisateur envoie au bot **son** fichier, puis le nom de l'anime, la saison, l'épisode et la langue. Le bot le republie dans sa chaîne avec le nom du fichier, la légende et la miniature choisis, en mode vidéo ou fichier.

> Le bot **ne télécharge et ne récupère aucun épisode sur Internet**. Il ne republie que le fichier que l'utilisateur vient de lui envoyer, et l'utilisateur certifie avoir le droit de le diffuser.

**Limites techniques Telegram**
- La miniature doit être un JPEG ≤ 200 Ko et ≤ 320 px (le bot choisit automatiquement la bonne taille depuis ta photo).
- Renommer un fichier et changer sa miniature impose de le **re-téléverser**. Avec l'API Telegram officielle, un bot ne peut télécharger que des fichiers **≤ 20 Mo**. Au-delà, le fichier est envoyé tel quel (nom/miniature d'origine) avec la légende personnalisée.
- Pour lever cette limite (jusqu'à **2 Go**), le projet fournit un **serveur Bot API local** : voir la section ci-dessous.
- Le mode « vidéo » fonctionne surtout avec des fichiers MP4 ; les MKV s'affichent généralement comme des fichiers.

**Mise à jour d'une base existante** : les nouvelles colonnes sont ajoutées automatiquement au démarrage (`ALTER TABLE … IF NOT EXISTS`).

### Dépasser 20 Mo : serveur Bot API local

Le « mini serveur » est le serveur officiel `telegram-bot-api` de Telegram, qui tourne chez toi et remplace `api.telegram.org`. Le bot l'utilise automatiquement dès que `LOCAL_BOT_API_URL` est défini. Il tourne sur **le même serveur** que le bot (et partage un volume avec lui). Prévois de l'espace disque : un fichier de 1 Go occupe temporairement ~2 Go (reçu + copie temporaire).

**Avec Docker (recommandé, VPS ou PC avec Docker)**
```bash
# 1. https://my.telegram.org -> "API development tools" -> note api_id et api_hash, puis dans .env :
#    TELEGRAM_API_ID=...   TELEGRAM_API_HASH=...
# 2. Déconnecte le bot du cloud (UNE seule fois, avant le premier démarrage en local) :
python scripts/botapi_tool.py logout
# 3. Démarre tout (PostgreSQL + serveur Bot API local + bot) :
docker compose -f docker-compose.yml -f docker-compose.local-api.yml up -d --build
# 4. Vérifie :
docker compose exec bot python scripts/botapi_tool.py check
```
Le serveur n'expose aucun port : seul le bot peut lui parler.

**Sans Docker (Linux)** — compile le serveur puis lance-le :
```bash
git clone --recursive https://github.com/tdlib/telegram-bot-api.git
cd telegram-bot-api && mkdir build && cd build
cmake -DCMAKE_BUILD_TYPE=Release .. && cmake --build . --target install
telegram-bot-api --api-id=TON_API_ID --api-hash=TON_API_HASH --local --http-ip-address=127.0.0.1 --dir=/var/lib/telegram-bot-api
```
puis dans `.env` : `LOCAL_BOT_API_URL=http://127.0.0.1:8081` (le bot doit pouvoir lire `/var/lib/telegram-bot-api`). Sous Windows et Termux, il n'existe pas de binaire prêt à l'emploi : utilise Docker ou un VPS.

**Revenir au cloud** : `python scripts/botapi_tool.py logout --server local`, retire `LOCAL_BOT_API_URL`, puis attends ~10 minutes.

**Limites** : 2 Go maximum par fichier (limite Telegram). Si le disque manque d'espace ou si le fichier dépasse 2 Go, le fichier est envoyé tel quel avec la légende personnalisée, et le bot t'en informe.

> ⚠️ Cette partie n'a pas pu être testée de bout en bout dans l'environnement où le projet a été écrit (pas de Docker ni de Telegram). Commence par `check`, puis un fichier de test de ~50 Mo.

### Envoi simplifié : détection, enchaînement, groupes

- **Détection automatique** : à la réception d'un fichier (ou d'un lien), le bot lit son nom (`[Groupe] Titre - 05 VOSTFR [1080p].mkv`, `Titre.S01E05.mkv`, `Titre EP05`…) et pré-remplit titre, saison, épisode et langue. Rien n'est inventé : si l'épisode n'est pas reconnu, le bot pose les questions. Le bouton **✏️ Modifier** du récapitulatif permet de corriger.
- **Plusieurs fichiers d'affilée** : après un envoi, **➕ Fichier suivant (EP02)** garde l'anime, la saison et la langue ; il suffit d'envoyer le fichier suivant.
- **Groupes** : une chaîne **ou un groupe / supergroupe** peut être destination (`/mychannels` → ajouter). Pour un groupe, le bot doit en être membre autorisé à écrire, et toi administrateur.

### Conversion MP4 (FFmpeg)

Bouton **Conversion MP4** dans le menu de chaque chaîne. Les fichiers (MKV, AVI…) sont convertis en MP4 H.264/AAC avant publication : simple remux sans perte si le contenu est déjà H.264/AAC, sinon ré-encodage (sous-titres texte intégrés si présents). Si la chaîne n'a pas de miniature, une image est prise dans la vidéo. Une seule conversion à la fois ; durée maximale `FFMPEG_TIMEOUT_MINUTES`.
- Docker : FFmpeg est installé par le `Dockerfile`. Sans Docker : `apt install ffmpeg` (ou équivalent).
- Limite Telegram : avec l'API officielle, 50 Mo maximum en envoi ; au-delà, utilise le serveur Bot API local (jusqu'à 2 Go).

### Envoi depuis un lien (`/fetch`) — contenus libres de droits uniquement

Désactivé par défaut : un admin l'active dans `/admin → ⚙️ Auto-publication → Envoi depuis un lien`.
- **Liens directs https uniquement**, vers un fichier vidéo, **sur les domaines listés dans `FREE_CONTENT_DOMAINS`** (par défaut archive.org, films ouverts Blender, Wikimedia). Tu peux la restreindre ou y ajouter **ton propre serveur**.
- **Les liens torrent / magnet ne sont pas pris en charge** : la licence d'un contenu torrent ne peut pas être vérifiée.
- Protections : https obligatoire, pas d'adresse IP ni de réseau local, redirections revérifiées, taille et durée limitées.
- Usage : `/fetch https://…/video.mp4` (ou colle le lien quand le bot attend un fichier), choisis la chaîne ; titre, saison, épisode et langue sont détectés ou demandés. L'utilisateur certifie que le contenu est libre de droits ou qu'il en détient les droits.

## 9. Règles importantes et limites

- **Sources de diffusion** : le bouton ▶️ n'apparaît que si un lien d'une **plateforme officielle** est connu (liste dans `app/constants.py`, extensible via `EXTRA_OFFICIAL_DOMAINS`). Aucun lien pirate n'est jamais proposé.
- **Langue VF / VOSTFR** : aucune API fiable ne la fournit. La ligne « 🌍 Langue » n'apparaît **que** si un admin l'a définie (boutons après l'ajout/import d'un anime). Sinon elle est omise.
- **Synopsis** : fournis en anglais par AniList/Jikan. Pour une traduction française automatique, fournis une instance **LibreTranslate** (`TRANSLATE_URL`) ; sans elle, le synopsis reste en anglais.
- **Dates d'épisodes** : issues du planning AniList (diffusion au Japon), qui peut différer de la disponibilité sur une plateforme donnée.
- **Abonnements** : les boutons ouvrent le bot en privé (lien profond) : Telegram interdit d'écrire à quelqu'un qui n'a jamais démarré le bot.
- **Rattrapage** : seuls les épisodes des `lookback_hours` dernières heures (24 h par défaut) sont publiés ; en cas de longue panne, augmente cette valeur.
- **Mises à jour du schéma** : les tables sont créées automatiquement ; pour de futures évolutions de structure, utilise Alembic.
- L'état des saisies du panneau admin est en mémoire : un redémarrage du bot annule une saisie en cours.

## 10. Dépannage

| Symptôme | Cause probable |
|---|---|
| `Connexion à PostgreSQL impossible` | PostgreSQL arrêté ou `DB_*` incorrects |
| `BOT_TOKEN refusé` | token erroné ou révoqué |
| Rien n'est publié | aucun canal actif, auto-publication off, mode programmé hors créneau, `min_popularity` trop haut, ou catégories trop restrictives |
| Canal désactivé automatiquement | le bot a été retiré du canal ou n'a plus le droit de publier |
| `ZoneInfoNotFoundError` (Windows) | `pip install tzdata` |

Logs : `logs/bot.log` (rotation automatique).


## Surveillance Nyaa — Tsundere-Raws

Le bot surveille le flux RSS public de Nyaa pour les fiches dont le titre contient `Tsundere-Raws`. Les nouvelles fiches sont envoyées en notification privée aux identifiants de `ADMIN_IDS`. Au premier lancement, le suivi mémorise les éléments déjà présents sans envoyer une rafale de notifications.

**Limite importante :** ce module ne télécharge aucun torrent, magnet link ou fichier vidéo. Il sert uniquement à repérer les fiches et à afficher leur titre, date et lien vers la page Nyaa. Vérifie les droits avant toute utilisation d'un contenu.

## Préparer une vidéo locale autorisée

Le script `scripts/prepare_media.py` convertit une vidéo locale en MP4 H.264/AAC, peut intégrer un sous-titre SRT/ASS et créer une miniature. Il nécessite FFmpeg et ffprobe installés.

Exemple :

```bash
python scripts/prepare_media.py "episode.mkv" --subtitle "episode.fr.srt" --output "episode.mp4" --thumbnail "thumbnail.jpg"
```

Utilise uniquement des fichiers que tu possèdes ou que tu es autorisé à redistribuer. L'envoi Telegram des fichiers reste géré par le module de publication de fichiers existant.
