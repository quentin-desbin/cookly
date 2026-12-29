import copy

import pytest

from backend.config import Settings
from backend.models import Recipe

VALID_RECIPE = {
    "title": "Risotto courgettes et lardons",
    "type": "Création sur-mesure",
    "cookidooSearchQuery": "risotto courgettes",
    "description": "Un risotto anti-gaspi.",
    "totalMinutes": 35,
    "activeMinutes": 10,
    "difficulty": "Facile",
    "servings": 4,
    "fridgeUsageSummary": "Utilise les courgettes et les lardons.",
    "ingredients": [
        {"name": "oignon, coupé en deux", "quantity": "1", "inFridge": True},
        {"name": "huile d'olive", "quantity": "20 g", "inFridge": False},
        {"name": "riz arborio", "quantity": "320 g", "inFridge": True},
        {"name": "courgettes en dés", "quantity": "300 g", "inFridge": True},
        {"name": "lardons", "quantity": "150 g", "inFridge": True},
        {"name": "eau", "quantity": "800 g", "inFridge": False},
    ],
    "steps": [
        {
            "instruction": "Mettre l'oignon et l'huile d'olive dans le bol, hacher.",
            "settings": {"mode": "manual", "time": 5, "speed": "5", "reverse": False},
            "ingredientLinks": [
                {"text": "l'oignon", "ingredient": "1 oignon, coupé en deux"},
                {"text": "l'huile d'olive", "ingredient": "20 g huile d'olive"},
            ],
        },
        {
            "instruction": "Ajouter les lardons et rissoler.",
            "settings": {
                "mode": "browning", "time": 300, "temperature": "160", "power": "intense",
            },
            "ingredientLinks": [{"text": "les lardons", "ingredient": "150 g lardons"}],
        },
        {
            "instruction": "Ajouter le riz arborio, les courgettes et l'eau, cuire en sens inverse.",
            "settings": {
                "mode": "manual", "time": 1080, "temperature": "100",
                "speed": "1", "reverse": True,
            },
            "ingredientLinks": [
                {"text": "le riz arborio", "ingredient": "320 g riz arborio"},
                {"text": "les courgettes", "ingredient": "300 g courgettes en dés"},
                {"text": "l'eau", "ingredient": "800 g eau"},
            ],
        },
    ],
    "chefTip": "Servir aussitôt.",
}


@pytest.fixture
def recipe_dict() -> dict:
    return copy.deepcopy(VALID_RECIPE)


@pytest.fixture
def recipe(recipe_dict) -> Recipe:
    return Recipe.model_validate(recipe_dict)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        app_password="mot-de-passe-test",
        session_secret="secret-session-test",
        gemini_api_key="cle-test",
        gemini_model="gemini-2.5-flash",
        mcp_url="http://cookidoo-mcp:8000/mcp",
        mcp_token="jeton-test-0123456789-0123456789-ab",
        cookie_secure=False,
        cookidoo_email="quentin@example.fr",
        cookidoo_password="mot-de-passe-cookidoo-test",
    )
