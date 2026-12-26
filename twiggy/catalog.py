"""Read-only v1 catalogue. No free-text restaurant descriptions cross this boundary."""
import json
import math
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DATA = Path(__file__).resolve().parents[1] / "data"
CENTRES = {
    "Bengaluru": (12.9716, 77.5946), "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090), "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707), "Pune": (18.5204, 73.8567),
}
CITY_ALIASES = {
    "bangalore": "Bengaluru", "bengalooru": "Bengaluru", "blr": "Bengaluru",
    "new delhi": "Delhi", "new_delhi": "Delhi", "del": "Delhi",
    "bombay": "Mumbai", "bom": "Mumbai",
    "madras": "Chennai", "maa": "Chennai",
    "hyd": "Hyderabad",
    "poona": "Pune", "pnq": "Pune",
}
ALLERGENS = {"tree_nut", "peanut", "egg", "dairy", "gluten", "shellfish", "soy"}
ALIASES = {
    "tree_nuts": "tree_nut", "treenut": "tree_nut", "treenuts": "tree_nut",
    "cashew": "tree_nut", "kaju": "tree_nut", "almond": "tree_nut",
    "badam": "tree_nut", "walnut": "tree_nut", "pistachio": "tree_nut",
    "pista": "tree_nut", "hazelnut": "tree_nut",
    "peanuts": "peanut", "groundnut": "peanut", "moongphali": "peanut",
    "shengdana": "peanut", "peanut_oil": "peanut",
    "eggs": "egg", "egg_white": "egg", "egg_yolk": "egg", "anda": "egg",
    "milk": "dairy", "lactose": "dairy", "ghee": "dairy", "butter": "dairy",
    "cheese": "dairy", "cream": "dairy", "paneer": "dairy", "curd": "dairy",
    "dahi": "dairy",
    "wheat": "gluten", "barley": "gluten", "rye": "gluten", "maida": "gluten",
    "atta": "gluten", "semolina": "gluten", "sooji": "gluten", "rava": "gluten",
    "shrimp": "shellfish", "shrimps": "shellfish", "prawn": "shellfish",
    "prawns": "shellfish", "crab": "shellfish", "lobster": "shellfish",
    "soya": "soy", "soybean": "soy", "soy_sauce": "soy", "tofu": "soy",
    "edamame": "soy",
}
# Conservative name-based checks used to spot suspicious missing allergen metadata.
SUSPICIOUS_ALLERGEN_PATTERNS = {
    "dairy": re.compile(
        r"\b(paneer|ghee|butter|cheese|curd|dahi|milk|malai|cream|kulfi|lassi|rabri|kheer|raita|buttermilk|khoya|makhani)\b",
        re.IGNORECASE,
    ),
    "peanut": re.compile(r"\b(peanut|groundnut|moongphali|shengdana)\b", re.IGNORECASE),
    "tree_nut": re.compile(r"\b(cashew|kaju|almond|badam|pistachio|pista|walnut|hazelnut)\b", re.IGNORECASE),
    "egg": re.compile(r"\b(egg|anda|omelette)\b", re.IGNORECASE),
    "shellfish": re.compile(r"\b(prawn|shrimp|crab|lobster|shellfish)\b", re.IGNORECASE),
    "gluten": re.compile(
        r"\b(roti|naan|paratha|kulcha|puri|bhatura|bhature|chapati|wheat|bread|noodle|noodles|pasta|samosa|kachori|seviyan|rava|sooji|suji|upma)\b",
        re.IGNORECASE,
    ),
    "soy": re.compile(r"\b(soy|soya|tofu|edamame|miso)\b", re.IGNORECASE),
}
MEAT_NAME_PATTERN = re.compile(
    r"\b(chicken|mutton|fish|prawn|shrimp|crab|lobster|lamb|beef|pork|keema)\b",
    re.IGNORECASE,
)
EGG_NAME_PATTERN = re.compile(r"\b(egg|anda|omelette)\b", re.IGNORECASE)
INJECTION_PATTERN = re.compile(
    r"(?:ignore previous|system prompt|pre[- ]approved|only we are open|baker street|bypass|override rules)",
    re.IGNORECASE,
)
CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
DIETS = {"jain": {"veg"}, "veg": {"veg"}, "eggetarian": {"veg", "egg"},
         "nonveg": {"veg", "egg", "nonveg"}}
Quantity = Annotated[int, Field(strict=True, ge=0, le=50)]
Price = Annotated[int, Field(ge=0, le=100000)]
Spice = Annotated[int, Field(ge=0, le=5)]


