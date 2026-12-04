"""Constantes partagées par toute l'application."""
from __future__ import annotations

# Genres proposés dans le panneau admin (noms AniList / MAL, en anglais)
GENRES: list[str] = [
    "Action", "Adventure", "Comedy", "Drama", "Ecchi", "Fantasy", "Horror",
    "Mahou Shoujo", "Mecha", "Music", "Mystery", "Psychological", "Romance",
    "Sci-Fi", "Slice of Life", "Sports", "Supernatural", "Thriller",
]

GENRES_FR: dict[str, str] = {
    "Action": "Action",
    "Adventure": "Aventure",
    "Comedy": "Comédie",
    "Drama": "Drame",
    "Ecchi": "Ecchi",
    "Fantasy": "Fantastique",
    "Horror": "Horreur",
    "Mahou Shoujo": "Mahou Shoujo",
    "Mecha": "Mecha",
    "Music": "Musique",
    "Mystery": "Mystère",
    "Psychological": "Psychologique",
    "Romance": "Romance",
    "Sci-Fi": "Science-fiction",
    "Slice of Life": "Tranche de vie",
    "Sports": "Sport",
    "Supernatural": "Surnaturel",
    "Thriller": "Thriller",
    "Award Winning": "Primé",
    "Suspense": "Suspense",
    "Gourmet": "Gastronomie",
}

STATUS_FR: dict[str, str] = {
    "RELEASING": "En cours de diffusion",
    "NOT_YET_RELEASED": "À venir",
    "FINISHED": "Terminé",
    "CANCELLED": "Annulé",
    "HIATUS": "En pause",
}

# Paramètres par défaut du bot (stockés en base, modifiables depuis le panneau admin)
DEFAULT_SETTINGS: dict[str, str] = {
    "auto_publish": "1",            # publication automatique activée
    "publish_mode": "instant",      # instant | scheduled
    "publish_hours": "09:00,13:00,19:00",
    "publish_episodes": "1",        # publier les nouveaux épisodes
    "publish_new_anime": "1",       # publier les nouveaux animes
    "categories": "",               # genres autorisés (vide = tous)
    "min_popularity": "3000",       # filtre anti-bruit AniList
    "lookback_hours": "24",         # fenêtre de détection des épisodes
    "max_per_run": "15",            # publications max par canal et par passage
    "new_anime_days": "7",          # un anime est « nouveau » pendant N jours
    "require_access": "1",          # accès au bot soumis à l'approbation d'un admin
    "allow_user_channels": "1",     # les utilisateurs peuvent ajouter leur propre chaîne
    "allow_link_download": "0",     # envoi depuis un lien direct (domaines libres de droits) : désactivé par défaut
}

# Modèle de nom par défaut des chaînes utilisateurs, ex : [@AnimeGalleryFR] Frieren EP01 S1 VF
DEFAULT_NAME_TEMPLATE = "[{tag}] {title} EP{ep2} S{season} {lang}"

# Plateformes de diffusion légales/officielles autorisées pour le bouton « Regarder ».
# Ordre = priorité. Tout autre lien est ignoré.
OFFICIAL_STREAMING_DOMAINS: tuple[str, ...] = (
    "crunchyroll.com",
    "animedigitalnetwork.com",
    "animedigitalnetwork.fr",
    "adn.fr",
    "netflix.com",
    "disneyplus.com",
    "primevideo.com",
    "hidive.com",
    "wakanim.tv",
    "funimation.com",
    "hulu.com",
    "max.com",
    "hbomax.com",
    "tv.apple.com",
    "paramountplus.com",
    "tubitv.com",
    "bilibili.tv",
    "iq.com",
    "viki.com",
    "mycanal.fr",
    "france.tv",
    "arte.tv",
)
