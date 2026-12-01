import re
from dataclasses import dataclass
from functools import lru_cache

from app.services.retrieval.product_search import _load_products


_CANDIDATE_RE = re.compile(
    r"\b(?P<code>[A-Z]{1,3}[-\s]?\d{1,5}(?:[-\s]?\d{1,8})?)"
    r"(?P<suffix>[-\s]?[A-Z]{1,6})?\b",
    re.IGNORECASE,
)

_SYNTHETIC_ITEM_RE = re.compile(r"\b[A-Z]\d{3}-\d{3,4}[A-Z]{0,3}\b")


@dataclass
class CatalogReference:
    raw: str
    code: str
    kind: str
    item_number: str = None
    products: list = None

    def __post_init__(self):
        if self.products is None:
            self.products = []


def normalize_code(value):
    return re.sub(r"\s+", "", str(value or "")).upper()


def _strip_trailing_letters(code):
    match = re.match(r"^(.*\d)[A-Z]+$", code)
    return match.group(1) if match else code


@lru_cache(maxsize=1)
def _catalogue_index():
    exact = {}
    families = {}
    prefixes = {}
    for product in _load_products():
        item_number = str(product.get("item_number") or "")
        code = normalize_code(item_number)
        if not code:
            continue
        exact.setdefault(code, product)
        family = normalize_code(item_number.split("-")[0])
        if family:
            families.setdefault(family, []).append(product)
        prefixes.setdefault(_strip_trailing_letters(code), []).append(product)
    return exact, families, prefixes


def _catalogue_match(code, exact, families, prefixes):
    if code in exact:
        product = exact[code]
        return "item", [product], product["item_number"]
    if code in families:
        products = sorted(families[code], key=lambda p: str(p.get("item_number") or ""))
        return "family", products, products[0]["item_number"] if products else None
    if code in prefixes:
        products = sorted(prefixes[code], key=lambda p: str(p.get("item_number") or ""))
        return "prefix", products, products[0]["item_number"] if products else None
    return None, None, None


def find_references(text):
    exact, families, prefixes = _catalogue_index()
    references = []
    seen = set()
    for match in _CANDIDATE_RE.finditer(text or ""):
        raw = match.group(0).strip()
        code = normalize_code(raw)
        suffix = match.group("suffix") or ""
        kind, products, item_number = _catalogue_match(code, exact, families, prefixes)
        if kind is None and suffix[:1].isspace():
            # Some catalogue codes carry a spaced suffix ("W020-678 AC"), but the
            # same shape also matches the ordinary word that follows a code
            # ("M060-046 and ..."). Retry without that tail so the explicitly
            # written code is not dropped.
            raw = match.group("code").strip()
            code = normalize_code(raw)
            kind, products, item_number = _catalogue_match(code, exact, families, prefixes)
        if kind is None or not code or code in seen:
            continue
        seen.add(code)
        references.append(CatalogReference(
            raw=raw, code=code, kind=kind,
            item_number=item_number, products=products,
        ))
    return references


def has_reference(text):
    return bool(find_references(text))


def primary_reference(text):
    references = find_references(text)
    return references[0] if references else None


def extract_item_number(text):
    reference = primary_reference(text)
    if reference is not None:
        return reference.raw.upper()
    m = _SYNTHETIC_ITEM_RE.search((text or "").upper())
    return m.group(0) if m else None


def strip_references(text):
    cleaned = text or ""
    for reference in reversed(find_references(cleaned)):
        start = cleaned.upper().find(reference.raw.upper())
        while start != -1:
            cleaned = cleaned[:start] + (" " * len(reference.raw)) + cleaned[start + len(reference.raw):]
            start = cleaned.upper().find(reference.raw.upper(), start + len(reference.raw))
    cleaned = _SYNTHETIC_ITEM_RE.sub(lambda m: " " * len(m.group(0)), cleaned)
    return cleaned


def resolve_reference(reference):
    if reference is None:
        return None
    products = sorted(reference.products or [], key=lambda p: str(p.get("item_number") or ""))
    return products[0] if products else None
