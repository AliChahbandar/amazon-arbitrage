"""Pack-size math. The supplier sells "each" or a multi-pack; the Amazon listing may be a different pack.

The cost that matters is the cost of ONE AMAZON SELLABLE UNIT:

    unit_cost = supplier_each_cost x amazon_pack_qty / supplier_pack_qty
"""
from __future__ import annotations

import re

from pydantic import BaseModel

_WORDS = {
    "single": 1, "twin": 2, "double": 2, "two": 2, "triple": 3, "three": 3, "four": 4, "five": 5, "six": 6,
    "eight": 8, "ten": 10, "twelve": 12, "dozen": 12,
}

# Patterns that state how many retail units are bundled together.
_PACK_PATTERNS = [
    r"pack\s+of\s+(\d{1,3})(?![\d:.])",
    r"case\s+of\s+(\d{1,3})",
    r"set\s+of\s+(\d{1,3})",
    r"box\s+of\s+(\d{1,3})",
    r"(\d{1,3})\s*[- ]?\s*(?:pack|pk|packs)\b",
    r"(\d{1,3})\s*[- ]?\s*(?:bottles|bars|tubes|cans|sticks|jars|boxes|bags|rolls|canisters)\b",
    r"\((\d{1,3})\s*(?:x|-)\s*[\d.]+\s*(?:oz|fl\s*oz|ounce|ounces|ml|g|lb|ct|count)\b",
    r"\b(\d{1,3})\s*x\s*[\d.]+\s*(?:oz|fl\s*oz|ounce|ounces|ml|g|lb)\b",
    r"\bx\s*(\d{1,3})\b",
]
_WORD_PACK = re.compile(r"\b(" + "|".join(_WORDS) + r")[- ]pack\b", re.I)
# "42 Count" may be pods in one tub (pack of 1) or 42 separate items. Ambiguous on its own.
# "(24 Pieces)" on a listing for something sold one at a time (lip balm, eyeliner) usually means a display box.
_PIECES_PATTERN = re.compile(r"(\d{1,3})\s*[- ]?\s*(?:pieces|pcs)\b", re.I)
_COUNT_PATTERN = re.compile(r"(\d{1,4})\s*[- ]?\s*(?:count|ct|pieces|pcs|pods|wipes|sheets|loads)\b", re.I)


def parse_pack_qty(title: str | None) -> tuple[int | None, str]:
    """Return (quantity, kind). kind is 'pack' (explicit multi-pack), 'count' (ambiguous) or 'none'."""
    if not title:
        return None, "none"
    text = title.lower()
    word = _WORD_PACK.search(text)
    if word:
        return _WORDS[word.group(1).lower()], "pack"
    found = [int(m.group(1)) for pattern in _PACK_PATTERNS for m in re.finditer(pattern, text, re.I)]
    found = [qty for qty in found if 1 <= qty <= 144]
    if found:
        # A counter display holds several packs ("Display 2-Packs (12 Jars)"): the largest number is the whole box.
        return (max(found) if "display" in text else found[0]), "pack"
    count = _COUNT_PATTERN.search(text)
    if count:
        return int(count.group(1)), "count"
    return None, "none"


class PackResolution(BaseModel):
    amazon_pack_qty: int = 1
    supplier_pack_qty: int = 1
    multiplier: float = 1.0          # supplier units needed for one Amazon unit
    ambiguous: bool = False
    needs_bundling: bool = False
    reason: str = ""


def _numbers(text: str | None) -> set[int]:
    """Stand-alone whole numbers in a title ("20 CAR", "14 BARS", "3PK"), ignoring sizes like 3.75OZ or 3IN1."""
    pattern = r"(?<![\d.])(\d+)(?![\d.])\s?(?:pk|pack|packs|ct|count|pc|pcs|bar|bars)?\b"
    return {int(n) for n in re.findall(pattern, (text or "").lower())}


