"""Standard inventory categories, proposed catalog, and reorder math.

Proposed vendors and company assignments marked unconfirmed must not be treated
as verified. Balances, costs, and pack sizes that are unknown stay unset.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_CEILING
from typing import Any

STOCK_NOT_COUNTED = "NOT_COUNTED"
STOCK_OK = "OK"
STOCK_LOW = "LOW"
STOCK_OUT = "OUT"

INVENTORY_TYPES = ("CONSUMABLE", "REUSABLE", "DURABLE")

STANDARD_CATEGORIES = [
    {"name": "Laundry Chemicals & Consumables", "short_label": "Chemicals", "sort_order": 10},
    {"name": "Laundry Processing Bags", "short_label": "Processing Bags", "sort_order": 20},
    {"name": "Packaging & Garment Supplies", "short_label": "Packaging", "sort_order": 30},
    {"name": "Rinse Supplies", "short_label": "Rinse", "sort_order": 40},
    {"name": "Cleaning & Janitorial Supplies", "short_label": "Cleaning", "sort_order": 50},
    {"name": "Personal Protective Equipment", "short_label": "PPE", "sort_order": 60},
    {"name": "Restroom Supplies", "short_label": "Restroom", "sort_order": 70},
    {"name": "Office & Printing Supplies", "short_label": "Office", "sort_order": 80},
    {"name": "Operational Tools & Equipment", "short_label": "Tools", "sort_order": 90},
    {"name": "Identification & Labeling Supplies", "short_label": "ID & Labels", "sort_order": 100},
]

OLD_CATEGORY_NAMES = {
    "Bags",
    "Poly Bags",
    "Detergent",
    "Softener",
    "Chemicals",
    "Retail Products",
    "Cleaning",
    "Other Supplies",
}

# company: both | veewash | washpro | tbd
# company_confirmed False means do not activate for a company.
# vendor_confirmed False means store the name as proposed only.


def _item(
    sku: str,
    name: str,
    category: str,
    vendors: list[str],
    purchase_unit: str,
    company: str,
    *,
    company_confirmed: bool,
    vendor_confirmed: bool,
    pack_size: float | None = None,
    stock_unit: str | None = None,
    inventory_type: str = "CONSUMABLE",
) -> dict:
    return {
        "sku": sku,
        "name": name,
        "category": category,
        "vendors": vendors,
        "purchase_unit": purchase_unit,
        "stock_unit": stock_unit or purchase_unit,
        "pack_size": pack_size,
        "company": company,
        "company_confirmed": company_confirmed,
        "vendor_confirmed": vendor_confirmed,
        "inventory_type": inventory_type,
    }


_CHEM = "Laundry Chemicals & Consumables"
_BAGS = "Laundry Processing Bags"
_PACK = "Packaging & Garment Supplies"
_RINSE = "Rinse Supplies"
_CLEAN = "Cleaning & Janitorial Supplies"
_PPE = "Personal Protective Equipment"
_REST = "Restroom Supplies"
_OFFICE = "Office & Printing Supplies"
_TOOLS = "Operational Tools & Equipment"
_ID = "Identification & Labeling Supplies"

CATALOG: list[dict] = [
    _item("LC001", "Tide – Scented", _CHEM, ["BJ's"], "Bottle", "both", company_confirmed=True, vendor_confirmed=True, pack_size=1, stock_unit="Bottle"),
    _item("LC002", "Downy – Scented", _CHEM, ["BJ's"], "Bottle", "both", company_confirmed=True, vendor_confirmed=True, pack_size=1, stock_unit="Bottle"),
    _item("LC003", "Ultra Clean – Hypoallergenic", _CHEM, ["Costco"], "Bottle", "both", company_confirmed=True, vendor_confirmed=True, pack_size=1, stock_unit="Bottle"),
    _item("LC004", "OxiClean – Scented", _CHEM, ["BJ's"], "Box", "both", company_confirmed=True, vendor_confirmed=True, pack_size=1, stock_unit="Box"),
    _item("LC005", "Dryer Sheets – Scented", _CHEM, ["BJ's", "Target"], "Box", "washpro", company_confirmed=True, vendor_confirmed=True, pack_size=1, stock_unit="Box"),
    _item("LC006", "Clorox Bleach", _CHEM, ["BJ's"], "Pack", "veewash", company_confirmed=True, vendor_confirmed=True, pack_size=3, stock_unit="Bottle"),
    _item("LC007", "Drop Off Detergent", _CHEM, ["Drop Off"], "Drum", "tbd", company_confirmed=False, vendor_confirmed=True, pack_size=1, stock_unit="Drum"),
    _item("LC008", "Drop Off Softener", _CHEM, ["Drop Off"], "Drum", "tbd", company_confirmed=False, vendor_confirmed=True, pack_size=1, stock_unit="Drum"),
    _item("LC009", "Drop Off Hypoallergenic Detergent", _CHEM, ["Drop Off"], "Drum", "tbd", company_confirmed=False, vendor_confirmed=True, pack_size=1, stock_unit="Drum"),
    _item("LC010", "Drop Off Hypoallergenic Softener", _CHEM, ["Drop Off"], "Drum", "tbd", company_confirmed=False, vendor_confirmed=True, pack_size=1, stock_unit="Drum"),
    _item("LB001", "Large Reject Bags – Orange", _BAGS, ["Uline"], "Box", "both", company_confirmed=True, vendor_confirmed=True, pack_size=1, stock_unit="Box"),
    _item("LB002", "Small Reject Bags – Orange", _BAGS, ["Amazon"], "Box", "both", company_confirmed=True, vendor_confirmed=True, pack_size=1, stock_unit="Box"),
    _item("LB003", "Redrying Mesh Bags – Green", _BAGS, [], "Pack", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Pack"),
    _item("LB004", "Redrying Mesh Bags – Purple", _BAGS, [], "Pack", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Pack"),
    _item("LB005", "Sorting Mesh Bags – Yellow", _BAGS, [], "Pack", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Pack"),
    _item("PG001", "Small Plastic Folding Bags", _PACK, ["Uline"], "Case", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Case"),
    _item("PG002", "Large Plastic Folding Bags", _PACK, ["Uline"], "Case", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Case"),
    _item("PG003", "Poly Bags – 32 inch", _PACK, [], "Roll", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Roll"),
    _item("PG004", "Poly Bags – 54 inch", _PACK, [], "Roll", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Roll"),
    _item("PG005", "Garment Hangers", _PACK, [], "Case", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Case"),
    _item("PG006", "VeeWash Laundry Bags", _PACK, [], "Case", "veewash", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Case"),
    _item("PG007", "Lost & Found Envelopes", _PACK, ["Amazon"], "Box", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Box"),
    _item("RS001", "Rinse Standard Bags", _RINSE, [], "Bundle", "tbd", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Bundle"),
    _item("RS002", "Rinse Flex Bags", _RINSE, [], "Bundle", "tbd", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Bundle"),
    _item("RS003", "Rinse Hang Dry Bags", _RINSE, [], "Bundle", "tbd", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Bundle"),
    _item("RS004", "Rinse Hang Dry Loops", _RINSE, [], "Pack", "tbd", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Pack"),
    _item("RS005", "Rinse Hang Dry Tag Holders", _RINSE, [], "Pack", "tbd", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Pack"),
    _item("CJ001", "Lint Rollers", _CLEAN, ["BJ's"], "Pack", "both", company_confirmed=True, vendor_confirmed=True, pack_size=4, stock_unit="Roller"),
    _item("CJ002", "Surface Cleaning Wipes", _CLEAN, ["BJ's"], "Pack", "both", company_confirmed=True, vendor_confirmed=True, pack_size=5, stock_unit="Container"),
    _item("CJ003", "Trash Bags – 6 Gallon, Black", _CLEAN, ["Amazon"], "Box", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Box"),
    _item("CJ004", "Trash Bags – 33 Gallon, Black", _CLEAN, ["BJ's"], "Box", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Box"),
    _item("CJ005", "Trash Bags – 55 Gallon, White", _CLEAN, ["Uline"], "Box", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Box"),
    _item("CJ006", "Room Air Freshener", _CLEAN, ["BJ's"], "Pack", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Pack"),
    _item("CJ007", "Fabuloso Floor Cleaner", _CLEAN, ["BJ's"], "Bottle", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Bottle"),
    _item("CJ008", "Lysol Multipurpose Cleaner", _CLEAN, ["BJ's"], "Bottle", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Bottle"),
    _item("PPE001", "Disposable Gloves – Large", _PPE, ["Costco"], "Box", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Box"),
    _item("PPE002", "Disposable Gloves – Medium", _PPE, ["Costco"], "Box", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Box"),
    _item("PPE003", "Disposable Face Masks", _PPE, ["Amazon"], "Box", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Box"),
    _item("RR001", "Toilet Paper", _REST, ["BJ's"], "Pack", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Pack"),
    _item("RR002", "Liquid Hand Soap", _REST, ["BJ's"], "Bottle", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Bottle"),
    _item("OS001", "Thermal Receipt Paper", _OFFICE, ["Amazon"], "Box", "both", company_confirmed=False, vendor_confirmed=True, pack_size=None, stock_unit="Box"),
    _item("OS002", "Brother Printer Toner", _OFFICE, ["Amazon"], "Cartridge", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Cartridge"),
    _item("OS003", "A4 Printer Paper", _OFFICE, ["Costco"], "Ream", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Ream"),
    _item("OS004", "Scotch Tape", _OFFICE, ["Amazon"], "Pack", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Pack"),
    _item("OS005", "Ballpoint Pens", _OFFICE, ["BJ's"], "Pack", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Pack"),
    _item("OS006", "Post-it Notes", _OFFICE, ["BJ's"], "Pack", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Pack"),
    _item("OS007", "Sharpie Permanent Markers", _OFFICE, ["BJ's"], "Pack", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Pack"),
    _item("OS008", "Office Envelopes", _OFFICE, ["Amazon"], "Box", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Box"),
    _item("OT001", "Metal Hooks", _TOOLS, [], "Pack", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Pack", inventory_type="DURABLE"),
    _item("OT002", "Steel Plates", _TOOLS, [], "Piece", "both", company_confirmed=False, vendor_confirmed=False, pack_size=1, stock_unit="Piece", inventory_type="DURABLE"),
    _item("OT003", "Bag Hooks", _TOOLS, [], "Pack", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Pack", inventory_type="DURABLE"),
    _item("OT004", "Folding Boards", _TOOLS, ["Amazon"], "Piece", "both", company_confirmed=False, vendor_confirmed=False, pack_size=1, stock_unit="Piece", inventory_type="DURABLE"),
    _item("IL001", "ID Cards", _ID, [], "Pack", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Pack"),
    _item("IL002", "ID Tags", _ID, [], "Pack", "both", company_confirmed=False, vendor_confirmed=False, pack_size=None, stock_unit="Pack"),
]

CATALOG_BY_SKU = {row["sku"]: row for row in CATALOG}


def resolve_company_slug(org_id: int, slug: str | None) -> str | None:
    """Map a tenant to washpro or veewash. Unknown tenants are not seeded."""
    text = (slug or "").strip().lower()
    if text in ("washpro", "veewash"):
        return text
    if int(org_id) == 1:
        return "washpro"
    if int(org_id) == 3:
        return "veewash"
    return None


def catalog_presence(entry: dict, slug: str | None) -> str:
    """How a proposed SKU should be inserted for this company.

    skip — wrong company, do not create.
    active — confirmed for this company.
    review — present but inactive until management confirms.
    """
    if slug not in ("washpro", "veewash"):
        return "skip"
    company = entry.get("company") or "tbd"
    confirmed = bool(entry.get("company_confirmed"))
    if company == "veewash" and slug != "veewash":
        return "skip"
    if company == "washpro" and slug != "washpro":
        return "skip"
    if not confirmed or company == "tbd" or not entry.get("vendor_confirmed"):
        # Confirmed company with an unconfirmed vendor still needs to be countable
        # when the company assignment itself is confirmed.
        if confirmed and company in ("both", "veewash", "washpro") and company != "tbd":
            if (company == "veewash" and slug != "veewash") or (company == "washpro" and slug != "washpro"):
                return "skip"
            if not entry.get("vendor_confirmed"):
                return "active"
            return "active"
        return "review"
    return "active"


def purchase_units_for_gap(stock_gap: Decimal, pack_size: Decimal | None) -> Decimal | None:
    """Round a stock-unit gap up to whole purchase units. Never negative."""
    if stock_gap <= 0:
        return Decimal("0")
    if pack_size is None or pack_size <= 0:
        return None
    return (stock_gap / pack_size).to_integral_value(rounding=ROUND_CEILING)


def suggest_reorder(item: dict, incoming_stock: Decimal = Decimal("0"), override_qty: Decimal | None = None) -> dict | None:
    """Return a shopping row, or None when the item does not need purchase."""
    flags: list[str] = []
    mode = str(item.get("tracking_mode") or "QUANTITY").upper()
    status = str(item.get("stock_status") or item.get("status_level") or "").upper()
    vendor = (item.get("vendor_name") or item.get("default_vendor_name") or "").strip()
    if not vendor:
        flags.append("missing_vendor")

    purchase_qty: Decimal | None
    stock_gap: Decimal | None = None
    level = None

    if mode == "STATUS":
        level = str(item.get("status_level") or "").upper()
        if level not in ("LOW", "OUT"):
            return None
        raw = item.get("status_out_qty") if level == "OUT" else item.get("status_low_qty")
        if raw in (None, "", 0, 0.0):
            raw = item.get("suggested_order_qty")
        if raw in (None, "", 0, 0.0):
            flags.append("missing_replenishment_qty")
            purchase_qty = None
        else:
            purchase_qty = Decimal(str(raw))
            if purchase_qty < 0:
                purchase_qty = Decimal("0")
    else:
        if status == STOCK_NOT_COUNTED or not _known_balance(item):
            return None
        on_hand = Decimal(str(item.get("current_on_hand") or 0))
        threshold = Decimal(str(item.get("reorder_level") if item.get("reorder_level") is not None else item.get("reorder_threshold") or 0))
        target = Decimal(str(item.get("target_stock") or 0))
        if on_hand > threshold and threshold > 0:
            return None
        if threshold <= 0 and on_hand > 0:
            return None
        if threshold <= 0 and target <= 0:
            flags.append("missing_threshold")
            purchase_qty = None
        elif target <= 0:
            flags.append("missing_target")
            purchase_qty = None
        else:
            stock_gap = target - on_hand - Decimal(str(incoming_stock or 0))
            if stock_gap < 0:
                stock_gap = Decimal("0")
            pack = item.get("pack_size")
            pack_dec = None if pack in (None, "") else Decimal(str(pack))
            if pack_dec is None or pack_dec <= 0:
                flags.append("missing_pack_size")
                purchase_qty = None
            else:
                purchase_qty = purchase_units_for_gap(stock_gap, pack_dec)
        if on_hand <= 0:
            level = "OUT"
        elif threshold > 0 and on_hand <= threshold:
            level = "LOW"
        else:
            level = "LOW" if threshold <= 0 else "OK"
            if level == "OK" and not flags:
                return None

    if override_qty is not None:
        purchase_qty = Decimal(str(override_qty))
        if purchase_qty < 0:
            purchase_qty = Decimal("0")

    if purchase_qty is not None and purchase_qty <= 0 and "missing_target" not in flags and mode != "STATUS":
        return None

    return {
        "id": item.get("id"),
        "sku": item.get("sku"),
        "name": item.get("name") or item.get("item_name"),
        "category": item.get("category_name") or item.get("category"),
        "category_id": item.get("category_id"),
        "vendor": vendor or None,
        "vendor_id": item.get("default_vendor_id"),
        "current_stock": item.get("current_on_hand"),
        "target_stock": item.get("target_stock"),
        "reorder_level": item.get("reorder_level") if item.get("reorder_level") is not None else item.get("reorder_threshold"),
        "incoming_stock": float(incoming_stock or 0),
        "stock_gap": float(stock_gap) if stock_gap is not None else None,
        "suggested_qty": float(purchase_qty) if purchase_qty is not None else None,
        "suggested_purchase_qty": float(purchase_qty) if purchase_qty is not None else None,
        "purchase_unit": item.get("purchase_unit") or item.get("unit") or item.get("unit_label"),
        "stock_unit": item.get("stock_unit") or item.get("unit_label") or item.get("unit"),
        "pack_size": item.get("pack_size"),
        "status": level,
        "tracking_mode": mode,
        "config_flags": flags,
        "needs_configuration": bool(flags),
        "default_unit_cost": item.get("default_unit_cost") or 0,
    }


def _known_balance(item: dict) -> bool:
    if item.get("balance_confirmed") in (1, True, "1"):
        return True
    if item.get("stock_status") and item.get("stock_status") != STOCK_NOT_COUNTED:
        return True
    if item.get("last_count_date") or item.get("last_count_at"):
        return True
    try:
        if Decimal(str(item.get("current_on_hand") or 0)) != 0:
            return True
    except Exception:
        return False
    return False


def expand_company_allocations(lines: list[dict], home_org: int) -> tuple[list[dict], bool]:
    """Split one purchased line across companies. Does not change the item's default vendor."""
    home = int(home_org)
    expanded: list[dict] = []
    needs_cross = False
    for raw in lines or []:
        allocations = raw.get("allocations") or []
        if not allocations:
            expanded.append(raw)
            receiving = int(raw.get("receiving_organization_id") or home)
            if receiving != home:
                needs_cross = True
            continue
        purchased = Decimal(str(raw.get("qty_ordered") or raw.get("qty") or 0))
        split = Decimal("0")
        for alloc in allocations:
            qty = Decimal(str(alloc.get("qty") if alloc.get("qty") is not None else alloc.get("qty_received") or 0))
            if qty < 0:
                raise ValueError("A company allocation cannot be negative")
            split += qty
            if qty == 0:
                continue
            receiving = int(alloc.get("organization_id") or home)
            if receiving != home:
                needs_cross = True
            copy = {k: v for k, v in raw.items() if k != "allocations"}
            copy["qty_ordered"] = float(qty)
            if raw.get("qty_received") is not None and not allocations:
                copy["qty_received"] = float(qty)
            else:
                copy.pop("qty_received", None)
            copy["receiving_organization_id"] = receiving
            expanded.append(copy)
        if split != purchased:
            raise ValueError("Company allocations must add up to the purchased quantity")
    return expanded, needs_cross


