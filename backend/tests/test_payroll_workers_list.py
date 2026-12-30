from backend.payroll_schedule import list_workers


class _Cursor:
    def __init__(self):
        self._rows = []

    def execute(self, sql, params=None):
        text = " ".join(str(sql).split())
        if "FROM users u" in text:
            self._rows = [{"user_id": 5}, {"user_id": 10}]
        else:
            self._rows = []

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


class _Conn:
    def cursor(self, dictionary=False):
        return _Cursor()


def test_list_workers_skips_system_users(monkeypatch):
    monkeypatch.setattr("backend.payroll_schedule.seed_schedule_defaults", lambda cursor, org: None)
    monkeypatch.setattr("backend.payroll_worker_defaults.backfill_payroll_worker_defaults", lambda conn, org: None)
    monkeypatch.setattr("backend.payroll_schedule._users_list_filter", lambda cursor: "1=1")
    monkeypatch.setattr("backend.payroll_schedule._cursor", lambda conn: _Cursor())
    monkeypatch.setattr("backend.payroll_schedule._system_user_ids", lambda conn, user_ids: {5})
    monkeypatch.setattr("backend.payroll_schedule._schedule_grid_display_name_expr", lambda cursor: "u.id")

    def fake_ensure(conn, org, uid, sync_category=True):
        if int(uid) == 5:
            raise ValueError("System users (not on payroll) cannot be added to the schedule")
        return {"user_id": uid, "active": 1, "default_hourly_rate": 17}

    monkeypatch.setattr("backend.payroll_schedule.ensure_worker_profile", fake_ensure)
    rows = list_workers(_Conn(), 1, active_only=False)
    assert [row["user_id"] for row in rows] == [10]
