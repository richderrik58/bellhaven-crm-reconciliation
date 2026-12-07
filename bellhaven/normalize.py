"""Small text helpers so "1250 NW Franklin Street" and "1250 Northwest Franklin St" compare equal."""
import re

_STREET_WORDS = {
    "street": "st", "avenue": "ave", "road": "rd", "drive": "dr", "boulevard": "blvd",
    "lane": "ln", "pike": "pk", "court": "ct", "place": "pl", "highway": "hwy",
    "parkway": "pkwy", "circle": "cir", "trail": "trl", "terrace": "ter",
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northwest": "nw", "northeast": "ne", "southwest": "sw", "southeast": "se",
}
_NAME_WORDS = {
    "centre": "center", "rehab": "rehabilitation", "and": "&", "healthcare": "health care",
}


def _tokens(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9& ]", " ", (text or "").lower()).split()


def street(text: str) -> str:
    return " ".join(_STREET_WORDS.get(t, t) for t in _tokens(text))


def name(text: str) -> str:
    """Lower-case, expand a few spelling variants and drop 'the' and dashes."""
    words = " ".join(_NAME_WORDS.get(t, t) for t in _tokens(text)).split()
    return " ".join(w for w in words if w != "the")


def phone(text: str) -> str:
    return re.sub(r"\D", "", text or "")


def is_po_box(text: str) -> bool:
    return bool(re.match(r"^\s*p\.?\s*o\.?\s*box", text or "", re.I))


def same_place(a_city: str, a_state: str, b_city: str, b_state: str) -> bool:
    return a_city.strip().lower() == b_city.strip().lower() and a_state.strip().upper() == b_state.strip().upper()
