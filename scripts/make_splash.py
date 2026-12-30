"""Génère les apple-touch-startup-image iOS depuis les logos Recooka.

Usage : python3 scripts/make_splash.py   (nécessite Pillow, dev uniquement)

Produit assets/splash-{dark,light}-<largeur>x<hauteur>.png pour les
tailles iPhone courantes en portrait : fond assorti au thème, logo
complet centré. Les <link> correspondants sont dans index.html.
iOS fige ces images à l'installation de la PWA : après régénération,
supprimer puis réinstaller l'app sur l'écran d'accueil.
"""

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"

# (largeur, hauteur) en pixels physiques, portrait.
SIZES = [
    (1320, 2868),  # iPhone 16 Pro Max
    (1290, 2796),  # iPhone 14/15 Pro Max
    (1284, 2778),  # iPhone 12/13 Pro Max
    (1242, 2688),  # iPhone XS Max / 11 Pro Max
    (1206, 2622),  # iPhone 16 Pro
    (1179, 2556),  # iPhone 14/15/16 Pro
    (1170, 2532),  # iPhone 12/13/14
    (1125, 2436),  # iPhone X / XS / 11 Pro
    (828, 1792),   # iPhone XR / 11
    (750, 1334),   # iPhone SE 2/3, 8
]

THEMES = {
    "dark": ((11, 18, 32), "logo-dark.png"),     # #0b1220
    "light": ((246, 248, 247), "logo-light.png"),  # #f6f8f7
}


def make(theme: str, bg: tuple, logo_name: str, width: int, height: int) -> Path:
    logo = Image.open(ASSETS / logo_name).convert("RGBA")
    target_w = min(int(width * 0.62), logo.width)  # jamais d'upscale
    target_h = round(logo.height * target_w / logo.width)
    logo = logo.resize((target_w, target_h), Image.LANCZOS)
    canvas = Image.new("RGB", (width, height), bg)
    canvas.paste(logo, ((width - target_w) // 2, (height - target_h) // 2), logo)
    out = ASSETS / f"splash-{theme}-{width}x{height}.png"
    # Palette 256 couleurs : deux fois plus léger, aucun banding visible
    # sur fond uni + logo.
    canvas.quantize(colors=256, method=Image.MEDIANCUT).save(out, optimize=True)
    return out


if __name__ == "__main__":
    for theme, (bg, logo_name) in THEMES.items():
        for width, height in SIZES:
            path = make(theme, bg, logo_name, width, height)
            print(f"{path.name}  {path.stat().st_size // 1024} Ko")
