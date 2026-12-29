from backend.rinse_identity_review import CLASSIFICATIONS, confirm_mapping


class _Cursor:
    def __init__(self, user=None, existing=None):
        self.user = user
        self.existing = existing
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append((sql, params))

    def fetchone(self):
        sql = self.statements[-1][0]
        if "FROM users u" in sql:
            return self.user
        if "FROM rinse_folding_user_map" in sql:
            return self.existing
        return None

    def fetchall(self):
        return []


def test_classifications_include_non_employee_outcomes():
    assert "external_rinse" in CLASSIFICATIONS
    assert "test_account" in CLASSIFICATIONS
    assert "other_non_employee" in CLASSIFICATIONS


def test_mapping_rejects_user_from_another_tenant():
    cursor = _Cursor(user=None)
    try:
        confirm_mapping(cursor, 3, rinse_user_name="Scan Name", user_id=9)
        assert False, "expected tenant rejection"
    except ValueError as exc:
        assert "organization" in str(exc)


def test_mapping_rejects_silent_reassignment(monkeypatch):
    cursor = _Cursor(user={"id": 4, "organization_id": 3}, existing={"user_id": 8, "rinse_user_name": "Scan Name"})
    monkeypatch.setattr("backend.rinse_identity_review.get_user_map", lambda *args, **kwargs: {"user_id": 8})
    monkeypatch.setattr("backend.rinse_identity_review.list_reviews", lambda *args, **kwargs: {})
    monkeypatch.setattr(
        "backend.rinse_identity_review.load_identity_maps",
        lambda *args, **kwargs: {"by_rinse": {"scan name": 8}, "ambiguous_rinse": []},
    )
    try:
        confirm_mapping(cursor, 3, rinse_user_name="Scan Name", user_id=4)
        assert False, "expected duplicate rejection"
    except ValueError as exc:
        assert "already mapped" in str(exc)


def test_non_employee_classification_blocks_mapping(monkeypatch):
    cursor = _Cursor(user={"id": 4, "organization_id": 3})
    monkeypatch.setattr("backend.rinse_identity_review.list_reviews", lambda *args, **kwargs: {
        "scan name": {"classification": "external_rinse"}
    })
    try:
        confirm_mapping(cursor, 3, rinse_user_name="Scan Name", user_id=4)
        assert False, "expected non-employee rejection"
    except ValueError as exc:
        assert "non-employee" in str(exc)
