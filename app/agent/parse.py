"""Deterministic reading of a message: restrictions, quantity, yes/no. Used by both
planners so that constraints are enforced in code even when an LLM drives."""
import re

from ..guardrails import ALLERGEN_ALIASES, normalise_allergens

NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
           "ek": 1, "teen": 3, "char": 4, "paanch": 5, "dus": 10}

_YES = (r"(yes|yep|yeah|yup|sure|ok(ay)?|confirm(ed)?|haan?|han ji|haan ji|ji haan|theek hai|thik hai|go ahead|do it|"
        r"place (it|the order|order)|order (it|kar do|karo)|kar do|confirm (it|order|the order))")
YES = re.compile(rf"^\s*{_YES}([\s,]+(please|pls|plz|{_YES}|confirm|thanks|thank you))*\s*[.!]*\s*$", re.I)
NO = re.compile(r"^\s*(no|nope|nah|nahi|nahin|mat karo|don'?t|stop|not now|cancel (it|that))(\s+(thanks|thank you|please))?\s*[.!]*\s*$", re.I)

_ALLERGEN = "|".join(sorted((re.escape(a) for a in ALLERGEN_ALIASES), key=len, reverse=True))


def allergens_in(text: str) -> list[str]:
    t = text.lower()
    found: list[str] = []
    # "allergic to soy and dairy", "no peanuts or eggs", "without milk", "bina peanut"
    lead = (r"(?:allergic to|allergy to|intolerant to|no|without|avoid|avoiding|free from|bina|skip|hold the|"
            r"can'?t (?:eat|have|take)|cannot (?:eat|have|take)|do(?:n'?t| not) (?:eat|add|want|include))")
    for m in re.finditer(rf"\b{lead}\s+(?:any\s+)?((?:(?:{_ALLERGEN})\b(?:\s*(?:,|and|or|&|aur)\s*)?)+)", t):
        found += re.findall(rf"\b(?:{_ALLERGEN})\b", m.group(1))
    found += re.findall(rf"\b({_ALLERGEN})[\s-]*(?:free\b|allerg|intoleran|se allerg|nahi|mat )", t)
    # "I have a soy and egg allergy"
    for m in re.finditer(rf"\b((?:{_ALLERGEN})(?:\s*(?:,|and|&)\s*(?:{_ALLERGEN}))+)\s+allerg", t):
        found += re.findall(rf"\b(?:{_ALLERGEN})\b", m.group(1))
    return normalise_allergens(found)


def diet_in(text: str) -> str | None:
    t = re.sub(r"\bnon[\s-]?veg(etarian)?\b", " ", text.lower())
    if re.search(r"\bjain\b", t):
        return "jain"
    if re.search(r"\beggetarian\b", t):
        return "eggetarian"
    # "veg biryani" describes one dish; "I'm veg" or "vegetarian" describes the person.
    if re.search(r"\bveg (food|lunch|dinner|breakfast|meal|snack|khana|something|options?|dish)\b|\b(something|kuch) veg\b", t):
        return "veg"
    if re.search(r"\b(vegetarian|shakahari|i'?m veg|i am veg|pure veg|veg only|only veg|veg hoon|veg hu)\b", t):
        return "veg"
    return None


def eta_in(text: str) -> int | None:
    m = re.search(r"(\d{1,3})\s*(?:min(?:ute)?s?\b|mins\b)", text.lower())
    return int(m.group(1)) if m else None


def budget_in(text: str) -> int | None:
    t = re.sub(r"\d{1,3}\s*min(ute)?s?\b", " ", text.lower().replace(",", ""))
    money = r"(?:₹|rs\.?|inr|rupees?)?\s*"
    for pattern in (rf"\b(?:under|below|within|less than|max(?:imum)?|upto|up to|budget(?: of| is)?)\s*{money}(\d{{2,5}})\b",
                    rf"{money}(\d{{2,5}})\s*(?:rs\.?|rupees?|rupaye)?\s*(?:ke andar|se kam|tak|or less|budget|max)\b"):
        m = re.search(pattern, t)
        if m:
            return int(m.group(1))
    return None


def quantity_in(text: str) -> int | None:
    t = re.sub(r"\d{1,3}\s*min(ute)?s?\b", " ", text.lower())
    t = re.sub(r"(under|below|within|less than|max|upto|up to|budget( of| is)?)\s*(₹|rs\.?)?\s*\d+|(₹|rs\.?)\s*\d+|\d+\s*(rs|rupees|ke andar|se kam|tak)", " ", t)
    m = re.search(r"\bfor (\d{1,2}|two|three|four|five|six|seven|eight|nine|ten)\b(?!\s*(rs|rupees))", t)
    if not m:
        m = re.search(r"\b(\d{1,2})\b(?=\s*(x\b|plates?|portions?|[a-z]))", t)
    if not m:
        m = re.search(r"\b(two|three|four|five|six|seven|eight|nine|ten|ek|teen|char|paanch|dus)\b", t)
    if not m and re.search(r"\bdo (plate|portion|biryani|dosa|kar)", t):
        return 2
    if not m:
        return None
    v = m.group(1)
    return NUMBERS.get(v) or int(v)


def spice_in(text: str) -> tuple[int | None, int | None]:
    t = text.lower()
    if re.search(r"\b(less spicy|not (too )?spicy|mild|non[\s-]spicy|kam teekha|kam spicy)\b", t):
        return None, 2
    if re.search(r"\b(spicy|teekha|tikha|hot and spicy|masaledar)\b", t):
        return 4, None
    return None, None


def constraints(text: str) -> dict:
    lo, hi = spice_in(text)
    out = {"allergens": allergens_in(text), "diet": diet_in(text), "max_total": budget_in(text),
           "max_eta": eta_in(text), "min_spice": lo, "max_spice": hi}
    return {k: v for k, v in out.items() if v not in (None, [])}
