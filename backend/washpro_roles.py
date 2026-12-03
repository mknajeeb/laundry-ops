"""Application permission roles, separate from payroll employment classification."""

from __future__ import annotations


def _token(value) -> str:
    return str(value or "").upper().strip()


def permission_role_ids(rows, tokens):
    """Map permission codes or their labels to role ids.

    ``rows`` must already be ordered so the preferred role for a repeated
    code or label comes first. A payroll classification is not a permission
    unless that exact text is the permission's own code or label.
    Returns ``(role_ids, None)`` or ``(None, missing_tokens)``.
    """
    ordered = []
    seen_tokens = set()
    for raw in tokens or []:
        token = _token(raw)
        if not token or token in seen_tokens:
            continue
        seen_tokens.add(token)
        ordered.append(token)
    if not ordered:
        return [], None

    by_code = {}
    by_name = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        try:
            role_id = int(row["id"])
        except (KeyError, TypeError, ValueError):
            continue
        code = _token(row.get("code"))
        name = _token(row.get("name"))
        if code and code not in by_code:
            by_code[code] = role_id
        if name and name not in by_name:
            by_name[name] = role_id

    ids = []
    seen_ids = set()
    missing = []
    for token in ordered:
        role_id = by_code.get(token)
        if role_id is None:
            role_id = by_name.get(token)
        if role_id is None:
            missing.append(token)
            continue
        if role_id not in seen_ids:
            seen_ids.add(role_id)
            ids.append(role_id)
    if missing:
        return None, missing
    return ids, None


def role_codes_from_rows(rows) -> list[str]:
    """Permission codes only. Role labels are not returned as if they were codes."""
    found = []
    seen = set()
    for row in rows or []:
        raw = row.get("code") if isinstance(row, dict) else row[0]
        token = _token(raw)
        if token and token not in seen:
            seen.add(token)
            found.append(token)
    return found
