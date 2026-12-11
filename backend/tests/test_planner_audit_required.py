"""A recurring change is kept only together with its audit row."""

from backend.operations_planner_v2_store import PlannerAuditError, write_planner_audit


def test_a_missing_audit_table_refuses_the_change(monkeypatch):
    monkeypatch.setattr(
        "backend.operations_planner_v2_store.table_exists",
        lambda *_args, **_kwargs: False,
    )
    try:
        write_planner_audit(object(), 3, 15, {"action": "series_deactivated", "task_code": "floor"})
    except PlannerAuditError as exc:
        assert "not kept" in str(exc)
        assert "ops_planner_audit" in str(exc)
    else:
        raise AssertionError("missing audit table allowed the change")


def test_a_missing_actor_refuses_the_change(monkeypatch):
    monkeypatch.setattr(
        "backend.operations_planner_v2_store.table_exists",
        lambda *_args, **_kwargs: True,
    )
    try:
        write_planner_audit(object(), 3, None, {"action": "recurrence_restored"})
    except PlannerAuditError as exc:
        assert "acting user" in str(exc)
    else:
        raise AssertionError("anonymous recurrence change was accepted")


def test_a_failed_insert_refuses_the_change(monkeypatch):
    monkeypatch.setattr(
        "backend.operations_planner_v2_store.table_exists",
        lambda *_args, **_kwargs: True,
    )

    class Broken:
        def execute(self, *_args, **_kwargs):
            raise RuntimeError("disk full")

    try:
        write_planner_audit(Broken(), 1, 101, {"action": "recurrence_created", "employees": [107]})
    except PlannerAuditError as exc:
        assert "could not be written" in str(exc)
    else:
        raise AssertionError("failed audit insert allowed the change")