def plan_catalog(existing_items: list[dict], slug: str | None) -> dict:
    """Read-only reconciliation. A second pass with the planned SKUs adds nothing."""
    existing_skus = {
        str(item.get("sku") or "").strip().upper()
        for item in existing_items
        if str(item.get("sku") or "").strip()
    }
    rows = []
    claimed = set(existing_skus)
    for item in existing_items:
        name = item.get("item_name") or item.get("name") or ""
        sku = str(item.get("sku") or "").strip().upper()
        balance = item.get("on_hand_qty") if item.get("on_hand_qty") is not None else item.get("current_on_hand")
        base = {
            "existing": name,
            "existing_sku": sku or None,
            "balance": balance,
            "balances_preserved": True,
        }
        if sku in CATALOG_BY_SKU:
            entry = CATALOG_BY_SKU[sku]
            rows.append({
                **base,
                "proposed": entry["name"],
                "category": entry["category"],
                "default_vendor": entry["vendors"][0] if entry["vendors"] else None,
                "purchase_unit": entry["purchase_unit"],
                "pack_size": entry["pack_size"],
                "stock_unit": entry["stock_unit"],
                "company": entry["company"],
                "action": "already_mapped",
                "confirmation": _confirmation(entry),
            })
            claimed.add(sku)
            continue
        match = match_existing_item(name)
        if match.get("action") == "map":
            entry = CATALOG_BY_SKU[match["sku"]]
            presence = catalog_presence(entry, slug)
            if match["sku"] in claimed or presence == "skip":
                rows.append({
                    **base,
                    "proposed": entry["name"],
                    "category": entry["category"],
                    "default_vendor": entry["vendors"][0] if entry["vendors"] else None,
                    "purchase_unit": entry["purchase_unit"],
                    "pack_size": entry["pack_size"],
                    "stock_unit": entry["stock_unit"],
                    "company": entry["company"],
                    "action": "review_conflict" if match["sku"] in claimed else "review_wrong_company",
                    "confirmation": "Do not merge or activate this item automatically.",
                })
            else:
                rows.append({
                    **base,
                    "proposed": entry["name"],
                    "sku": entry["sku"],
                    "category": entry["category"],
                    "default_vendor": entry["vendors"][0] if entry["vendors"] and entry["vendor_confirmed"] else None,
                    "purchase_unit": entry["purchase_unit"],
                    "pack_size": entry["pack_size"],
                    "stock_unit": entry["stock_unit"],
                    "company": entry["company"],
                    "action": "map_preserve_balance",
                    "confirmation": _confirmation(entry),
                })
                claimed.add(entry["sku"])
            continue
        if match.get("action") == "review":
            rows.append({
                **base,
                "proposed": None,
                "category": match.get("category"),
                "action": "review_keep_separate",
                "confirmation": match.get("reason"),
            })
            continue
        rows.append({
            **base,
            "proposed": None,
            "action": "leave_unchanged",
            "confirmation": "No confident catalog match. Leave the item and its history in place.",
        })
    additions = []
    for entry in CATALOG:
        presence = catalog_presence(entry, slug)
        if presence == "skip" or entry["sku"] in claimed:
            continue
        additions.append({
            "sku": entry["sku"],
            "proposed": entry["name"],
            "category": entry["category"],
            "default_vendor": entry["vendors"][0] if entry["vendors"] and entry["vendor_confirmed"] and presence == "active" else None,
            "proposed_vendor": entry["vendors"][0] if entry["vendors"] else None,
            "purchase_unit": entry["purchase_unit"],
            "pack_size": entry["pack_size"],
            "stock_unit": entry["stock_unit"],
            "company": entry["company"],
            "action": "add_uncounted" if presence == "active" else "add_for_review",
            "confirmation": _confirmation(entry),
            "balance": None,
        })
        claimed.add(entry["sku"])
    return {
        "company": slug,
        "rows": rows,
        "add": additions,
        "historical_records_preserved": True,
    }


