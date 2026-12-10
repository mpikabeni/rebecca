# Anime Auto Publisher
Publie sur Telegram des vidéos **que vous avez le droit de distribuer**.

## Installation
1. Créez un bot avec @BotFather et copiez le token.
2. Récupérez votre identifiant numérique (par exemple avec @userinfobot).
3. Créez une base sur Neon et copiez son URL de connexion.
4. `cp .env.example .env`, puis remplissez BOT_TOKEN, ADMIN_IDS et DATABASE_URL.
5. Local (Python 3.12+ et FFmpeg) : `pip install -r requirements.txt` puis `python run.py`.
   Docker : `docker build -t aap .` puis `docker run --restart unless-stopped --env-file .env aap`.
6. Ajoutez le bot comme administrateur de vos canaux/groupes.
7. Envoyez /admin : ajoutez un anime, ouvrez-le, réglez destinations et miniature, puis « Publier ».

## Render
Poussez le dossier sur GitHub, créez un **Web Service** de type Docker et saisissez les variables d'environnement.
N'exécutez qu'une seule instance du bot.

## Limites
- API Telegram standard : réception de 20 Mo maximum, envoi de 50 Mo. Au-delà de 20 Mo, utilisez un lien
  (domaine dans ALLOWED_MEDIA_DOMAINS, sans redirection). Pour de gros fichiers : serveur Bot API local (TELEGRAM_API_URL).
- Render gratuit : mise en veille après inactivité, disque éphémère, peu de CPU (conversion lente).
- Après un redémarrage, un envoi interrompu est marqué échoué : vérifiez le canal avant de relancer.
- Les saisies en cours sont perdues au redémarrage. VF et VOSTFR se configurent comme deux fiches.
- Les tables sont créées au démarrage (pas encore de migrations Alembic).

## Tests
`pip install pytest && pytest`

## Gros fichiers (serveur Bot API local)
Il faut une machine avec Docker (PC ou VPS). Cette configuration ne fonctionne pas sur un seul service Render gratuit.
1. Créez `api_id` et `api_hash` sur https://my.telegram.org et mettez-les dans `.env`.
2. Une seule fois, détachez le bot de l'API publique : ouvrez `https://api.telegram.org/bot<TOKEN>/logOut`.
3. Arrêtez toute autre instance du bot, puis lancez `docker compose up -d --build`.
4. Journaux : `docker compose logs -f`.

Limite : 2000 Mo par fichier. Prévoyez au moins 6 Go de disque libre.

## Planning et RSS
- Ouvrez un anime puis « Programmer » (`lundi 18:30 5`). L'épisode se met à jour à la main.
- `/rss add https://...` : le domaine doit figurer dans ALLOWED_MEDIA_DOMAINS. Vérification toutes les 15 minutes,
  notification seulement, aucun téléchargement. Réservé aux flux d'ayants droit ou aux vôtres.

## Déploiement sur Render + Neon (gros fichiers)
1. Neon : copiez l'URL de connexion **directe** (désactivez « Connection pooling »).
2. https://my.telegram.org : créez `api_id` et `api_hash`.
3. Poussez le dossier sur un dépôt GitHub **privé**, sans le fichier `.env`.
4. Render : New > Web Service > le dépôt > Language « Docker » > Dockerfile Path `./Dockerfile.render`.
5. Variables : BOT_TOKEN, ADMIN_IDS, DATABASE_URL, TELEGRAM_API_ID, TELEGRAM_API_HASH,
   et ALLOWED_MEDIA_DOMAINS si besoin. Ne définissez ni PORT ni TELEGRAM_API_URL.
6. Une seule fois, avant le premier déploiement : `https://api.telegram.org/bot<TOKEN>/logOut`.
7. Instance gratuite : elle s'endort après 15 min sans trafic entrant. Faites appeler son URL
   toutes les 10 min par un service de surveillance (ex. UptimeRobot).
