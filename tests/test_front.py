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


def test_login_modal_two_modes():
    html = INDEX.read_text(encoding="utf-8")
    assert 'id="login-password-input"' in html
    assert 'id="login-gemini-key-input"' in html
    assert "X-Gemini-Api-Key" in html
    assert "thermofrigo_tm7_apikey_v1" in html  # purge de l'ancienne clé


def test_pwa_status_bar_and_no_zoom():
    html = INDEX.read_text(encoding="utf-8")
    assert "user-scalable=no" in html
    assert "maximum-scale=1.0" in html
    assert "viewport-fit=cover" in html
    assert "black-translucent" in html
    assert "safe-area-inset-top" in html
    assert "gesturestart" in html
    assert "font-size: 16px" in html  # pas de zoom auto iOS sur les champs
    # theme-color suit le fond réel clair/sombre, pas de bandeau blanc.
    assert "#f8fafc" in html and "#020617" in html
