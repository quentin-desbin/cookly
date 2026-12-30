<p align="center"><img src="assets/logo-light.png" alt="Cookly" width="420"></p>

# Cookly

**Assistant recettes anti-gaspi pour Thermomix® TM7, TM6 et TM31, avec intégration Cookidoo directe.**

Application personnelle auto-hébergée sur le serveur dédié **q1**, accessible
uniquement via **Tailscale** : inventaire frigo/congélateur/placard, génération
de recettes par Gemini côté serveur, calibrées pour le modèle choisi
(TM7/TM6/TM31), recherche Cookidoo et création de recettes dans
« Mes créations » — ingrédients liés aux étapes, donc balance déclenchée
en cuisine guidée (TM6/TM7). La recherche et la validation des réglages
TM6/TM7 passent par le MCP
[herp75/mcp-cookidoo](https://github.com/herp75/mcp-cookidoo) ; l'écriture
passe par un client maison en session web (voir « Limites connues »).

> La version GitHub Pages historique (single-page, clé Gemini dans le
> navigateur) reste sur `main` tant que cette version n'est pas validée.
> Cette branche (`q1-backend`) ajoute le backend ; une fois mergée, l'app
> n'est plus utilisable depuis GitHub Pages, uniquement depuis q1 via le VPN.

## Expérience mobile

Refonte « app mobile » (maquette validée le 2026-12-30) : onboarding en
4 écrans à la première ouverture (présentation, Cookidoo direct, choix du
modèle TM7/TM6/TM31, connexion), puis barre haute avec logo permanent et
bouton réglages ⚙️, navigation basse Créer / Frigo / Recettes, et création
en wizard 3 étapes (ingrédients avec ajout à la volée en premier, envie,
cadre). Thème sombre par défaut, thème clair dans les réglages, PWA plein
écran sans zoom, barre de statut iOS assortie au thème.

Modèles Gemini : principal `gemini-flash-latest` (`GEMINI_MODEL`), repli
automatique sur `gemini-flash-lite-latest` (`GEMINI_FALLBACK_MODEL`) si le
principal reste saturé (503 après réessais, ou 429). Bouton « 🎨 Illustrer »
sur une recette : image IA générée uniquement à la demande
(`GEMINI_IMAGE_MODEL`, défaut `gemini-2.5-flash-image`), coût d'une
génération d'image sur la clé utilisée, image compressée conservée avec la
recette enregistrée. Icône PWA dessinée en vectoriel : après mise à jour,
supprimer puis réinstaller la PWA sur l'écran d'accueil iPhone pour que
iOS reprenne la nouvelle icône.

Les données locales historiques (inventaire, recettes, thème, clé Gemini
personnelle, envie) sont conservées telles quelles : mêmes clés
`localStorage`, aucune migration destructive. Un utilisateur déjà connecté
ne revoit pas l'onboarding ; seul le choix du modèle lui est demandé une
fois. Export/import des données dans les réglages (sans la clé Gemini).

### Modèles Thermomix — hypothèses

- **TM7** : tous les modes connus (manual, dough, browning, steaming,
  turbo, rice_cooker, warm_up, blend), rissolage jusqu'à 160 °C.
- **TM6** : modes guidés Cookidoo sans le rissolage libre (`browning`
  exclu, hypothèse conservatrice : le mode haute température du TM6 est
  réservé aux recettes guidées Cookidoo) ; validation MCP avec
  `device=TM6`, création Cookidoo `tools=["TM6"]`, annotations complètes.
- **TM31** : réglages classiques uniquement (manual ≤ 120 °C/Varoma,
  dough, turbo). Le MCP ne connaît pas ce modèle : validation locale
  seulement. Création Cookidoo `tools=["TM31"]`, réglages écrits en texte
  dans les étapes, sans annotation de réglage ; les liens ingrédients sont
  tentés, avec repli automatique en texte seul (et avertissement) si
  Cookidoo les refuse pour ce modèle. **Non vérifié en réel** : à valider
  sur un compte avec une recette TM31.

## Architecture

```text
Téléphone / desktop (VPN Tailscale actif)
  → https://q1.<tailnet>.ts.net        (Tailscale Serve, HTTPS, tailnet only)
      → 127.0.0.1:18080 sur q1
          └─ conteneur app (FastAPI : front statique + API, clé Gemini serveur)
               ├─→ réseau interne Docker uniquement, jeton Bearer
               │    └─ conteneur cookidoo-mcp (image officielle épinglée 2.3.1,
               │       aucun port publié, identifiants Cookidoo hors repo)
               └─→ cookidoo.fr en session web cookie (écriture des recettes,
                   PATCH partiels comme l'éditeur officiel)
```

- Auth : le tailnet d'abord, puis deux modes. Mot de passe personnel unique
  (cookie de session HttpOnly/Secure/SameSite) : accès complet, clé Gemini du
  serveur et compte Cookidoo. Ou clé Gemini personnelle fournie par
  l'utilisateur (en-tête `X-Gemini-Api-Key`, stockée uniquement dans son
  navigateur, jamais stockée ni journalisée côté serveur) : génération
  uniquement, sur son quota ; les routes Cookidoo restent réservées à la
  session mot de passe.
