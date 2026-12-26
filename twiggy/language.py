"""Extract food preferences only. This module has no tool or checkout privileges."""
import os
import re
from typing import Literal

import httpx
from pydantic import Field, ValidationError

from .catalog import (
    ALIASES,
    ALLERGENS,
    DISHES,
    RESTAURANTS,
    Diet,
    Model,
    Price,
    Spice,
    normalize,
)

NUMBERS = dict(one=1, two=2, three=3, four=4, five=5, six=6, seven=7, eight=8,
               nine=9, ten=10, ek=1, do=2, teen=3, chaar=4, paanch=5, das=10)
COUNT = r"(?:\d{1,3}|" + "|".join(NUMBERS) + ")"
FOOD = {w for d in DISHES.values() for w in d.name.lower().split(" (")[0].split()}
FOOD -= {"veg", "dum", "hyderabadi"}
CUISINES = sorted({r.cuisine for r in RESTAURANTS.values()})
ALLERGY_WORDS = sorted({*ALLERGENS, *ALIASES, "nut", "nuts"}, key=len, reverse=True)
AL = r"(?:" + "|".join(ALLERGY_WORDS) + r")"


def number(text):
    return int(text) if text.isdigit() else NUMBERS[text]


def clean(text):
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text.lower())
    text = re.sub(r"\bnon[- ]?veg(?:etarian)?\b", "nonveg", text)
    text = re.sub(r"\btree[ -]nuts?\b", "tree_nut", text)
    text = re.sub(r"\bpeanut[ -]oil\b", "peanut_oil", text)
    text = re.sub(r"\bsoy[ -]sauce\b", "soy_sauce", text)
    text = re.sub(r"\begg[ -](white|yolk)\b", r"egg_\1", text)
    text = re.sub(r"\b(?:biryani[s]?|biriyani|briyani)\b", "biryani", text)
    text = re.sub(r"\b(dosa|idli|paratha|roll|sambar|dessert|vada)s\b", r"\1", text)
    text = re.sub(r"\b(?:teekha|tikha|teekhi|tikhi)\b", "spicy", text)
    return re.sub(r"\s+", " ", text).strip(" .!?")


class Preference(Model):
    query: str = Field(default="", max_length=80)
    cuisine: str | None = Field(default=None, max_length=35)
    diet: Diet | None = None
    exclude_allergens: list[str] = Field(default_factory=list, max_length=12)
    max_total: Price | None = None
    max_eta_minutes: int | None = Field(default=None, ge=0, le=600)
    min_spice: Spice = 0
    max_spice: Spice = 5
    min_rating: float = Field(default=0, ge=0, le=5)
    quantity: int = Field(default=1, ge=1, le=50)
    sort_by: Literal["rating", "eta", "price"] = "rating"


class Plan(Preference):
    restaurant_id: str | None = None
    question: str | None = None
    language: str = "en"
    explicit: bool = False
    meat_only: bool = False
    light: bool = False
    browse: bool = False


