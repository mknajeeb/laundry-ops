"""HTTP routes for inventory v3. Registered from inventory_routes so auth helpers stay shared."""

from __future__ import annotations

from flask import Response, jsonify, request, send_file

from backend.db import get_db
from backend.rinse_scan_time import json_safe_rinse


def register_inventory_v3_routes(app, *, _me, _admin, _supervisor, _is_admin, _is_supervisor, _roles) -> None:
    def _body():
        return request.get_json(silent=True) or {}

    @app.route("/inventory/shopping-list", methods=["GET", "PUT"])
    def inventory_shopping_list():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code, org_id = _me(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import build_shopping_list, save_shopping_override

            if request.method == "PUT":
                if not _is_supervisor(_roles(me)):
                    return jsonify({"error": "Forbidden"}), 403
                data = _body()
                qty = data.get("purchase_qty")
                vendor_id = data.get("vendor_id")
                out = save_shopping_override(
                    cursor, org_id, int(data["item_id"]),
                    None if qty in (None, "") else float(qty),
                    me.get("display_name") or "Manager",
                    int(vendor_id) if vendor_id else None,
                )
                conn.commit()
                return jsonify(out)
            data = build_shopping_list(cursor, org_id)
            if not _is_supervisor(_roles(me)):
                for row in data.get("items") or []:
                    row.pop("default_unit_cost", None)
            return jsonify(json_safe_rinse(data))
        except (ValueError, KeyError) as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/settings/quick-check", methods=["PUT"])
    def inventory_quick_check_selection():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            _me_row, err_resp, err_code, org_id = _admin(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import save_quick_check_selection

            out = save_quick_check_selection(cursor, org_id, _body().get("item_ids") or [])
            conn.commit()
            return jsonify(out)
        except ValueError as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/catalog/preview", methods=["GET"])
    def inventory_catalog_preview():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            _me_row, err_resp, err_code, org_id = _admin(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import catalog_preview

            return jsonify(json_safe_rinse(catalog_preview(cursor, org_id)))
        except Exception as e:
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/companies", methods=["GET"])
    def inventory_companies():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            _me_row, err_resp, err_code, org_id = _supervisor(cursor)
            if err_resp:
                return err_resp, err_code
            cursor.execute(
                "SELECT id, name, slug FROM organizations WHERE slug IN ('veewash', 'washpro') ORDER BY name"
            )
            return jsonify({"companies": cursor.fetchall() or [], "current_organization_id": org_id})
        except Exception as e:
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/catalog/migrate", methods=["POST"])
    def inventory_catalog_migrate():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            _me_row, err_resp, err_code, org_id = _admin(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import maybe_migrate_catalog

            summary = maybe_migrate_catalog(cursor, org_id, force=True)
            conn.commit()
            return jsonify(json_safe_rinse(summary or {"status": "already_applied"}))
        except Exception as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/items/<int:item_id>/delete", methods=["POST"])
    def inventory_item_delete(item_id: int):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            _me_row, err_resp, err_code, org_id = _admin(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import delete_item_if_unused

            out = delete_item_if_unused(cursor, org_id, item_id)
            conn.commit()
            return jsonify(out)
        except ValueError as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/items/merge", methods=["POST"])
    def inventory_item_merge():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code, org_id = _admin(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import merge_items

            data = _body()
            out = merge_items(
                cursor, org_id, int(data["source_id"]), int(data["target_id"]),
                me.get("display_name") or "Admin",
            )
            conn.commit()
            return jsonify(out)
        except (ValueError, KeyError) as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/categories/<int:category_id>", methods=["DELETE"])
    def inventory_category_delete(category_id: int):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            _me_row, err_resp, err_code, org_id = _admin(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import delete_category_if_unused

            out = delete_category_if_unused(cursor, org_id, category_id)
            conn.commit()
            return jsonify(out)
        except ValueError as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/purchases", methods=["POST"])
    def inventory_record_purchase():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code, org_id = _supervisor(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import notify_inventory_event, save_purchase_document

            data = _body()
            data["allow_cross_company"] = _is_admin(_roles(me))
            user_id = int(me["user_id"]) if me.get("user_id") else None
            out = save_purchase_document(cursor, org_id, data, user_id, me.get("display_name") or "Manager")
            conn.commit()
            if data.get("receive_now") and not out.get("idempotent"):
                notify_inventory_event(cursor, org_id, "inventory.purchase.received", "Purchase received", out.get("internal_number") or "Invoice saved")
                conn.commit()
            return jsonify(json_safe_rinse(out))
        except ValueError as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/invoices", methods=["GET"])
    def inventory_invoices():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            _me_row, err_resp, err_code, org_id = _supervisor(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import list_invoices, rinse_summary

            rows = list_invoices(
                cursor, org_id,
                vendor_id=request.args.get("vendor_id") or None,
                status=request.args.get("status") or None,
                rinse_status=request.args.get("rinse_status") or None,
                search=request.args.get("search") or None,
                date_from=request.args.get("from") or None,
                date_to=request.args.get("to") or None,
            )
            return jsonify(json_safe_rinse({"invoices": rows, "summary": rinse_summary(cursor, org_id)}))
        except Exception as e:
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/orders/<int:order_id>/files", methods=["POST"])
    def inventory_order_file_upload(order_id: int):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code, org_id = _supervisor(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import attach_invoice_file, save_invoice_file

            upload = request.files.get("file")
            if not upload:
                return jsonify({"error": "Choose a file"}), 400
            shared = request.args.get("shared") in ("1", "true")
            internal = request.args.get("internal") in ("1", "true")
            if shared and not _is_admin(_roles(me)):
                return jsonify({"error": "Forbidden"}), 403
            meta = save_invoice_file(org_id, order_id, upload.filename or "invoice", upload.read(), upload.mimetype or "")
            out = attach_invoice_file(cursor, org_id, order_id, meta, shared=shared, internal=internal)
            conn.commit()
            return jsonify(out)
        except ValueError as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/orders/<int:order_id>/files/<file_id>", methods=["GET"])
    def inventory_order_file_download(order_id: int, file_id: str):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code, org_id = _me(cursor, allow_rinse=True)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import invoice_file_path, rinse_may_download_file

            rs = _roles(me)
            if "RINSE" in rs and not _is_supervisor(rs):
                cursor.execute(
                    "SELECT rinse_shared, shared_attachment_json FROM inventory_orders WHERE id = %s AND organization_id = %s",
                    (order_id, org_id),
                )
                row = cursor.fetchone() or {}
                if not rinse_may_download_file(row.get("rinse_shared"), row.get("shared_attachment_json"), file_id):
                    return jsonify({"error": "Forbidden"}), 403
            return send_file(invoice_file_path(org_id, order_id, file_id), as_attachment=True)
        except ValueError as e:
            return jsonify({"error": str(e)}), 404
        except Exception as e:
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/invoices/<int:order_id>/share", methods=["POST"])
    def inventory_share_invoice(order_id: int):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code, org_id = _admin(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import share_invoice_with_rinse

            data = _body()
            out = share_invoice_with_rinse(
                cursor, org_id, order_id, me.get("display_name") or "Admin",
                claim_amount=data.get("claim_amount"),
            )
            conn.commit()
            return jsonify(out)
        except ValueError as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/invoices/<int:order_id>/claim", methods=["PUT"])
    def inventory_set_claim(order_id: int):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            _me_row, err_resp, err_code, org_id = _admin(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import set_rinse_claim

            data = _body()
            out = set_rinse_claim(cursor, org_id, order_id, data.get("amount") or 0, bool(data.get("eligible", True)))
            conn.commit()
            return jsonify(out)
        except ValueError as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/rinse/submissions", methods=["POST"])
    def inventory_rinse_submit():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code, org_id = _admin(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import create_rinse_submission

            user_id = int(me["user_id"]) if me.get("user_id") else None
            out = create_rinse_submission(cursor, org_id, _body(), user_id, me.get("display_name") or "Admin")
            conn.commit()
            return jsonify(out)
        except ValueError as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/rinse/payments", methods=["POST"])
    def inventory_rinse_payment():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code, org_id = _admin(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import record_rinse_payment

            user_id = int(me["user_id"]) if me.get("user_id") else None
            out = record_rinse_payment(cursor, org_id, _body(), user_id, me.get("display_name") or "Admin")
            conn.commit()
            return jsonify(out)
        except ValueError as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/rinse/payments/<int:payment_id>/reverse", methods=["POST"])
    def inventory_rinse_reverse(payment_id: int):
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code, org_id = _admin(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import reverse_rinse_payment

            out = reverse_rinse_payment(
                cursor, org_id, payment_id, me.get("display_name") or "Admin", _body().get("reason") or "",
            )
            conn.commit()
            return jsonify(out)
        except ValueError as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            conn.rollback()
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/rinse/shared", methods=["GET"])
    def inventory_rinse_shared():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            me, err_resp, err_code, org_id = _me(cursor, allow_rinse=True)
            if err_resp:
                return err_resp, err_code
            rs = _roles(me)
            if "RINSE" not in rs and not _is_admin(rs):
                return jsonify({"error": "Forbidden"}), 403
            from backend.inventory_v3 import rinse_shared_view

            return jsonify(json_safe_rinse(rinse_shared_view(cursor, org_id)))
        except Exception as e:
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()

    @app.route("/inventory/reports/export", methods=["GET"])
    def inventory_report_export():
        conn = get_db()
        cursor = conn.cursor(dictionary=True)
        try:
            _me_row, err_resp, err_code, org_id = _supervisor(cursor)
            if err_resp:
                return err_resp, err_code
            from backend.inventory_v3 import export_report_csv

            report = request.args.get("report") or "current"
            csv_text = export_report_csv(cursor, org_id, report, request.args.get("from"), request.args.get("to"))
            return Response(
                csv_text,
                mimetype="text/csv",
                headers={"Content-Disposition": f"attachment; filename=inventory-{report}.csv"},
            )
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            return jsonify({"error": str(e)}), 500
        finally:
            cursor.close()
            conn.close()