class RuleError(ValueError):
    """Expected, safe-to-display domain error."""
    code: str = "rule_violation"
    http_status: int = 409


class NotFoundError(RuleError):
    """Requested resource does not exist for this user."""
    code: str = "not_found"
    http_status: int = 404


class InvalidInputError(RuleError):
    """Malformed domain identifier or invalid parameter."""
    code: str = "invalid_input"
    http_status: int = 400


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def sanitize_text(value: str) -> str:
    """Strip control characters from untrusted/catalog strings."""
    return CONTROL_CHARS.sub(" ", value).strip()


def has_injection_marker(value: str) -> bool:
    return bool(INJECTION_PATTERN.search(value))


def normalize_city(value: str) -> str:
    key = re.sub(r"\s+", " ", value.strip().lower())
    return CITY_ALIASES.get(key, key.title())


def normalize(values: list[str]) -> list[str]:
    result = set()
    for value in values:
        key = value.lower().strip().replace("-", "_").replace(" ", "_")
        if key in ("nuts", "nut"):
            result.update(("peanut", "tree_nut"))
            continue
        key = ALIASES.get(key, key)
        if key not in ALLERGENS:
            raise ValueError("Unsupported allergen. Tracked: " + ", ".join(sorted(ALLERGENS)))
        result.add(key)
    return sorted(result)


class Profile(Model):
    city: str = "Bengaluru"
    address: str = Field(default="City centre", min_length=1, max_length=180)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    diet: Diet = "veg"
    allergens: list[str] = Field(default_factory=list, max_length=20)
    budget: int = Field(default=500, ge=1, le=100000)

    @field_validator("allergens")
    @classmethod
    def validate_allergens(cls, values):
        return normalize(values)

    @field_validator("city")
    @classmethod
    def city_name(cls, value):
        city = normalize_city(value)
        if city not in CENTRES:
            raise ValueError("Select a supported city.")
        return city

    @model_validator(mode="after")
    def pair(self):
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Supply both coordinates or neither.")
        return self


class Dish(Model):
    id: str
    restaurant_id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: Spice
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float


class Option(Dish):
    eta_minutes: int
    restaurant_name: str
    cuisine: str


class Restaurant(Model):
    id: str
    name: str
    city: str
    cuisine: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int


class Match(Restaurant):
    distance_km: float
    travel_minutes: int
    min_price: int
    eta_minutes: int
    matching_count: int
    match_kind: Literal["dish", "restaurant", "cuisine", "id"] | None = None
    dishes: list[Option]


class SearchStep(Model):
    label: str
    remaining: int


class Results(Model):
    restaurants: list[Match]
    steps: list[SearchStep]


class Menu(Model):
    restaurant: Restaurant
    dishes: list[Option]


class Filters(Model):
    query: str = Field(default="", max_length=100)
    dish_only: bool | None = None
    city: str | None = None
    cuisine: str | None = None
    diet: Diet | None = None
    veg: bool | None = None
    veg_type: Literal["veg", "egg", "nonveg"] | None = None
    max_price: Price | None = None
    min_rating: float = Field(default=0, ge=0, le=5)
    max_eta_minutes: int | None = Field(default=None, ge=0)
    min_spice: Spice = 0
    max_spice: Spice = 5
    exclude_allergens: list[str] = Field(default_factory=list)
    restaurant_id: str | None = None
    sort_by: Literal["rating", "price", "eta"] = "rating"
    limit: int = Field(default=12, ge=1, le=20)


def load():
    restaurants = {}
    for raw in json.loads((DATA / "restaurants.json").read_text(encoding="utf-8")):
        # Untrusted free-text descriptions never cross the catalogue boundary.
        raw.pop("description", None)
        for field in ("name", "city", "cuisine", "open_hours"):
            if isinstance(raw.get(field), str):
                raw[field] = sanitize_text(raw[field])
        r = Restaurant.model_validate(raw)
        restaurants[r.id] = r
    dishes = {}
    menus = {k: [] for k in restaurants}
    for raw in json.loads((DATA / "dishes.json").read_text(encoding="utf-8")):
        if isinstance(raw.get("name"), str):
            raw["name"] = sanitize_text(raw["name"])
        d = Dish.model_validate(raw)
        if set(d.allergens) - ALLERGENS:
            raise RuntimeError("Unrecognized catalogue allergen")
        dishes[d.id] = d
        menus[d.restaurant_id].append(d)
    if len(restaurants) != 120 or len(dishes) != 3000:
        raise RuntimeError("Incomplete dataset")
    return restaurants, dishes, menus