def local(text: str) -> Plan:
    t = clean(text)
    plan = Plan()
    if re.search(r"\b(mujhe|chahiye|karo|bhai|bina|manga|lao|dikhao|andar|dedo)\b", t):
        plan.language = "hi"
    if (re.search(r"\b(?:show|list|options|suggest|recommendations|dikhao|browse|find|menu|compare)\b", t)
            and not re.search(r"\b(?:add|buy|put .+ in (?:my |the )?cart)\b", t)):
        plan.browse = True
    if re.search(r"\b(?:do not|don.t|dont|never) (?:add|order|buy|place)\b", t):
        plan.browse = True
    if re.search(r"\b(vegan|sesame|mustard|celery|lupin|sulphite|fish allergy|onion|garlic)\b", t):
        plan.question = "I can't verify that ingredient or diet from this menu. Which supported filter should I use?"
        return plan
    excluded = []
    # Parse negative phrases before looking for food names, including a short list.
    def take(match):
        excluded.extend(re.findall(r"\b" + AL + r"\b", match.group()))
        return " "
    t = re.sub(r"\b(?:no|avoid|without|allergic to|bina|exclude|allergy to|free of)\s+" +
               AL + r"\b(?:(?:\s*(?:,|and|or|/)\s*)"+AL+r"\b)*", take, t)
    t = re.sub(r"\b"+AL+r"[- ](?:free|allergy|nahi|mat)\b", take, t)
    if re.search(r"\bno (?!spic|chilli|chili|mirch|extra|nonveg|more than|need|budget|preference|limit)\w", t):
        plan.question = "I can’t verify that exclusion. Which menu allergen should I check?"
        return plan
    plan.exclude_allergens = normalize(excluded)
    if re.search(r"\b(allergic|allergies|allergy|bina)\b", t) or re.search(
        r"\b(?:without|avoid|exclude|free of)\s+(?!spic|chilli|chili|mirch|extra|oil|salt|sugar)\w", t
    ):
        plan.question = "Which allergen should I exclude? I can check dairy, egg, gluten, peanuts, tree nuts, shellfish and soy."
        return plan
    plan.meat_only = "nonveg" in t and not re.search(r"\bno nonveg\b", t)
    plan.light = bool(re.search(r"\b(light|breakfast|snack|halka)\b", t))
    if re.search(r"\bjain\b", t):
        plan.diet = "jain"
    elif re.search(r"\b(?:veg|vegetarian|meatless|pure veg|no nonveg)\b", t):
        plan.diet = "veg"
    elif "eggetarian" in t:
        plan.diet = "eggetarian"
    # Handle spice negations before positive spice keywords so "not very spicy" never becomes min_spice=4.
    spice_negation = (
        r"\b(?:extra\s+mild|mild(?:ly)?|less\s+spic(?:y|e|es)?|not\s+(?:too\s+|very\s+|really\s+|so\s+|that\s+)?spic(?:y|e|es)?|"
        r"nothing\s+too\s+spic(?:y|e)?|don'?t\s+(?:make\s+it\s+)?(?:too\s+|very\s+)?spic(?:y|e)?|"
        r"no\s+(?:extra\s+)?(?:spic(?:y|e|es)?|chilli|chili|mirch)|without\s+(?:extra\s+)?(?:spic(?:y|e|es)?|chilli|chili|mirch)|"
        r"avoid\s+(?:extra\s+)?(?:spic(?:y|e|es)?|chilli|chili|mirch)|non[- ]?spicy|zero\s+spice|low\s+spic(?:y|e)?|"
        r"kam\s+spicy|kam\s+mirch|mirch\s+kam|bina\s+mirch|spicy\s+nahi)\b"
    )
    if re.search(spice_negation, t):
        plan.max_spice = 2
    elif re.search(r"\b(spicy|hot|chatpata|masaledar)\b", t):
        plan.min_spice = 4 if re.search(r"\b(very|extra|super)\b", t) else 3
    if re.search(r"\b(?:cheap|cheapest|sasta|sasti|affordable|lowest)\b", t):
        plan.sort_by = "price"
    elif re.search(r"\b(?:quick|fast|quickest|fastest|jaldi|asap)\b", t):
        plan.sort_by = "eta"
    eta = re.search(r"\b(\d+)\s*(?:minutes?|mins?|minut|minute|m)\b", t)
    if eta:
        plan.max_eta_minutes = int(eta[1])
        t = t.replace(eta.group(), " ")
    if "half an hour" in t:
        plan.max_eta_minutes = 30
    rating = re.search(r"\b([1-5](?:\.\d)?)\s*(?:\+|stars?|rated|rating)", t)
    if rating:
        plan.min_rating = float(rating[1])
        t = t.replace(rating.group(), " ")
    money = re.search(r"(?:under|below|within|up to|budget(?: of)?|max(?:imum)?|less than|at most|no more than|<=?)\s*(?:₹|rs\.?|inr)?\s*(\d+)\b", t)
    money = money or re.search(r"(?:₹|rs\.?|inr)\s*(\d+)\b|\b(\d+)\s*(?:rupees|bucks|ke andar|tak|rupaye)", t)
    if money:
        plan.max_total = int(money[1] or money[2])
        if (money[0].startswith(("under", "below", "less than"))
                or (money[0].startswith("<") and not money[0].startswith("<="))) and plan.max_total:
            plan.max_total -= 1
        t = t.replace(money[0], " ")
    kitchen = next((r for r in RESTAURANTS.values() if re.search(
        r"\b(?:" + re.escape(r.name.lower()) + "|" + r.id.lower() + r")\b", t)), None)
    if kitchen:
        plan.restaurant_id = kitchen.id
        if t.strip(" ?.!") in (kitchen.name.lower(), kitchen.id.lower()) or "menu" in t.split():
            plan.browse = True
        t = t.replace(kitchen.name.lower(), "").replace(kitchen.id.lower(), "")
    elif re.search(r"\bfrom\s+[a-z ]+\d+\b", t):
        plan.question = "I couldn't find that restaurant in the catalogue. Which other kitchen should I check?"
        return plan
    qty = re.search(r"\b(?:for|order|add|get|bring|send|mujhe)\s+("+COUNT+r")\b", t)
    qty = qty or re.search(r"\b("+COUNT+r")\s+(?:(?:plates?|portions?)\b|(?:"+"|".join(sorted(FOOD))+r"|veg|spicy|jain)\b)", t)
    if qty:
        plan.quantity = number(qty[1])
    if re.search(r"\b(dessert|sweet|meetha|mithai)\b", t):
        plan.cuisine = "Desserts"
        t = re.sub(r"\b(dessert|sweet|meetha|mithai)\b", " ", t)
    for c in CUISINES:
        if c not in ("Desserts", "Biryani") and c.lower() in t:
            plan.cuisine = c
            t = t.replace(c.lower(), " ")
    dish_id = re.search(r"\bd\d{4}\b", t)
    words = [w for w in re.findall("[a-z]+", t) if w in FOOD]
    if dish_id:
        plan.query = dish_id[0].upper()
    else:
        plan.query = " ".join(dict.fromkeys(words))
    if re.search(r"\b(pizza|burger|pasta|sushi|sandwich|taco|coffee|soup|momos?|cake|tea)\b", t):
        plan.question = "That dish isn't in this catalogue. Would you like to see local options?"
    plan.explicit = bool(plan.meat_only or plan.query or plan.cuisine or plan.restaurant_id or plan.min_spice
                         or plan.max_spice < 5 or plan.diet or plan.max_total is not None
                         or plan.max_eta_minutes or plan.sort_by != "rating" or plan.min_rating
                         or re.search(r"\b(lunch|dinner|breakfast|snack|surprise me|food|khana)\b", t))
    return plan


