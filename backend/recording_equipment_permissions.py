"""Explicit tenant role grants for signed-in Recording Equipment access."""

from mysql.connector import ProgrammingError, errorcode

VIEW = "recording_equipment.status.view"
RETURNS = "recording_equipment.returns.record"
MANAGE = "recording_equipment.register.manage"
PERMISSION_KEYS = frozenset({VIEW, RETURNS, MANAGE})


def _explicit_keys(cursor, user_id: int, organization_id: int | None) -> set[str]:
    # A caller without a tenant context (the app-user permission resolver) uses
    # the active account's persisted tenant. A scoped caller narrows it further.
    scope_sql = "" if organization_id is None else "AND u.organization_id = %s"
    params = (int(user_id), VIEW, RETURNS, MANAGE)
    if organization_id is not None:
        params += (organization_id,)
    try:
        cursor.execute(
            f"""
            SELECT DISTINCT p.perm_key
            FROM users u
            JOIN user_roles ur ON ur.user_id = u.id
            JOIN roles r ON r.id = ur.role_id AND r.organization_id = u.organization_id
            JOIN role_permissions rp ON rp.role_id = r.id
            JOIN permissions p ON p.id = rp.permission_id
            WHERE u.id = %s AND u.active = 1 AND u.organization_id > 0
              AND p.perm_key IN (%s, %s, %s)
              {scope_sql}
            """,
            params,
        )
        rows = cursor.fetchall()
    except ProgrammingError as exc:
        # Older schemas without the scoped RBAC columns cannot grant equipment access.
        if exc.errno in (errorcode.ER_BAD_FIELD_ERROR, errorcode.ER_NO_SUCH_TABLE):
            return set()
        raise
    return {
        row["perm_key"] if isinstance(row, dict) else row[0] for row in rows
    }.intersection(PERMISSION_KEYS)


def explicit_permission_keys(cursor, organization_id: int, user_id: int) -> set[str]:
    """Return only the app user's explicit grants in the requested tenant."""
    organization_id = int(organization_id or 0)
    if organization_id <= 0:
        return set()
    return _explicit_keys(cursor, user_id, organization_id)


def explicit_permission_keys_for_app_user(cursor, user_id: int) -> set[str]:
    """Like explicit_permission_keys, using the active account's stored tenant."""
    return _explicit_keys(cursor, user_id, None)