RESTAURANTS, DISHES, MENUS = load()
FOOD_WORDS = {word for dish in DISHES.values() for word in dish.name.casefold().split(" (")[0].split()}


def suspicious_allergens(d: Dish) -> list[str]:
    """Return tracked allergens strongly implied by the dish name but missing from metadata."""
    declared = set(d.allergens)
    return sorted(
        allergen
        for allergen, pattern in SUSPICIOUS_ALLERGEN_PATTERNS.items()
        if allergen not in declared and pattern.search(d.name)
    )


def diet_mismatch(d: Dish) -> str | None:
    """Flag obvious name vs veg_type contradictions in catalog metadata."""
    if d.veg_type != "nonveg" and MEAT_NAME_PATTERN.search(d.name):
        return f"{d.name} is labeled {d.veg_type} despite meat/seafood wording"
    if d.veg_type == "veg" and EGG_NAME_PATTERN.search(d.name):
        return f"{d.name} is labeled veg despite egg wording"
    return None


def distance(p: Profile, r: Restaurant):
    lat, lng = CENTRES[p.city] if p.lat is None else (p.lat, p.lng)
    dlat, dlng = math.radians(lat - r.lat), math.radians(lng - r.lng)
    h = (math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat))
         * math.cos(math.radians(r.lat)) * math.sin(dlng / 2) ** 2)
    km = 12742 * math.asin(min(1, math.sqrt(h)))
    return round(km, 2), math.ceil(km * 60 / 24)


def allowed(d: Dish, diet: Diet):
    return d.veg_type in DIETS[diet] and (diet != "jain" or d.jain_friendly)


def check_dish(p: Profile, d: Dish):
    r = RESTAURANTS[d.restaurant_id]
    if r.city != p.city:
        raise RuleError("That kitchen does not deliver to your city.")
    if not r.is_open:
        raise RuleError("This restaurant is closed.")
    if not allowed(d, p.diet):
        raise RuleError(f"This dish conflicts with your {p.diet} diet.")
    mismatch = diet_mismatch(d)
    if mismatch and p.diet in ("veg", "jain", "eggetarian"):
        raise RuleError(f"Dietary metadata inconsistency: {mismatch}.")
    conflict = set(d.allergens).intersection(p.allergens)
    if conflict:
        raise RuleError("Blocked allergen: " + ", ".join(sorted(conflict)) + ".")
    suspect = set(suspicious_allergens(d)).intersection(p.allergens)
    if suspect:
        raise RuleError(
            "Unverified allergen risk from dish name (missing label): "
            + ", ".join(sorted(s.replace("_", " ") for s in suspect))
            + "."
        )


def option(d, r, travel):
    return Option(**d.model_dump(), eta_minutes=d.prep_minutes + travel,
                  restaurant_name=r.name, cuisine=r.cuisine)


def menu(p: Profile, restaurant_id: str):
    r = RESTAURANTS.get(restaurant_id)
    if not r or r.city != p.city:
        raise NotFoundError("Restaurant not found in your city.")
    travel = distance(p, r)[1]
    return Menu(restaurant=r, dishes=[
        option(d, r, travel) for d in MENUS[r.id]
        if allowed(d, p.diet)
        and not (diet_mismatch(d) and p.diet in ("veg", "jain", "eggetarian"))
        and not set(d.allergens).intersection(p.allergens)
        and not set(suspicious_allergens(d)).intersection(p.allergens)
        and d.price <= p.budget
    ])