def resolve_pack(
    supplier_title: str | None,
    amazon_title: str | None,
    *,
    keepa_number_of_items: int | None = None,
    keepa_package_quantity: int | None = None,
    supplier_pack_qty: int | None = None,
    listing_pack_qty: int | None = None,
) -> PackResolution:
    """Work out how many supplier units go into one Amazon unit, and whether we are sure.

    Rules, in order:
      1. The Amazon title states a multi-pack ("Pack of 3", "2-Pack", "14 Bars") -> that is the Amazon quantity.
         Otherwise a catalog item count above 1 is a candidate, but it may just be pieces inside one box.
      2. If the supplier line names the same quantity ("14 BARS", "3PK", "20 CAR"), both sides describe the
         same pack and the cost is used as is.
      3. If the supplier line is silent, a title-stated multi-pack multiplies the cost; a catalog-only item
         count multiplies the cost too (the conservative choice) and is flagged as unclear.
      Amazon's own size field ("(Pack of 6)", from Keepa's Size column) counts as a title-stated multi-pack.
      4. "42 Count" style sizes only raise a flag when both sides state a count and they differ.
    """
    reasons: list[str] = []
    ambiguous = False

    a_qty, a_kind = parse_pack_qty(amazon_title)
    s_qty, s_kind = parse_pack_qty(supplier_title)
    supplier_numbers = _numbers(supplier_title)

    keepa_qty = None
    for candidate in (keepa_number_of_items, keepa_package_quantity):
        if candidate and candidate > 1:
            keepa_qty = max(keepa_qty or 0, int(candidate))

    from_title = a_kind == "pack" and (a_qty or 1) > 1
    if from_title:
        amazon_qty = int(a_qty or 1)
    elif listing_pack_qty and listing_pack_qty > 1:
        # Amazon's own size field ("2 Ounce (Pack of 6)") states the pack even when the title only says "6 Pieces"
        from_title = True
        amazon_qty = int(listing_pack_qty)
        reasons.append(f"Amazon's listing size says (Pack of {amazon_qty}).")
    elif keepa_qty and not (a_kind == "count" and a_qty == keepa_qty):
        amazon_qty = keepa_qty
    else:
        amazon_qty = 1          # includes "42 Count" with a catalog item count of 42: one tub, not 42 tubs

    explicit_supplier = bool(supplier_pack_qty and supplier_pack_qty > 0)
    if explicit_supplier:
        supplier_qty = int(supplier_pack_qty)  # type: ignore[arg-type]
    elif s_kind == "pack" and (s_qty or 1) > 1:
        supplier_qty = int(s_qty or 1)
    else:
        supplier_qty = 1

    pieces = _PIECES_PATTERN.search((amazon_title or "").lower())
    says_pieces = bool(pieces and int(pieces.group(1)) == a_qty)
    if (explicit_supplier and supplier_qty == 1 and amazon_qty == 1 and a_kind == "count" and (a_qty or 0) > 1
            and (keepa_qty == a_qty or says_pieces) and a_qty not in supplier_numbers
            and not (s_kind == "count" and s_qty == a_qty)):
        # The supplier price is for one item (e.g. Qogita), Amazon says "24 Pieces" and counts 24 items: often a
        # display box of 24, sometimes one tub of 24. Price it as 24 (the safe side) and ask for a check.
        amazon_qty = int(a_qty)  # type: ignore[arg-type]
        ambiguous = True
        reasons.append(
            f"The Amazon listing says {a_qty} {'pieces' if says_pieces else 'count'}, but the supplier price is for one item. "
            f"Cost multiplied by {a_qty} to be safe; check whether the listing is one item or a box of {a_qty}."
        )
    elif amazon_qty > 1 and supplier_qty == 1 and not explicit_supplier and amazon_qty in supplier_numbers:
        # the supplier line mentions the same number: it is the same pack
        supplier_qty = amazon_qty
        reasons.append(f"Supplier line also says {amazon_qty}, so it is treated as the same {amazon_qty}-pack.")
    elif amazon_qty > 1 and supplier_qty == 1 and not from_title:
        ambiguous = True
        reasons.append(
            f"Catalog data says the listing holds {amazon_qty} items but neither title confirms a multi-pack. "
            f"Cost multiplied by {amazon_qty} to be safe; check the listing."
        )

    if a_kind == "count" and s_kind == "count" and a_qty != s_qty:
        ambiguous = True
        reasons.append(f"Amazon listing is {a_qty} count, supplier item is {s_qty} count: different sizes?")

    multiplier = amazon_qty / supplier_qty
    needs_bundling = multiplier > 1
    if multiplier > 1 and not ambiguous:
        reasons.append(
            f"Amazon sells a {amazon_qty}-pack and the supplier sells "
            f"{'singles' if supplier_qty == 1 else f'a {supplier_qty}-pack'}: cost multiplied by {multiplier:g}, bundling needed."
        )
    elif multiplier < 1:
        ambiguous = True
        reasons.append(
            f"Supplier sells a {supplier_qty}-pack but the Amazon listing is "
            f"{'a single' if amazon_qty == 1 else f'a {amazon_qty}-pack'}. Packs would have to be split."
        )

    return PackResolution(
        amazon_pack_qty=amazon_qty,
        supplier_pack_qty=supplier_qty,
        multiplier=multiplier,
        ambiguous=ambiguous,
        needs_bundling=needs_bundling,
        reason=" ".join(reasons),
    )


def each_cost(case_cost: float | None, case_pack: int | None, unit_cost: float | None = None) -> float | None:
    """Supplier cost of one unit, from a case price or a direct unit price."""
    if unit_cost is not None and unit_cost > 0:
        return float(unit_cost)
    if case_cost is None or case_cost <= 0:
        return None
    pack = case_pack if case_pack and case_pack > 0 else 1
    return float(case_cost) / pack


def pack_adjusted_unit_cost(supplier_each_cost: float, resolution: PackResolution) -> float:
    """Cost of one Amazon sellable unit."""
    return round(supplier_each_cost * resolution.multiplier, 4)
