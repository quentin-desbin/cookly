<p align="center"><img src="assets/logo-light.png" alt="Cookly" width="420"></p>

# Cookly

**Ton frigo décide, ton Thermomix cuisine.**

Cookly est une application mobile (PWA) qui transforme ce qu'il y a dans ton
frigo, ton congélateur et ton placard en recettes Thermomix® — TM7, TM6 ou
TM31 — générées par Gemini, puis créées directement dans ton compte Cookidoo.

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

Cookly est un **projet personnel, non officiel**. L'intégration Cookidoo passe
par l'API privée du site Cookidoo, avec **ton propre compte** : elle peut
casser à tout moment si Cookidoo change son site, et son usage peut être
contraire aux conditions d'utilisation de Cookidoo. À tes risques.
Utilise un mot de passe Cookidoo unique, dédié à ce compte.

*Cookly is an independent, community-made companion tool and is not
affiliated with, endorsed, or sponsored by Vorwerk or Cookidoo®.*

## Connexion : deux modes

- **☁️ Cloud** : mot de passe du serveur. Accès complet — génération avec la
  clé Gemini du serveur, recherche et création Cookidoo.
- **Clé Gemini personnelle** : tu fournis ta propre clé, stockée uniquement
  dans ton navigateur et utilisée pour la génération sur ton quota.
  Les fonctions Cookidoo restent réservées au mode Cloud.

## Démarrage rapide

Prérequis : Docker avec Compose, une clé API Gemini, un compte Cookidoo.

```bash
git clone https://github.com/quentin-desbin/cookly.git
cd cookly
```

### 1. Créer les secrets

Les secrets vivent **hors du repo**, dans un répertoire privé (par exemple
`/opt/cookly/private`, en `700`) ; pointe la variable d'environnement du
répertoire privé de `compose.yaml` dessus. Fichiers attendus, un secret par
fichier, sans retour à la ligne superflu :

| Fichier | Contenu |
|---|---|
| `gemini_api_key` | ta clé API Gemini |
| `app_password` | le mot de passe de connexion à l'app |
| `session_secret` | secret aléatoire long (ex. `openssl rand -hex 32`) |
| `mcp_token` | jeton aléatoire long, partagé avec le conteneur MCP |
| `cookidoo_email` | l'email de ton compte Cookidoo |
| `cookidoo_password` | le mot de passe de ton compte Cookidoo |
| `cookidoo.env` | `COOKIDOO_EMAIL`, `COOKIDOO_PASSWORD` et `COOKIDOO_MCP_TOKEN` (mêmes valeurs que ci-dessus, sans guillemets) |

Les six fichiers lus par l'app doivent être lisibles par le conteneur
(non-root) : `644`, la protection venant du répertoire en `700`.
`cookidoo.env` peut rester en `600`.

### 2. Lancer

```bash
docker compose -f compose.yaml -f compose.build.yaml up -d --build
curl -fsS http://127.0.0.1:18080/healthz
```

L'app écoute uniquement sur `127.0.0.1:18080`. Deux conteneurs : l'app
(front + API) et un serveur MCP Cookidoo
([herp75/mcp-cookidoo](https://github.com/herp75/mcp-cookidoo), image épinglée)
qui n'expose aucun port et n'est joignable que par l'app.

### 3. Exposer en HTTPS

À toi de choisir : reverse proxy (Caddy, nginx, Traefik…) ou, pour un accès
strictement personnel, [Tailscale Serve](https://tailscale.com/kb/1312/serve)
par exemple :

```bash
tailscale serve --bg --set-path /cookly 18080
```

N'expose jamais l'app directement sur Internet sans HTTPS ni protection :
le mot de passe Cloud donne accès à ton compte Cookidoo.

### Variables d'environnement utiles

| Variable | Défaut | Rôle |
|---|---|---|
| `GEMINI_MODEL` | `gemini-flash-latest` | modèle de génération principal |
| `GEMINI_FALLBACK_MODEL` | `gemini-flash-lite-latest` | repli automatique si le principal est saturé |
| `GEMINI_IMAGE_MODEL` | `gemini-2.5-flash-image` | modèle pour l'image de recette à la demande |

## Limites connues

- **TM31 non vérifié en réel** : génération et création sont paramétrées pour
  ce modèle (réglages classiques, écrits en texte dans les étapes), mais seul
  le TM7 a été testé de bout en bout sur Cookidoo.
- **Limite quotidienne Cookidoo** : au-delà d'un certain nombre de créations
  par jour, Cookidoo refuse (HTTP 429) ; réessaie le lendemain.
- **Données locales au navigateur** : inventaire et recettes enregistrées
  vivent dans le `localStorage` de ton téléphone/navigateur. Export/import
  JSON disponible dans les réglages (sans la clé Gemini personnelle).
- Chaque création dans Cookidoo crée une nouvelle recette, sans
  déduplication : le récapitulatif de confirmation est là pour ça.

## Développement

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env   # remplir pour du dev local, jamais committer
python -m pytest -q
```

Les tests sont entièrement mockés : aucun appel réel à Gemini ni à Cookidoo.
