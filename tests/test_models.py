import pytest
from pydantic import ValidationError

from backend.models import Recipe


def test_valid_recipe_cookidoo_args(recipe):
    args = recipe.to_cookidoo_args()
    assert args["device"] == "TM7"
    assert args["name"] == recipe.title
    assert "320 g riz arborio" in args["ingredients"]
    # Every step carries settings placeholder + ingredient links (TM7 scale).
    for step in args["steps"]:
        assert "{settings}" in step["text"]
        assert step["settings"], step
        assert step["ingredients"], step
    linked = {
        link["ingredient"] for step in args["steps"] for link in step["ingredients"]
    }
    assert linked == set(args["ingredients"])


def test_unlinked_ingredient_rejected(recipe_dict):
    recipe_dict["steps"][2]["ingredientLinks"] = recipe_dict["steps"][2][
        "ingredientLinks"
    ][:2]  # water no longer linked
    with pytest.raises(ValidationError, match="non liés"):
        Recipe.model_validate(recipe_dict)


def test_quantity_in_step_without_ingredient_rejected(recipe_dict):
    # Cas réel TM7 (2026-12-29) : "600 g d'eau" dosés dans l'étape Varoma
    # mais eau absente de la liste, donc balance jamais déclenchée pour elle.
    recipe_dict["ingredients"] = [
        i for i in recipe_dict["ingredients"] if i["name"] != "eau"
    ]
    recipe_dict["steps"][2]["instruction"] = (
        "Ajouter 600 g d'eau dans le bol, puis le riz arborio et les courgettes."
    )
    recipe_dict["steps"][2]["ingredientLinks"] = [
        link
        for link in recipe_dict["steps"][2]["ingredientLinks"]
        if link["ingredient"] != "800 g eau"
    ]
    with pytest.raises(ValidationError, match="sans ingrédient lié"):
        Recipe.model_validate(recipe_dict)


def test_link_text_must_be_in_instruction(recipe_dict):
    recipe_dict["steps"][0]["ingredientLinks"][0]["text"] = "les échalotes"
    with pytest.raises(ValidationError):
        Recipe.model_validate(recipe_dict)


def test_tm7_manual_speed_capped_with_heat(recipe_dict):
    recipe_dict["steps"][2]["settings"]["speed"] = "8"
    with pytest.raises(ValidationError):
        Recipe.model_validate(recipe_dict)


def test_tm7_varoma_temperature_rejected_in_manual(recipe_dict):
    recipe_dict["steps"][2]["settings"]["temperature"] = "varoma"
    with pytest.raises(ValidationError):
        Recipe.model_validate(recipe_dict)


def test_front_shape(recipe):
    front = recipe.to_front("rec_test")
    assert front["totalTime"] == "35 min"
    assert front["servings"] == "4 portions"
    assert front["steps"][2]["tmTemp"] == "100°C"
    assert front["steps"][2]["tmReverse"] is True
    assert front["canonical"]["title"] == recipe.title
