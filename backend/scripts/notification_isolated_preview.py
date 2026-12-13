"""Local notification screens against MySQL on 127.0.0.1:3307 only.

This process does not import the production app and does not read Azure settings.
Provider results shown here are simulated. They are not device receipts.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import mysql.connector
from flask import Flask, jsonify, request

HOST = "127.0.0.1"
PORT = 3307
DATABASE = "notification_infra_v2_test"
NOW = datetime.now(timezone.utc).replace(tzinfo=None)

app = Flask(__name__)


def _connect():
    if HOST != "127.0.0.1":
        raise RuntimeError("preview refused a non-local database")
    return mysql.connector.connect(
        host=HOST,
        port=PORT,
        user="root",
        database=DATABASE,
        autocommit=False,
        connection_timeout=5,
    )


def _seed(cursor) -> None:
    cursor.execute(
        """
        INSERT IGNORE INTO tenant_entitlements (organization_id, module_key, enabled)
        VALUES (1,'notifications',1),(3,'notifications',1)
        """
    )
    cursor.execute(
        """
        INSERT IGNORE INTO notification_outbox (
          organization_id, module_key, event_key, idempotency_key, title, body,
          payload_json, status, attempt_count, next_attempt_at, created_at
        ) VALUES
          (1,'tasks','tasks.assigned','preview-washpro','Fold line','Bag 1842 needs a fold check',
           '{"recipient_user_ids":[41],"open_path":"/pin"}','partial',2,%s,%s),
          (3,'inventory','inventory.low_stock','preview-veewash','Tide','Tide is below the reorder point',
           '{"recipient_user_ids":[41],"open_path":"/pin"}','accepted',1,%s,%s)
        """,
        (NOW, NOW, NOW, NOW),
    )
    cursor.execute("SELECT id, organization_id, idempotency_key FROM notification_outbox WHERE idempotency_key LIKE 'preview-%'")
    rows = {row["idempotency_key"]: row for row in cursor.fetchall()}
    washpro = rows["preview-washpro"]["id"]
    veewash = rows["preview-veewash"]["id"]
    cursor.execute(
        """
        INSERT IGNORE INTO notification_deliveries (
          organization_id, outbox_id, user_id, status, attempt_count, provider_notification_id,
          idempotency_key, last_error, next_attempt_at, created_at
        ) VALUES
          (1,%s,41,'accepted',1,'sim-accepted','preview-washpro:41',NULL,%s,%s),
          (1,%s,42,'dead',3,NULL,'preview-washpro:42','provider timeout',%s,%s),
          (3,%s,41,'accepted',1,'sim-veewash','preview-veewash:41',NULL,%s,%s)
        """,
        (washpro, NOW, NOW, washpro, NOW, NOW, veewash, NOW, NOW),
    )
    cursor.execute(
        """
        INSERT IGNORE INTO notification_inbox (
          organization_id, user_id, outbox_id, title, body, deep_link, created_at
        ) VALUES
          (1,41,%s,'Fold line','Bag 1842 needs a fold check','/pin',%s),
          (3,41,%s,'Tide','Tide is below the reorder point','/pin',%s)
        """,
        (washpro, NOW, veewash, NOW),
    )
    cursor.execute(
        """
        INSERT IGNORE INTO push_device_registrations (
          organization_id, user_id, external_id, subscription_id, platform, opted_in,
          provider_sync, status, relink_blocked, device_class, detail_suppressed, updated_at
        ) VALUES
          (1,41,'lo-1-41','11111111-1111-4111-8111-111111111141','ios',1,'confirmed','active',0,'personal_employee',0,%s),
          (1,42,'lo-1-42','22222222-2222-4222-8222-222222222242','ios',1,'confirmed','active',0,'shared_operational',0,%s),
          (3,41,'lo-3-41','33333333-3333-4333-8333-333333333341','ios',1,'confirmed','active',0,'personal_management',0,%s)
        """,
        (NOW, NOW, NOW),
    )


def _state(cursor, organization_id: int, user_id: int) -> dict:
    from backend.notification_outbox import inbox_for_user, list_recent_events

    cursor.execute(
        """
        SELECT user_id, device_class, status, detail_suppressed
        FROM push_device_registrations
        WHERE organization_id=%s
        ORDER BY user_id
        """,
        (organization_id,),
    )
    devices = [dict(row) for row in cursor.fetchall()]
    inbox = inbox_for_user(cursor, organization_id, user_id)
    history = list_recent_events(cursor, organization_id)
    return {
        "organization_id": organization_id,
        "company": "Washpro" if organization_id == 1 else "VeeWash",
        "user_id": user_id,
        "devices": devices,
        "inbox": inbox,
        "history": history,
        "provider_mode": "simulated",
        "device_receipt": "unconfirmed",
    }


@app.get("/")
def page():
    return """<!doctype html>