def _confirmation(entry: dict) -> str | None:
    notes = []
    if not entry.get("company_confirmed"):
        notes.append("Company applicability needs confirmation")
    if not entry.get("vendor_confirmed"):
        notes.append("Vendor needs confirmation")
    if entry.get("pack_size") in (None, 0):
        notes.append("Pack size needs confirmation")
    return "; ".join(notes) or None


def group_shopping(rows: list[dict], by: str = "vendor") -> list[dict]:
    key_name = "vendor" if by == "vendor" else "category"
    buckets: dict[str, list] = {}
    for row in rows:
        label = row.get(key_name) or ("Vendor not set" if by == "vendor" else "Uncategorized")
        buckets.setdefault(label, []).append(row)
    groups = []
    for label in sorted(buckets, key=lambda s: (s in ("Vendor not set", "Uncategorized"), s.lower())):
        groups.append({"label": label, "items": buckets[label]})
    return groups


def normalize_item_name(name: str) -> str:
    text = (name or "").lower()
    for ch in ("–", "—", "-", "_", "/", ",", ".", "'", '"'):
        text = text.replace(ch, " ")
    return " ".join(text.split())


def match_existing_item(name: str) -> dict:
    """Map an existing item name to a catalog SKU.

    Returns action:
      map — confident, same product
      review — keep the item, do not assign this SKU
      none — no opinion
    """
    n = normalize_item_name(name)
    if not n:
        return {"action": "none"}

    if "poly" in n and any(tok in n.split() or tok in n for tok in ("40", "52", "40 inch", "52 inch")):
        return {
            "action": "review",
            "category": _PACK,
            "reason": "Existing poly bag dimension differs from 32 inch and 54 inch. Not merged.",
        }
    if any(tok in n for tok in ("printer paper", "copy paper")) and "a4" not in n and "thermal" not in n and "receipt" not in n and "ticket" not in n:
        return {
            "action": "review",
            "category": _OFFICE,
            "reason": "Printer paper was not assumed to be A4 printer paper.",
        }
    if ("rinse" in n and "wf" in n and "full" in n) or ("rinse" in n and "full bag" in n):
        return {
            "action": "review",
            "category": _RINSE,
            "reason": "Rinse WF Full Bags were not merged into Rinse Standard Bags.",
        }

    sku = _confident_sku(n)
    if not sku:
        return {"action": "none"}
    entry = CATALOG_BY_SKU[sku]
    return {"action": "map", "sku": sku, "category": entry["category"], "name": entry["name"]}