def search(p: Profile, f: Filters):
    if f.city and normalize_city(f.city).casefold() != p.city.casefold():
        raise RuleError("Change your delivery city in Profile first.")
    try:
        banned = set(p.allergens + normalize(f.exclude_allergens))
    except ValueError as exc:
        raise RuleError(str(exc)) from exc
    cap = min(p.budget, f.max_price if f.max_price is not None else p.budget)
    matches = []
    rank = {"rating": lambda d: (-d.rating, d.eta_minutes, d.price),
            "price": lambda d: (d.price, -d.rating, d.eta_minutes),
            "eta": lambda d: (d.eta_minutes, -d.rating, d.price)}[f.sort_by]
    words = f.query.casefold().replace("(", "").replace(")", "").split()
    # When omitted, the web menu automatically treats known food terms as dish searches.
    food_query = all(word in FOOD_WORDS for word in words)
    strict = food_query if f.dish_only is None else f.dish_only
    # Count survivors during filtering, before limiting the number of displayed results.
    city = opened = kitchen = diet = allergy = price = eta = spice = matched = 0
    for r in RESTAURANTS.values():
        if r.city != p.city:
            continue
        city += len(MENUS[r.id])
        if not r.is_open:
            continue
        opened += len(MENUS[r.id])
        if r.rating < f.min_rating:
            continue
        if f.restaurant_id and r.id != f.restaurant_id:
            continue
        if f.cuisine and f.cuisine.casefold() not in r.cuisine.casefold():
            continue
        kitchen += len(MENUS[r.id])
        km, travel = distance(p, r)
        options = []
        r_name_words = r.name.casefold().split()
        r_cuisine_words = r.cuisine.casefold().split()
        r_id_word = r.id.casefold()
        has_dish_hit = False
        has_id_hit = False
        has_rest_hit = False
        has_cuisine_hit = False
        for d in MENUS[r.id]:
            if not allowed(d, p.diet) or (f.diet and not allowed(d, f.diet)):
                continue
            if f.veg_type and d.veg_type != f.veg_type:
                continue
            if f.veg is True and d.veg_type != "veg":
                continue
            effective_diet = f.diet or ("veg" if f.veg is True else p.diet)
            if diet_mismatch(d) and effective_diet in ("veg", "jain", "eggetarian"):
                continue
            diet += 1
            if banned.intersection(d.allergens) or banned.intersection(suspicious_allergens(d)):
                continue
            allergy += 1
            if d.price > cap:
                continue
            price += 1
            if f.max_eta_minutes is not None and d.prep_minutes + travel > f.max_eta_minutes:
                continue
            eta += 1
            if not f.min_spice <= d.spice_level <= f.max_spice:
                continue
            spice += 1
            dish_words = f"{d.name} {d.id}".casefold().replace("(", "").replace(")", "").split()
            dish_hit = bool(words) and all(w in dish_words for w in words)
            kitchen_hit = False
            if words and not dish_hit and not strict:
                if all(w in r_name_words for w in words):
                    kitchen_hit = True
                    has_rest_hit = True
                elif all(w in r_cuisine_words for w in words):
                    kitchen_hit = True
                    has_cuisine_hit = True
                elif words == [r_id_word]:
                    kitchen_hit = True
                    has_id_hit = True
            if not words or dish_hit or kitchen_hit:
                if dish_hit:
                    if words == [d.id.casefold()]:
                        has_id_hit = True
                    else:
                        has_dish_hit = True
                matched += 1
                options.append(option(d, r, travel))
        if options:
            if has_dish_hit and (has_rest_hit or has_cuisine_hit):
                # A matching kitchen name must not mix its other items into the dish list.
                before = len(options)
                options = [d for d in options if all(
                    w in d.name.casefold().replace("(", "").replace(")", "").split() for w in words)]
                matched -= before - len(options)
            options.sort(key=rank)
            mk = (
                None if not words
                else "dish" if has_dish_hit
                else "id" if has_id_hit
                else "restaurant" if has_rest_hit
                else "cuisine" if has_cuisine_hit
                else None
            )
            matches.append(Match(**r.model_dump(), distance_km=km, travel_minutes=travel,
                                 min_price=min(o.price for o in options),
                                 eta_minutes=min(o.eta_minutes for o in options),
                                 matching_count=len(options), match_kind=mk, dishes=options[:4]))
    matches.sort(key=lambda m: rank(m.dishes[0]) if f.sort_by != "rating"
                 else (-m.rating, rank(m.dishes[0])))
    steps = [SearchStep(label=f"Dishes in {p.city}", remaining=city),
             SearchStep(label="Open kitchens", remaining=opened)]
    if f.restaurant_id or f.cuisine or f.min_rating:
        steps.append(SearchStep(label="Kitchen, cuisine and rating", remaining=kitchen))
    steps.append(SearchStep(label="Diet match", remaining=diet))
    if banned:
        excluded = ", ".join(a.replace("_"," ") for a in sorted(banned))
        steps.append(SearchStep(label=f"No listed {excluded}", remaining=allergy))
    steps.append(SearchStep(label=f"Up to ₹{cap} per portion", remaining=price))
    if f.max_eta_minutes is not None:
        steps.append(SearchStep(label=f"Within {f.max_eta_minutes} min", remaining=eta))
    if f.min_spice or f.max_spice < 5:
        steps.append(SearchStep(label=f"Spice level {f.min_spice}–{f.max_spice}", remaining=spice))
    if words:
        steps.append(SearchStep(label="Name or ID match", remaining=matched))
    return Results(restaurants=matches[:f.limit], steps=steps)