- Aucun port ouvert sur Internet, jamais de Tailscale Funnel.
- Inventaire et recettes sauvegardées : `localStorage` du navigateur pour
  cette phase. Synchro serveur (SQLite + volume) prévue en phase 2.

## Installation sur q1

Prérequis : Docker + Compose, Tailscale connecté, `git`, `curl`, `flock`.

```bash
# 1. Cloner (repo public, aucun identifiant requis)
sudo mkdir -p /opt/thermo-frigo
sudo chown "$USER" /opt/thermo-frigo
git clone https://github.com/quentin-desbin/thermo-frigo.git /opt/thermo-frigo/repo
cd /opt/thermo-frigo/repo

# 2. Créer le répertoire privé des secrets (hors repo)
mkdir -p /opt/thermo-frigo/private
chmod 700 /opt/thermo-frigo/private
cd /opt/thermo-frigo/private

# 3. Créer chaque secret (sans retour à la ligne superflu)
umask 077
printf '%s' 'TA_CLE_GEMINI'            > gemini_api_key
printf '%s' 'TON_MOT_DE_PASSE_APP'     > app_password
openssl rand -hex 32                   > session_secret
openssl rand -hex 32                   > mcp_token
printf '%s' 'ton-email-cookidoo'       > cookidoo_email
printf '%s' 'ton-mot-de-passe-cookidoo-unique' > cookidoo_password
cat > cookidoo.env <<EOF
COOKIDOO_EMAIL=ton-email-cookidoo
COOKIDOO_PASSWORD=ton-mot-de-passe-cookidoo-unique
COOKIDOO_MCP_TOKEN=$(cat mcp_token)
EOF
chmod 644 gemini_api_key app_password session_secret mcp_token cookidoo_email cookidoo_password
chmod 600 cookidoo.env
```

Notes secrets :

- Les six fichiers lus par l’app sont en `644` : le conteneur tourne en
  utilisateur non-root (uid 10001) et Compose monte les secrets tels quels,
  en `600` il ne peut pas les lire (`missing_secrets` dans `/healthz`).
  La protection sur l’hôte vient du répertoire `private/` en `700`, qui
  bloque tout autre utilisateur de q1. `cookidoo.env` reste en `600` car
  c’est Compose, avec ton utilisateur, qui le lit.

- `cookidoo.env` : **aucun guillemet** autour des valeurs (Docker les prend
  littéralement). Le jeton doit être identique à celui du fichier `mcp_token`.
- `cookidoo_email` / `cookidoo_password` : mêmes valeurs que dans
  `cookidoo.env`, mais en fichiers secrets pour l'app. Ils servent à
  l'écriture des recettes en session web : constaté le 2026-12-27, le PATCH
  complet du MCP (`upload_custom_recipe`) est refusé en 400 par
  cookidoo.fr (recettes créées vides), alors que les PATCH partiels de
  l'éditeur web, en session cookie, passent. L'app réplique donc l'éditeur
  (`backend/cookidoo_web.py`) ; le MCP garde recherche et validation TM7.
- Mot de passe Cookidoo **unique**, dédié à ce compte (pas de réutilisation).
- Ne jamais committer ces fichiers : `.gitignore`/`.dockerignore` les couvrent,
  et ils vivent hors du checkout de toute façon.

```bash
# 4. Premier démarrage
# L'image app est privée sur GHCR : connexion unique avec un PAT classique
# GitHub limité à read:packages (créé dans GitHub > Settings > Developer
# settings, jamais dans le chat ni dans le repo) :
#   echo <PAT> | docker login ghcr.io -u quentin-desbin --password-stdin
# Vérifier ensuite dans GitHub > Packages > thermo-frigo que la visibilité
# est bien "Private" (défaut à la première publication, ne jamais passer
# en public : le passage public est irréversible).
cd /opt/thermo-frigo/repo
docker compose pull app
docker compose up -d
# Sans accès au registre, build local de secours :
# docker compose -f compose.yaml -f compose.build.yaml up -d --build
curl -fsS http://127.0.0.1:18080/healthz

# 5. Exposer via Tailscale Serve (tailnet uniquement, jamais Funnel)
# Sous un chemin dédié, pour laisser la racine du tailnet libre :
tailscale serve --bg --set-path /thermo-frigo 18080
tailscale serve status

# 6. Vérifier qu'aucun port applicatif n'écoute sur l'interface publique
ss -tlnp | grep 18080   # doit montrer 127.0.0.1:18080 uniquement
```

Ouvre ensuite `https://q1.<ton-tailnet>.ts.net/thermo-frigo/` depuis ton téléphone, VPN
Tailscale actif, et connecte-toi avec le mot de passe de l'app.

**ACL Tailscale** : vérifie que seuls tes appareils peuvent joindre q1 sur ce
service. Serve ne contourne pas les ACL, mais ne les remplace pas non plus.

## Déploiement / mise à jour (manuel, mode pull)

