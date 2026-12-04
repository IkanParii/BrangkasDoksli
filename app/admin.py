from functools import wraps

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import text

from app.audit import log_audit
from app.db import get_db

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != "admin":
            db = get_db()
            log_audit(
                db,
                "ACCESS_DENIED",
                user_id=current_user.id if current_user.is_authenticated else None,
                detail="admin route access denied",
                level="WARNING",
            )
            abort(403)
        return fn(*args, **kwargs)

    return wrapper


@admin_bp.route("/audit", methods=["GET"])
@login_required
@admin_required
def audit_logs():
    db = get_db()
    action_filter = (request.args.get("action") or "").strip().upper()

    if action_filter:
        logs = db.execute(
            text(
                "SELECT a.id, a.user_id, u.email, a.action, a.file_id, a.ip, a.detail, a.created_at "
                "FROM audit_log a LEFT JOIN users u ON u.id = a.user_id "
                "WHERE a.action = :action "
                "ORDER BY a.created_at DESC LIMIT 200"
            ),
            {"action": action_filter},
        ).all()
    else:
        logs = db.execute(
            text(
                "SELECT a.id, a.user_id, u.email, a.action, a.file_id, a.ip, a.detail, a.created_at "
                "FROM audit_log a LEFT JOIN users u ON u.id = a.user_id "
                "ORDER BY a.created_at DESC LIMIT 200"
            )
        ).all()

    locked_users = db.execute(
        text(
            "SELECT id, email, role, failed_attempts, locked_until "
            "FROM users WHERE failed_attempts > 0 OR locked_until IS NOT NULL "
            "ORDER BY id ASC"
        )
    ).all()

    return render_template(
        "admin_audit.html",
        logs=logs,
        locked_users=locked_users,
        action_filter=action_filter,
    )


@admin_bp.route("/users/<int:user_id>/unlock", methods=["POST"])
@login_required
@admin_required
def unlock_user(user_id: int):
    db = get_db()
    result = db.execute(
        text("UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE id = :uid"),
        {"uid": user_id},
    )
    db.commit()

    if result.rowcount == 0:
        abort(404)

    log_audit(
        db,
        "ADMIN_UNLOCK",
        user_id=current_user.id,
        detail=f"unlocked user_id={user_id}",
    )
    flash(f"Akun pengguna #{user_id} berhasil dibuka kuncinya.", "success")
    return redirect(url_for("admin.audit_logs"))
