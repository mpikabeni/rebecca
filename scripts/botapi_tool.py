"""Outils pour le serveur Bot API local (aucune dépendance : bibliothèque standard uniquement).

Usage :
  python scripts/botapi_tool.py logout            # déconnecte le bot du serveur cloud (à faire UNE fois avant le local)
  python scripts/botapi_tool.py logout --server local   # pour revenir au cloud (puis attendre ~10 min)
  python scripts/botapi_tool.py check             # vérifie que le serveur local répond et que le bot est connecté

Dans Docker :  docker compose exec bot python scripts/botapi_tool.py check
Le token n'est jamais affiché.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

CLOUD_URL = "https://api.telegram.org"


def load_env() -> None:
    env_file = Path(__file__).resolve().parent.parent / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def call(base_url: str, token: str, method: str) -> dict:
    request = urllib.request.Request(f"{base_url}/bot{token}/{method}", data=b"", method="POST")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read().decode("utf-8"))
        except ValueError:
            return {"ok": False, "description": f"HTTP {exc.code}"}
    except (urllib.error.URLError, TimeoutError) as exc:
        return {"ok": False, "description": f"connexion impossible : {exc}"}


def main() -> int:
    load_env()
    args = sys.argv[1:]
    if not args or args[0] not in ("check", "logout"):
        print(__doc__)
        return 2
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        print("❌ BOT_TOKEN introuvable (renseigne-le dans .env).")
        return 1
    local_url = (os.getenv("LOCAL_BOT_API_URL", "").strip().rstrip("/")) or "http://127.0.0.1:8081"

    if args[0] == "check":
        result = call(local_url, token, "getMe")
        if result.get("ok"):
            print(f"✅ Serveur Bot API local joignable ({local_url}) — bot : @{result['result'].get('username')}")
            print("   Les fichiers jusqu'à 2 Go peuvent être renommés / re-téléversés.")
            return 0
        print(f"❌ {result.get('description')}")
        print("   • Le serveur est-il démarré ? (docker compose ps)")
        print("   • Le bot a-t-il été déconnecté du cloud ?  python scripts/botapi_tool.py logout")
        return 1

    server = "local" if "local" in args else "cloud"
    base = local_url if server == "local" else CLOUD_URL
    result = call(base, token, "logOut")
    if result.get("ok"):
        print(f"✅ Bot déconnecté du serveur {server}.")
        if server == "cloud":
            print("   Tu peux démarrer le serveur local. (Le retour au cloud exige d'attendre ~10 minutes.)")
        return 0
    print(f"❌ {result.get('description')}")
    if "Logged out" in str(result.get("description")) or result.get("error_code") == 401:
        print("   (Si le bot est déjà déconnecté du cloud, c'est normal : continue.)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
