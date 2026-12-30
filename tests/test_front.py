"""Front-end wiring: every DOM id the JS looks up must exist in the HTML.

Regression guard: the login/search/create modals once shipped with JS
handlers but no matching markup, so the buttons threw TypeErrors.
"""

import re
from pathlib import Path

INDEX = Path(__file__).resolve().parent.parent / "index.html"


def test_all_js_element_ids_exist():
    html = INDEX.read_text(encoding="utf-8")
    present = set(re.findall(r'id="([^"]+)"', html))
    looked_up = set(re.findall(r"getElementById\('([^']+)'\)", html))
    modals = set(re.findall(r"(?:openModal|closeModal)\('([^']+)'\)", html))
    assert looked_up <= present, f"missing element ids: {sorted(looked_up - present)}"
    assert modals <= present, f"missing modal ids: {sorted(modals - present)}"


def test_no_manual_cookidoo_export_left():
    html = INDEX.read_text(encoding="utf-8").lower()
    assert "bookmarklet" not in html
    assert "export cookidoo" not in html
    assert "modal-cookidoo-export" not in html
    # La création/recherche directe, elle, reste.
    assert "chercher sur cookidoo" in html
    assert "créer dans cookidoo" in html


def test_login_mot_de_passe_seul():
    html = INDEX.read_text(encoding="utf-8")
    assert 'id="loginSecret"' in html
    assert 'id="mode-key"' not in html
    assert "X-Gemini-Api-Key" not in html
    assert "imageAvailable" in html  # bouton Illustrer conditionné
    assert "thermofrigo_tm7_apikey_v1" in html  # purge de l'ancienne clé


def test_mobile_refonte_wiring():
    html = INDEX.read_text(encoding="utf-8")
    # Onboarding 4 écrans + choix du modèle, barre haute/basse, wizard.
    for screen in ("s-on1", "s-on2", "s-on-model", "s-login", "s-w1", "s-w2",
                   "s-w3", "s-fridge", "s-recipes", "s-settings"):
        assert f'id="{screen}"' in html, screen
    for device in ("TM7", "TM6", "TM31"):
        assert device in html
    assert 'id="topbar"' in html and 'id="bottomnav"' in html
    assert "Ton frigo décide" in html
    # Ajout à la volée en premier dans Créer, réglages accessibles.
    assert 'id="quickInput"' in html
    assert "device: state.device" in html
    # Migration : clés historiques conservées.
    for key in ("thermofrigo_tm7_inventory_v1", "thermofrigo_tm7_saved_v1",
                "thermofrigo_tm7_theme_v1", "thermofrigo_tm7_gemini_key_v1",
                "thermofrigo_tm7_craving_v1"):
        assert key in html, key


def test_pwa_status_bar_and_no_zoom():
    html = INDEX.read_text(encoding="utf-8")
    assert "user-scalable=no" in html
    assert "maximum-scale=1.0" in html
    assert "viewport-fit=cover" in html
    assert "black" in html
    assert "safe-area-inset-top" in html
    assert "safe-area-inset-bottom" in html
    assert "gesturestart" in html
    assert "font-size: 16px" in html  # pas de zoom auto iOS sur les champs
    # theme-color suit le fond réel clair/sombre, pas de bandeau blanc.
    assert "#0b1220" in html and "#f6f8f7" in html


def test_iphone_calage_icone_image():
    html = INDEX.read_text(encoding="utf-8")
    # Shell fixe 100dvh : nav visible en Safari comme en PWA.
    assert "position:fixed;top:0;left:0;right:0;height:100dvh" in html
    assert "@media(display-mode:standalone)" in html
    assert "env(safe-area-inset-bottom)" in html
    # Cartes non compressibles (chevauchement À propos) + fondu de scroll.
    assert ".screen>*,.modal>*{flex:none}" in html
    assert "#screens::after" in html
    # Vrais logos Recooka statiques, plus d'icône canvas.
    assert "fillText" not in html and "iconDataUrl" not in html
    assert "assets/icon-apple.png" in html
    assert "icon-apple-180.png" in html and "icon-android.png" in html
    assert "logo-dark.png" in html and "logo-light.png" in html
    assert "maskable" in html
    # Image IA à la demande seulement.
    assert "api/recipe-image" in html and "Illustrer" in html
    assert "compressImage" in html


def test_splashscreen_ouverture():
    html = INDEX.read_text(encoding="utf-8")
    # Overlay présent dès le HTML, ignoré des lecteurs d'écran.
    assert 'id="splash" aria-hidden="true"' in html
    assert 'id="splashLogo"' in html
    # Thème lu en synchrone (clé existante), logo clair si thème clair.
    assert "localStorage.getItem('thermofrigo_tm7_theme_v1') === 'light'" in html
    assert "'/assets/logo-'" in html
    # Durées : minimum anti-flash ~900 ms, plafond de sécurité 3 s.
    assert "900 - (performance.now() - start)" in html
    assert "window.__dismissSplash(); }, 3000)" in html
    # Sortie branchée sur la fin d'init (session vérifiée, 1er écran affiché).
    assert "await initApp();" in html and "__dismissSplash" in html
    # Accessibilité : reduced-motion sans animation ni fondu.
    assert "@media(prefers-reduced-motion:reduce)" in html
    assert "prefers-reduced-motion: reduce" in html
    # Images de lancement iOS : 10 tailles x sombre/clair.
    assert html.count("apple-touch-startup-image") == 20
    assert "splash-dark-1290x2796.png" in html
    assert "splash-light-750x1334.png" in html
