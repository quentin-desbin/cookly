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
