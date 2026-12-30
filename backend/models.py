"""Canonical recipe model shared by Gemini generation, the front-end and Cookidoo.

The shape mirrors the herp75/mcp-cookidoo recipe schema: steps carry machine
settings and ingredient links, so the TM7 scale triggers in guided cooking.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ThermomixModel = Literal["TM7", "TM6", "TM31"]

# Modes autorisés par modèle, hypothèses conservatrices (voir README) :
# - TM7 : tous les modes connus du code, rissolage haute température inclus.
# - TM6 : modes guidés Cookidoo, sans le rissolage libre du TM7 (le mode
#   haute température du TM6 est réservé aux recettes guidées Cookidoo).
# - TM31 : réglages classiques uniquement (manuel, pétrin, turbo), pas de
#   modes guidés récents, température max 120 °C / Varoma.
DEVICE_MODES: dict[str, frozenset[str]] = {
    "TM7": frozenset({"manual", "dough", "browning", "steaming", "turbo",
                      "rice_cooker", "warm_up", "blend"}),
    "TM6": frozenset({"manual", "dough", "steaming", "turbo",
                      "rice_cooker", "warm_up", "blend"}),
    "TM31": frozenset({"manual", "dough", "turbo"}),
}


def validate_recipe_for_device(recipe: "Recipe", device: str) -> None:
    """Rejette les réglages impossibles sur le modèle choisi."""
    allowed = DEVICE_MODES.get(device)
    if allowed is None:
        raise ValueError(f"Modèle Thermomix inconnu : {device!r}")
    for step in recipe.steps:
        if step.settings is not None and step.settings.mode not in allowed:
            raise ValueError(
                f"Mode {step.settings.mode} non disponible sur {device}"
            )


Speed = Literal[
    "soft", "0.5", "1", "1.5", "2", "2.5", "3", "3.5", "4", "4.5", "5",
    "5.5", "6", "6.5", "7", "7.5", "8", "8.5", "9", "9.5", "10",
]
Temperature = Literal[
    "37", "40", "45", "50", "55", "60", "65", "70", "75", "80",
    "85", "90", "95", "98", "100", "105", "110", "115", "120",
]
BrowningTemperature = Literal["140", "145", "150", "155", "160"]


class _Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ManualSettings(_Settings):
    mode: Literal["manual"] = "manual"
    time: int = Field(ge=1, le=99 * 60)
    temperature: Temperature | None = None
    speed: Speed
    reverse: bool = False

    @model_validator(mode="after")
    def _tm7_limits(self) -> "ManualSettings":
        # TM7: no Varoma temperature in manual mode (steaming mode instead),
        # and speed is capped at 6 when heating.
        if self.temperature is not None and self.speed not in (
            "soft", "0.5", "1", "1.5", "2", "2.5", "3", "3.5", "4", "4.5", "5", "5.5", "6",
        ):
            raise ValueError("Vitesse limitée à 6 avec chauffage sur TM7")
        return self


class DoughSettings(_Settings):
    mode: Literal["dough"]
    time: int = Field(ge=1, le=20 * 60)


class BrowningSettings(_Settings):
    mode: Literal["browning"]
    time: int = Field(ge=1, le=30 * 60)
    temperature: BrowningTemperature
    power: Literal["gentle", "intense"]


class SteamingSettings(_Settings):
    mode: Literal["steaming"]
    time: int = Field(ge=1, le=99 * 60)
    speed: Literal["soft", "0.5", "1", "1.5", "2", "2.5", "3", "3.5", "4", "4.5", "5"]
    reverse: bool = False
    accessory: Literal["varoma", "simmering_basket", "varoma_and_simmering_basket"] = "varoma"


class TurboSettings(_Settings):
    mode: Literal["turbo"]
    time: Literal[0.5, 1, 2]
    pulses: int = Field(default=1, ge=1, le=9)


class RiceCookerSettings(_Settings):
    mode: Literal["rice_cooker"]


class WarmUpSettings(_Settings):
    mode: Literal["warm_up"]
    temperature: Literal["37", "40", "45", "50", "55", "60", "65", "70", "75", "80", "85", "90"]
    speed: Speed


class BlendSettings(_Settings):
    mode: Literal["blend"]
    time: int = Field(ge=10, le=5 * 60)
    speed: Literal["6", "6.5", "7", "7.5", "8"]


StepSettings = Annotated[
    ManualSettings | DoughSettings | BrowningSettings | SteamingSettings
    | TurboSettings | RiceCookerSettings | WarmUpSettings | BlendSettings,
    Field(discriminator="mode"),
]


class Ingredient(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    quantity: str = Field(min_length=1, max_length=60)
    in_fridge: bool = Field(default=False, alias="inFridge")

    @property
    def line(self) -> str:
        """Ingredient line exactly as it appears in the Cookidoo list."""
        return f"{self.quantity.strip()} {self.name.strip()}".strip()


class IngredientLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=120)
    ingredient: str = Field(min_length=1, max_length=200)


class RecipeStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instruction: str = Field(min_length=1, max_length=1000)
    settings: StepSettings | None = None
    ingredient_links: list[IngredientLink] = Field(default_factory=list, alias="ingredientLinks")

    @model_validator(mode="after")
    def _links_in_text(self) -> "RecipeStep":
        for link in self.ingredient_links:
            if link.text not in self.instruction:
                raise ValueError(f"Lien ingrédient absent du texte de l'étape : {link.text!r}")
        return self


# Measured quantities in step text: "600 g", "1,5 kg", "250 ml", "2 c. à soupe".
_QUANTITY_RE = re.compile(
    r"\d+(?:[.,]\d+)?\s*(?:kg|g|mg|ml|cl|dl|l|c\.\s*à\s*(?:soupe|café|thé))\b",
    re.IGNORECASE,
)


class Recipe(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    title: str = Field(min_length=1, max_length=200)
    type: str = Field(default="Création sur-mesure", max_length=60)
    cookidoo_search_query: str = Field(default="", alias="cookidooSearchQuery", max_length=200)
    description: str = Field(default="", max_length=1000)
    total_minutes: int = Field(alias="totalMinutes", ge=1, le=30 * 24 * 60)
    active_minutes: int = Field(alias="activeMinutes", ge=1, le=30 * 24 * 60)
    difficulty: str = Field(default="Facile", max_length=60)
    servings: int = Field(default=4, ge=1, le=20)
    fridge_usage_summary: str = Field(default="", alias="fridgeUsageSummary", max_length=500)
    ingredients: list[Ingredient] = Field(min_length=1, max_length=40)
    steps: list[RecipeStep] = Field(min_length=1, max_length=30)
    chef_tip: str = Field(default="", alias="chefTip", max_length=500)

    @model_validator(mode="after")
    def _coherence(self) -> "Recipe":
        if self.active_minutes > self.total_minutes:
            raise ValueError("Le temps actif ne peut pas dépasser le temps total")
        lines = [ing.line for ing in self.ingredients]
        if len(set(lines)) != len(lines):
            raise ValueError("Ingrédients en double dans la liste")
        linked: set[str] = set()
        for step in self.steps:
            for link in step.ingredient_links:
                if link.ingredient not in lines:
                    raise ValueError(f"Ingrédient lié absent de la liste : {link.ingredient!r}")
                linked.add(link.ingredient)
        missing = [line for line in lines if line not in linked]
        if missing:
            # Non-negotiable: every ingredient must be linked to a step so the
            # TM7 scale triggers in guided cooking.
            raise ValueError(f"Ingrédients non liés à une étape : {missing}")
        # Reverse check: a measured quantity written in a step (e.g.
        # "600 g d'eau") must belong to a linked ingredient, otherwise the
        # scale never triggers for it. Gemini likes to omit water and other
        # staples from the ingredient list while still dosing them in steps.
        for step in self.steps:
            covered: list[tuple[int, int]] = []
            for link in step.ingredient_links:
                for needle in (link.text, link.ingredient):
                    start = step.instruction.find(needle)
                    if start >= 0:
                        covered.append((start, start + len(needle)))
            for match in _QUANTITY_RE.finditer(step.instruction):
                if not any(s <= match.start() < e for s, e in covered):
                    raise ValueError(
                        "Quantité dans une étape sans ingrédient lié "
                        f"(ajoute-la à la liste et lie-la) : {match.group(0)!r} "
                        f"dans {step.instruction!r}"
                    )
        return self

    # -- conversions -------------------------------------------------------

    def to_cookidoo_args(self, device: str = "TM7") -> dict:
        """Arguments for the MCP generate_recipe_structure tool."""
        steps: list = []
        for step in self.steps:
            if step.settings is None and not step.ingredient_links:
                steps.append(step.instruction)
                continue
            text = step.instruction
            settings = []
            if step.settings is not None:
                if "{settings}" not in text:
                    text = f"{text.rstrip('. ')} {{settings}}."
                settings = [step.settings.model_dump(exclude_none=True)]
            steps.append(
                {
                    "text": text,
                    "settings": settings,
                    "ingredients": [link.model_dump() for link in step.ingredient_links],
                }
            )
        args: dict = {
            "name": self.title,
            "ingredients": [ing.line for ing in self.ingredients],
            "steps": steps,
            "servings": self.servings,
            "prep_time": self.active_minutes,
            "total_time": self.total_minutes,
            "device": device,
        }
        if self.chef_tip:
            args["hints"] = [self.chef_tip]
        return args

    def to_front(self, recipe_id: str, device: str = "TM7") -> dict:
        """Shape expected by the existing single-page front-end."""
        return {
            "id": recipe_id,
            "device": device,
            "title": self.title,
            "type": self.type,
            "cookidooSearchQuery": self.cookidoo_search_query or self.title,
            "description": self.description,
            "totalTime": f"{self.total_minutes} min",
            "activeTime": f"{self.active_minutes} min",
            "difficulty": self.difficulty,
            "servings": f"{self.servings} portions",
            "fridgeUsageSummary": self.fridge_usage_summary,
            "ingredients": [
                {"name": i.name, "quantity": i.quantity, "inFridge": i.in_fridge}
                for i in self.ingredients
            ],
            "steps": [
                {
                    "stepNumber": n,
                    "instruction": step.instruction,
                    **_front_settings(step.settings),
                }
                for n, step in enumerate(self.steps, 1)
            ],
            "chefTip": self.chef_tip,
            # Canonical payload, sent back verbatim on Cookidoo creation.
            "canonical": self.model_dump(by_alias=True),
        }


def _front_settings(settings: StepSettings | None) -> dict:
    if settings is None:
        return {"tmTime": "-", "tmTemp": "-", "tmReverse": False, "tmSpeed": "-", "accessory": ""}
    mode = settings.mode
    if mode == "manual":
        return {
            "tmTime": _fmt_time(settings.time),
            "tmTemp": f"{settings.temperature}°C" if settings.temperature else "-",
            "tmReverse": settings.reverse,
            "tmSpeed": "Vit. mijotage" if settings.speed == "soft" else f"Vit. {settings.speed}",
            "accessory": "",
        }
    if mode == "dough":
        return {"tmTime": _fmt_time(settings.time), "tmTemp": "-", "tmReverse": False,
                "tmSpeed": "Mode Pétrin", "accessory": ""}
    if mode == "browning":
        return {"tmTime": _fmt_time(settings.time), "tmTemp": f"{settings.temperature}°C",
                "tmReverse": False, "tmSpeed": "Mode Rissolage", "accessory": ""}
    if mode == "steaming":
        return {"tmTime": _fmt_time(settings.time), "tmTemp": "Varoma",
                "tmReverse": settings.reverse,
                "tmSpeed": "Vit. mijotage" if settings.speed == "soft" else f"Vit. {settings.speed}",
                "accessory": "Ensemble Varoma" if "varoma" in settings.accessory else "Panier cuisson"}
    if mode == "turbo":
        return {"tmTime": f"{settings.time} sec", "tmTemp": "-", "tmReverse": False,
                "tmSpeed": "Mode Turbo", "accessory": ""}
    if mode == "rice_cooker":
        return {"tmTime": "-", "tmTemp": "-", "tmReverse": False,
                "tmSpeed": "Mode Rice cooker", "accessory": ""}
    if mode == "warm_up":
        return {"tmTime": "-", "tmTemp": f"{settings.temperature}°C", "tmReverse": False,
                "tmSpeed": "Vit. mijotage" if settings.speed == "soft" else f"Vit. {settings.speed}",
                "accessory": ""}
    # blend
    return {"tmTime": _fmt_time(settings.time), "tmTemp": "-", "tmReverse": False,
            "tmSpeed": f"Vit. {settings.speed}", "accessory": ""}


def _fmt_time(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds} sec"
    minutes, rest = divmod(seconds, 60)
    return f"{minutes} min" if rest == 0 else f"{minutes} min {rest} sec"