def _confident_sku(n: str) -> str | None:
    if "tide" in n and "hypo" not in n:
        return "LC001"
    if "downy" in n:
        return "LC002"
    if "ultra clean" in n:
        return "LC003"
    if "oxiclean" in n or "oxi clean" in n:
        return "LC004"
    if "dryer sheet" in n:
        return "LC005"
    if "clorox" in n or (n.strip() in ("bleach", "clorox bleach") or "bleach" in n and "color" not in n):
        return "LC006"
    if "aura" in n or "drop off" in n or "dropoff" in n:
        hypo = "hypo" in n
        soft = "soft" in n
        if hypo and soft:
            return "LC010"
        if hypo:
            return "LC009"
        if soft:
            return "LC008"
        return "LC007"
    if "reject" in n and "large" in n:
        return "LB001"
    if "reject" in n and "small" in n:
        return "LB002"
    if "redry" in n or "re dry" in n or "re-dry" in n:
        if "green" in n:
            return "LB003"
        if "purple" in n:
            return "LB004"
    if "sorting" in n and ("mesh" in n or "yellow" in n):
        return "LB005"
    if "lint roller" in n:
        return "CJ001"
    if "wipe" in n and ("surface" in n or "cleaning" in n):
        return "CJ002"
    if "thermal" in n or "receipt paper" in n or "ticket paper" in n:
        return "OS001"
    if "a4" in n and "paper" in n:
        return "OS003"
    if "32" in n and "poly" in n:
        return "PG003"
    if "54" in n and "poly" in n:
        return "PG004"
    return None


def shopping_plaintext(groups: list[dict]) -> str:
    lines = ["Items to Order", ""]
    for group in groups:
        lines.append(str(group.get("label") or "Vendor"))
        for item in group.get("items") or []:
            qty = item.get("suggested_purchase_qty")
            unit = item.get("purchase_unit") or ""
            if qty is None:
                lines.append(f"- {item.get('name')}: needs configuration")
            else:
                qty_txt = int(qty) if float(qty) == int(float(qty)) else qty
                lines.append(f"- {item.get('name')}: Order {qty_txt} {unit}".rstrip())
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def catalog_sku_count() -> int:
    return len(CATALOG)


def entry_as_public(entry: dict) -> dict[str, Any]:
    return {
        "sku": entry["sku"],
        "name": entry["name"],
        "category": entry["category"],
        "vendors": entry["vendors"],
        "purchase_unit": entry["purchase_unit"],
        "company": entry["company"],
        "company_confirmed": entry["company_confirmed"],
        "vendor_confirmed": entry["vendor_confirmed"],
        "pack_size": entry["pack_size"],
    }
