<p align="center"><img src="assets/logo-light.png" alt="Recooka" width="420"></p>

# Recooka

**Ton frigo décide, ton Robot cuisine.**

Recooka est une application mobile (PWA) qui transforme ce qu'il y a dans ton
frigo, ton congélateur et ton placard en recettes Thermomix® — TM7, TM6 ou
TM31 — générées par un modèle local (Ollama, par défaut) ou Gemini, puis créées directement dans ton compte Cookidoo.

## Ce que fait l'app

- **Inventaire** frigo / congélateur / placard, avec priorité anti-gaspi pour
  les ingrédients à manger vite.
- **Génération de recettes** en trois étapes simples : ingrédients (ajout à
  la volée ou depuis l'inventaire), envie du moment, cadre (portions, temps,
  régime). La recette est calibrée pour ton modèle de Thermomix.
- **Création directe dans Cookidoo** (« Mes créations »), avec les
  ingrédients **liés aux étapes** : la balance se déclenche en cuisine guidée,
  comme pour une recette officielle.
- **Recherche Cookidoo** depuis l'app, pour retrouver une recette existante.
- **Image IA à la demande** : un bouton « Illustrer » génère une photo de la
  recette, uniquement quand tu le demandes.
- **PWA mobile** : onboarding à la première ouverture, navigation basse
  Créer / Frigo / Recettes, thème sombre ou clair, installable sur l'écran
  d'accueil.

## ⚠️ À savoir avant de l'utiliser

Recooka est un **projet personnel, non officiel**. L'intégration Cookidoo passe
par l'API privée du site Cookidoo, avec **ton propre compte** : elle peut
casser à tout moment si Cookidoo change son site, et son usage peut être
contraire aux conditions d'utilisation de Cookidoo. À tes risques.
Utilise un mot de passe Cookidoo unique, dédié à ce compte.

*Recooka is an independent, community-made companion tool and is not
affiliated with, endorsed, or sponsored by Vorwerk or Cookidoo®.*

## Connexion

Un seul mode : le **mot de passe de ton instance**. Accès complet —
génération de recettes, recherche et création Cookidoo. Aucune clé API
à fournir côté navigateur ; Gemini, si tu l'utilises, est optionnel et
configuré côté serveur uniquement.

## Démarrage rapide

Prérequis : Docker avec Compose, un compte Cookidoo. Clé API Gemini optionnelle (image IA et fournisseur alternatif).

```bash
git clone https://github.com/quentin-desbin/recooka.git
cd recooka
```

### 1. Créer les secrets

Les secrets vivent **hors du repo**, dans un répertoire privé (par exemple
`/opt/recooka/private`, en `700`) ; pointe la variable d'environnement du
répertoire privé de `compose.yaml` dessus. Fichiers attendus, un secret par
fichier, sans retour à la ligne superflu :

| Fichier | Contenu |
|---|---|
| `gemini_api_key` | ta clé API Gemini (optionnelle : image IA, fournisseur Gemini) |
| `app_password` | le mot de passe de connexion à l'app |
| `session_secret` | secret aléatoire long (ex. `openssl rand -hex 32`) |
| `cookidoo_email` | l'email de ton compte Cookidoo |
| `cookidoo_password` | le mot de passe de ton compte Cookidoo |

Les cinq fichiers lus par l'app doivent être lisibles par le conteneur
(non-root) : `644`, la protection venant du répertoire en `700`.

### 2. Lancer

```bash
docker compose -f compose.yaml -f compose.build.yaml --profile ollama up -d --build
docker compose exec ollama ollama pull qwen3:14b
curl -fsS http://127.0.0.1:18080/healthz
```

L'app écoute uniquement sur `127.0.0.1:18080`. Deux conteneurs : l'app
(front + API, client Cookidoo maison) et Ollama pour la génération locale.

### 3. Exposer en HTTPS

À toi de choisir : reverse proxy (Caddy, nginx, Traefik…) ou, pour un accès
strictement personnel, [Tailscale Serve](https://tailscale.com/kb/1312/serve)
par exemple :

```bash
tailscale serve --bg --set-path /recooka 18080
```

N'expose jamais l'app directement sur Internet sans HTTPS ni protection :
le mot de passe Cloud donne accès à ton compte Cookidoo.

### Variables d'environnement utiles

| Variable | Défaut | Rôle |
|---|---|---|
| `GEMINI_MODEL` | `gemini-flash-latest` | modèle de génération principal |
| `GEMINI_FALLBACK_MODEL` | `gemini-flash-lite-latest` | repli automatique si le principal est saturé |
| `GEMINI_IMAGE_MODEL` | `gemini-2.5-flash-image` | modèle pour l'image de recette à la demande |
| `LLM_PROVIDER` | `ollama` | fournisseur de génération (voir ci-dessous) |
| `OLLAMA_MODEL` | `qwen3:14b` | modèle local Ollama |
| `OLLAMA_TIMEOUT` | `600` | délai max d'une génération locale, en secondes |

## Modèle local (Ollama, par défaut)

La génération tourne **en local avec [Ollama](https://ollama.com)** par
défaut, sans quota ni 503 et sans dépendre de personne. Gemini reste
disponible en option côté serveur. C'est un compromis honnête : sur CPU sans GPU, compte **plusieurs
minutes par génération** (contre quelques secondes pour Gemini) et une
qualité culinaire un cran en dessous. Sur un Ryzen 8 cœurs / 64 Go, le
modèle recommandé est `qwen3:14b` (quantifié, ~9 Go) ; `qwen3:8b` répond
plus vite mais moins bien, `qwen3:32b` est meilleur mais très lent en CPU.

```bash
docker compose --profile ollama up -d
docker compose exec ollama ollama pull qwen3:14b
```

Puis choisis le fournisseur avec `LLM_PROVIDER` :

| Valeur | Comportement |
|---|---|
| `ollama` (défaut) | modèle local seul, aucun quota |
| `gemini` | Gemini seul (clé serveur) |
| `ollama-first` | local d'abord, repli Gemini si échec |
| `gemini-first` | Gemini d'abord, repli local si saturation/quota |

Le conteneur Ollama ne publie **aucun port** : seule l'app le joint, via le
réseau interne de Compose. L'**image IA de recette reste Gemini
uniquement** : sans clé Gemini serveur, le bouton « Illustrer » est
simplement masqué et tout le reste fonctionne.

## Limites connues

- **TM31 non vérifié en réel** : génération et création sont paramétrées pour
  ce modèle (réglages classiques, écrits en texte dans les étapes), mais seul
  le TM7 a été testé de bout en bout sur Cookidoo.
- **Limite quotidienne Cookidoo** : au-delà d'un certain nombre de créations
  par jour, Cookidoo refuse (HTTP 429) ; réessaie le lendemain.
- **Données locales au navigateur** : inventaire et recettes enregistrées
  vivent dans le `localStorage` de ton téléphone/navigateur. Export/import
  JSON disponible dans les réglages.
- Chaque création dans Cookidoo crée une nouvelle recette, sans
  déduplication : le récapitulatif de confirmation est là pour ça.

## Développement

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env   # remplir pour du dev local, jamais committer
python -m pytest -q
```

Les tests sont entièrement mockés : aucun appel réel à Gemini, Ollama ni Cookidoo.