Pas de runner GitHub self-hosted (repo public), pas de timer : q1 tire les
mises à jour quand tu le décides, en une commande SSH.

```bash
ssh q1 bash /opt/thermo-frigo/repo/deploy.sh
```

L'image app est construite par la CI GitHub (runners hébergés) à chaque push
sur `main` et publiée en **privé** sur GHCR (`latest` + `sha-<commit>`).
`deploy.sh` : verrou anti-double-déploiement, refus si checkout sale ou
branche ≠ `main`, `git fetch` + fast-forward de `main`, `docker compose pull`
(app + MCP) + `up -d` sans build sur q1, healthcheck `/healthz`,
**rollback automatique** à l'image précédente si le healthcheck échoue.

Rollback manuel si besoin :

```bash
cd /opt/thermo-frigo/repo
git log --oneline -5
THERMOFRIGO_TAG=sha-<commit-précédent> docker compose up -d app
```

Attention : après un rollback manuel, le checkout n'est plus sur le dernier
`main` ; le prochain `deploy.sh` le remettra à jour en fast-forward.

## Rotation des secrets

1. Remplacer le fichier concerné dans `/opt/thermo-frigo/private/`
   (pour le jeton MCP : mettre à jour `mcp_token` **et** `cookidoo.env` ;
   pour le mot de passe Cookidoo : `cookidoo_password` **et** `cookidoo.env`).
2. `cd /opt/thermo-frigo/repo && docker compose up -d --force-recreate`
3. Vérifier `/healthz` et une recherche Cookidoo.

## Sauvegarde

À sauvegarder, chiffré et hors de q1 : le répertoire
`/opt/thermo-frigo/private/` (secrets). Le code est sur GitHub. L'inventaire
étant en `localStorage`, exporte-le depuis le navigateur si tu y tiens
(phase 2 : volume SQLite à inclure dans la sauvegarde).

Restauration : réinstaller q1 (étapes ci-dessus), restaurer `private/`
avec les permissions `700` (répertoire), `644` (secrets app) et `600` (`cookidoo.env`), `docker login ghcr.io` puis `docker compose pull app && docker compose up -d`,
`tailscale serve --bg --set-path /thermo-frigo 18080`.

## Développement local

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env   # remplir, jamais committer
python -m pytest -q    # Gemini et MCP mockés, aucun appel réel
```

CI : GitHub Actions sur runners hébergés uniquement (tests + validation
Compose + publication de l'image privée GHCR sur `main`). Aucun déploiement
depuis la CI : q1 tire l'image quand tu lances `deploy.sh`.

## Limites connues

- Le MCP Cookidoo et le client d'écriture maison utilisent l'API privée de
  Cookidoo, non officielle : elle peut casser à chaque changement du site,
  et son usage peut être contraire aux conditions de Cookidoo. À tes risques.
- Écriture Cookidoo : session web cookie + PATCH partiels comme l'éditeur
  officiel, car le PATCH complet du MCP est refusé en 400 par cookidoo.fr
  (constaté le 2026-12-27 sur compte fr-FR). Si Cookidoo change son login
  ou son éditeur, la création cassera proprement avec un message en français
  et l'identifiant du brouillon éventuel, sans doublon silencieux.
- Accès uniquement VPN Tailscale actif ; q1 en panne = app en panne.
- La connexion Cookidoo depuis l'IP de q1 est à valider au premier déploiement.
- Modèles TM6/TM31 : génération et création paramétrées, mais seul le TM7
  a été vérifié en réel sur Cookidoo (voir hypothèses ci-dessus).
- Chaque clic « Créer dans Cookidoo » crée une nouvelle recette (pas de
  déduplication) : le récapitulatif de confirmation est là pour ça.

## Disclaimer

*ThermoFrigo TM7 is an independent, community-made companion tool and is not
affiliated with, endorsed, or sponsored by Vorwerk or Cookidoo®.*

## Renommage thermo-frigo → Cookly (checklist)

Préparé sur la branche `mobile-refonte`, à exécuter dans cet ordre :

1. Merger `mobile-refonte` dans `main` : la CI publie `ghcr.io/quentin-desbin/cookly`.
2. GitHub > profil > Packages > `cookly` : passer la visibilité en **privé**
   (un package publié depuis un repo public hérite d'un accès public).
3. Sur q1 : `bash /opt/thermo-frigo/repo/deploy.sh`, vérifier l'app.
4. Renommer le repo GitHub `thermo-frigo` → `cookly` (Settings) ;
   l'ancienne URL redirige, q1 continue de puller. Mettre à jour le remote
   local quand on veut : `git remote set-url origin https://github.com/quentin-desbin/cookly.git`.
5. Supprimer l'ancien package GHCR `thermo-frigo` (seulement après l'étape 3 validée).
6. Optionnel, plus tard : déplacer `/opt/thermo-frigo` vers `/opt/cookly`
   (secrets compris, permissions 700/644/600 à préserver) et le chemin
   Tailscale Serve `/thermo-frigo` vers `/cookly` (réinstallation PWA requise).