<html lang="en">
<head>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Notifications isolated preview</title>
  <style>
    body { font-family: system-ui, sans-serif; margin: 16px; background: #f4f6f8; color: #17202a; }
    header, section { background: white; border-radius: 12px; padding: 16px; margin-bottom: 12px; }
    button { margin-right: 8px; margin-top: 8px; padding: 8px 12px; }
    .meta { color: #52606d; font-size: 14px; }
    .row { padding: 8px 0; border-top: 1px solid #e4e7eb; }
  </style>
</head>
<body>
  <header>
    <h1 id="title">Notifications</h1>
    <p class="meta" id="company">Company</p>
    <p class="meta">Simulated provider. A provider id is not a confirmed device receipt.</p>
    <button id="washpro" type="button">Washpro</button>
    <button id="veewash" type="button">VeeWash</button>
    <button id="language" type="button">ES</button>
  </header>
  <section>
    <h2 id="health-label">Queue</h2>
    <p id="health"></p>
    <div id="events"></div>
  </section>
  <section>
    <h2 id="device-label">Devices</h2>
    <div id="devices"></div>
  </section>
  <section>
    <h2 id="inbox-label">Inbox</h2>
    <p id="unread"></p>
    <div id="inbox"></div>
    <button id="back" type="button">Home</button>
  </section>
  <script>
    const copy = {
      en: { title: "Notifications", queue: "Queue", devices: "Devices", inbox: "Inbox", unread: "Unread", retry: "Retry failed recipients", read: "Mark read", home: "Home", lock: "Lock shared phone" },
      es: { title: "Notificaciones", queue: "Cola", devices: "Dispositivos", inbox: "Bandeja", unread: "No leídas", retry: "Reintentar destinatarios fallidos", read: "Marcar leída", home: "Inicio", lock: "Bloquear teléfono compartido" }
    };
    let org = 1;
    let user = 41;
    let lang = "en";
    const text = (id, value) => { document.getElementById(id).textContent = value; };
    async function load() {
      const labels = copy[lang];
      text("title", labels.title);
      text("health-label", labels.queue);
      text("device-label", labels.devices);
      text("inbox-label", labels.inbox);
      text("back", labels.home);
      const state = await fetch(`/api/state?organization_id=${org}&user_id=${user}`).then((res) => res.json());
      text("company", `${state.company} · user ${state.user_id} · ${state.provider_mode}`);
      const health = state.history.health || {};
      text("health", `Pending ${health.pending || 0} · dead ${health.dead || 0} · dispatch ${state.history.dispatch}`);
      document.getElementById("events").innerHTML = (state.history.events || []).map((event) => `
        <div class="row">${event.event_key} · ${event.status}
          · ${event.provider_notification_id || "provider not accepted"}
          · device delivery unconfirmed
          ${event.status === "dead" || event.status === "partial" ? `<button data-retry="${event.id}" type="button">${labels.retry}</button>` : ""}
        </div>`).join("");
      document.getElementById("devices").innerHTML = (state.devices || []).map((device) => `
        <div class="row">Employee ${device.user_id} · ${device.device_class || "unclassified"} · ${device.status}
          <button data-lock="${device.user_id}" type="button">${labels.lock}</button>
        </div>`).join("");
      text("unread", `${labels.unread}: ${state.inbox.unread}`);
      document.getElementById("inbox").innerHTML = (state.inbox.items || []).map((item) => `
        <div class="row">
          <button data-open="${item.id}" type="button">${item.title}</button>
          <div class="meta">${item.read_at ? labels.read : item.body} · ${item.deep_link}</div>
        </div>`).join("");
      document.querySelectorAll("[data-retry]").forEach((button) => button.onclick = () => act("/api/retry", { organization_id: org, outbox_id: Number(button.dataset.retry) }));
      document.querySelectorAll("[data-open]").forEach((button) => button.onclick = () => act("/api/read", { organization_id: org, user_id: user, inbox_id: Number(button.dataset.open) }));
      document.querySelectorAll("[data-lock]").forEach((button) => button.onclick = () => act("/api/lock", { organization_id: org, user_id: Number(button.dataset.lock) }));
    }
    async function act(url, body) {
      await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      await load();
    }
    document.getElementById("washpro").onclick = () => { org = 1; user = 41; load(); };
    document.getElementById("veewash").onclick = () => { org = 3; user = 41; load(); };
    document.getElementById("language").onclick = () => { lang = lang === "en" ? "es" : "en"; document.getElementById("language").textContent = lang === "en" ? "ES" : "EN"; load(); };
    document.getElementById("back").onclick = () => load();
    load();
  </script>
</body>
</html>"""


@app.get("/api/state")
def state():
    organization_id = int(request.args.get("organization_id") or 1)
    user_id = int(request.args.get("user_id") or 41)
    if organization_id not in {1, 3}:
        return jsonify({"error": "unknown_company"}), 403
    conn = _connect()
    cursor = conn.cursor(dictionary=True)
    try:
        _seed(cursor)
        conn.commit()
        return jsonify(_state(cursor, organization_id, user_id))
    finally:
        cursor.close()
        conn.close()


@app.post("/api/retry")
def retry():
    from backend.notification_outbox import requeue_failed_recipients

    body = request.get_json(force=True)
    conn = _connect()
    cursor = conn.cursor(dictionary=True)
    try:
        result = requeue_failed_recipients(cursor, int(body["organization_id"]), int(body["outbox_id"]), now=NOW)
        conn.commit()
        return jsonify(result)
    finally:
        cursor.close()
        conn.close()


@app.post("/api/read")
def read():
    from backend.notification_outbox import mark_inbox_read

    body = request.get_json(force=True)
    conn = _connect()
    cursor = conn.cursor(dictionary=True)
    try:
        ok = mark_inbox_read(
            cursor,
            int(body["organization_id"]),
            int(body["user_id"]),
            int(body["inbox_id"]),
            now=NOW,
        )
        conn.commit()
        return jsonify({"ok": ok})
    finally:
        cursor.close()
        conn.close()


@app.post("/api/lock")
def lock():
    from backend.push_devices import CursorDeviceStore, suspend_shared_devices

    body = request.get_json(force=True)
    conn = _connect()
    cursor = conn.cursor(dictionary=True)
    try:
        result = suspend_shared_devices(
            CursorDeviceStore(cursor),
            int(body["organization_id"]),
            int(body["user_id"]),
            None,
            NOW,
        )
        conn.commit()
        return jsonify(result)
    finally:
        cursor.close()
        conn.close()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8097, debug=False)