async def understand(text, usage):
    plan = local(text)
    if plan.question or re.search(r"\bd\d{4}\b",clean(text)) or not all(os.getenv(k) for k in ("MODEL_NAME", "MODEL_URL", "MODEL_KEY")):
        return plan
    # The only function the optional model can select is a typed preference proposal.
    function = {"name": "preferences", "description": "Extract only explicit food constraints.",
                "parameters": Preference.model_json_schema()}
    payload = {
        "model": os.environ["MODEL_NAME"], "temperature": 0,
        "messages": [{"role": "system", "content": (
            "Extract a food search in English from English or Hinglish. Use only dish keywords "
            "in query, empty if vague. Never invent constraints. Cuisines: " + ", ".join(CUISINES)
            + ". Supported allergens: " + ", ".join(sorted(ALLERGENS)))},
            {"role": "user", "content": text}],
        "tools": [{"type": "function", "function": function}],
        "tool_choice": {"type": "function", "function": {"name": "preferences"}},
    }
    usage["attempted"] = True
    try:
        async with httpx.AsyncClient(timeout=6, trust_env=False) as http:
            response = await http.post(os.environ["MODEL_URL"], json=payload,
                headers={"Authorization": "Bearer " + os.environ["MODEL_KEY"]})
            raw = response.raise_for_status().json()
        usage["input"] = raw.get("usage", {}).get("prompt_tokens")
        usage["output"] = raw.get("usage", {}).get("completion_tokens")
        args = raw["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]
        extra = Preference.model_validate_json(args)
        plan.exclude_allergens = normalize(plan.exclude_allergens + extra.exclude_allergens)
        for field in ("max_total", "max_eta_minutes", "max_spice"):
            values = [x for x in (getattr(plan, field), getattr(extra, field)) if x is not None]
            if values:
                setattr(plan, field, min(values))
        plan.min_spice = max(plan.min_spice, extra.min_spice)
        plan.min_rating = max(plan.min_rating, extra.min_rating)
        plan.diet = plan.diet or extra.diet
        plan.cuisine = plan.cuisine or extra.cuisine
        plan.query = plan.query or extra.query
        if plan.quantity == 1:
            plan.quantity = extra.quantity
        if plan.sort_by == "rating":
            plan.sort_by = extra.sort_by
        plan.explicit = bool(plan.explicit or plan.query or plan.cuisine)
        usage["mode"] = "model"
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError, ValidationError):
        usage["mode"] = "fallback"
    return plan
