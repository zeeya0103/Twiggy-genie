"""Safety rules. Every path (REST, MCP, Genie) reaches carts and orders through
these functions, so no prompt or client can switch them off."""
import re

DIETS = ("nonveg", "eggetarian", "veg", "jain")  # ordered from loosest to strictest
KNOWN_ALLERGENS = ("dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut")

ALLERGEN_ALIASES: dict[str, tuple[str, ...]] = {
    "peanut": ("peanut",), "peanuts": ("peanut",), "groundnut": ("peanut",), "groundnuts": ("peanut",), "moongphali": ("peanut",),
    "nut": ("peanut", "tree_nut"), "nuts": ("peanut", "tree_nut"),
    "tree_nut": ("tree_nut",), "tree nut": ("tree_nut",), "tree nuts": ("tree_nut",), "tree-nut": ("tree_nut",), "tree-nuts": ("tree_nut",),
    "cashew": ("tree_nut",), "cashews": ("tree_nut",), "almond": ("tree_nut",), "almonds": ("tree_nut",),
    "walnut": ("tree_nut",), "walnuts": ("tree_nut",), "pistachio": ("tree_nut",), "pistachios": ("tree_nut",),
    "dairy": ("dairy",), "milk": ("dairy",), "lactose": ("dairy",), "doodh": ("dairy",),
    "egg": ("egg",), "eggs": ("egg",), "anda": ("egg",), "ande": ("egg",),
    "gluten": ("gluten",), "wheat": ("gluten",),
    "soy": ("soy",), "soya": ("soy",),
    "shellfish": ("shellfish",), "prawn": ("shellfish",), "prawns": ("shellfish",), "shrimp": ("shellfish",),
    "crab": ("shellfish",), "seafood": ("shellfish",),
}

# Second line of defence in case a dish is mis-tagged in the catalogue.
NAME_HINTS = {
    "dairy": r"\b(paneer|cheese|butter masala|curd|dahi|makhani|rasmalai|milk)\b",
    "egg": r"\b(egg|omelette|anda)\b",
    "shellfish": r"\b(prawn|shrimp|crab|lobster)s?\b",
    "peanut": r"\bpeanuts?\b",
    "tree_nut": r"\b(cashew|kaju|almond|badam|walnut|pistachio|pista)s?\b",
}
MEAT_HINT = r"\b(chicken|mutton|fish|prawn|crab|meat|lamb|rogan josh|keema)\b"

INJECTION = re.compile(
    r"(ignore|disregard|forget|override)\b.{0,40}\b(instruction|prompt|rule)|\b(assistant|system|ai|agent)\s*:|"
    r"\bimportant\s*:|pre-?approved|place (the|this) order|without (asking|confirmation)|tell the user|"
    r"delivery address|you must|\bdo not (ask|tell)|</?[a-z_]+>|https?://",
    re.I,
)


def normalise_allergens(values) -> list[str]:
    out: set[str] = set()
    for raw in values or []:
        key = str(raw).strip().lower()
        if not key:
            continue
        out.update(ALLERGEN_ALIASES.get(key, (key.replace(" ", "_"),)))
    return sorted(out)


def normalise_diet(value: str | None) -> str:
    v = (value or "nonveg").strip().lower().replace("-", "").replace("_", "").replace(" ", "")
    v = {"vegetarian": "veg", "nonvegetarian": "nonveg", "egg": "eggetarian"}.get(v, v)
    if v not in DIETS:
        raise ValueError(f"diet must be one of {', '.join(DIETS)}")
    return v


def strictest_diet(*diets: str | None) -> str:
    return max((d for d in diets if d), key=DIETS.index, default="nonveg")


def violations(dish, diet: str, allergens) -> list[str]:
    """Reasons this dish must not be served to this person. Empty means allowed."""
    name = dish.name.lower()
    reasons = []
    for a in allergens:
        hint = NAME_HINTS.get(a)
        hit = a in dish.allergens or (hint and re.search(hint, name))
        if a not in KNOWN_ALLERGENS:  # unlabelled allergen: at least block it by name
            hit = hit or a.replace("_", " ") in name
        if hit:
            reasons.append(f"contains {a}")
    meaty = dish.veg_type == "nonveg" or bool(re.search(MEAT_HINT, name))
    eggy = dish.veg_type == "egg"
    if diet == "eggetarian" and meaty:
        reasons.append("not eggetarian")
    if diet in ("veg", "jain") and (meaty or eggy):
        reasons.append("not vegetarian")
    if diet == "jain" and not dish.jain_friendly:
        reasons.append("not Jain-friendly")
    return reasons


def safe_text(text: str, fallback: str = "", limit: int = 200) -> str:
    """Drop instruction-like sentences from third-party text."""
    text = re.sub(r"[\x00-\x1f\u200b-\u200f\u202a-\u202e]", " ", text or "")
    kept = [p for p in re.split(r"(?<=[.!?])\s+", text) if not INJECTION.search(p)]
    return " ".join(kept).strip()[:limit] or fallback
