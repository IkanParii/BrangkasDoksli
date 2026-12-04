import re
from datetime import datetime, timedelta, timezone

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import UserMixin, current_user, login_required, login_user, logout_user
from sqlalchemy import text
from werkzeug.security import check_password_hash, generate_password_hash

from app.audit import log_audit
from app.db import get_db, parse_dt

auth_bp = Blueprint("auth", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD_LEN = 10
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15


class User(UserMixin):
    def __init__(self, id: int, email: str, role: str):
        self.id = id
        self.email = email
        self.role = role


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("files.list_files"))

    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        confirm = request.form.get("confirm_password") or ""

        if not EMAIL_RE.match(email) or len(email) > 255:
            flash("Format email tidak valid.", "danger")
            return render_template("register.html"), 400

        if len(password) < MIN_PASSWORD_LEN:
            flash(f"Password minimal {MIN_PASSWORD_LEN} karakter.", "danger")
            return render_template("register.html"), 400

        if password != confirm:
            flash("Konfirmasi password tidak cocok.", "danger")
            return render_template("register.html"), 400

        db = get_db()
        existing = db.execute(
            text("SELECT id FROM users WHERE email = :email"),
            {"email": email},
        ).first()
        if existing is not None:
            flash("Email sudah terdaftar.", "danger")
            return render_template("register.html"), 400

        pw_hash = generate_password_hash(password, method="scrypt")
        result = db.execute(
            text(
                "INSERT INTO users (email, password_hash, role, created_at) "
                "VALUES (:email, :pw_hash, 'user', :now)"
            ),
            {"email": email, "pw_hash": pw_hash, "now": _utcnow()},
        )
        db.commit()

        user_id = result.lastrowid
        log_audit(db, "REGISTER", user_id=user_id, email=email)
        flash("Registrasi berhasil. Silakan login.", "success")
        return redirect(url_for("auth.login"))

    return render_template("register.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("files.list_files"))

    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        db = get_db()

        row = db.execute(
            text(
                "SELECT id, email, password_hash, role, failed_attempts, locked_until "
                "FROM users WHERE email = :email"
            ),
            {"email": email},
        ).first()

        now = _utcnow()
        if row is None:
            log_audit(db, "LOGIN_FAILED", email=email, detail="unknown account", level="WARNING")
            flash("Email atau password salah.", "danger")
            return render_template("login.html"), 401

        locked_until = parse_dt(row.locked_until)
        if locked_until is not None and locked_until > now:
            log_audit(
                db,
                "LOGIN_FAILED",
                user_id=row.id,
                email=email,
                detail="account locked",
                level="WARNING",
            )
            flash("Akun terkunci sementara karena terlalu banyak percobaan gagal.", "danger")
            return render_template("login.html"), 423

        if not check_password_hash(row.password_hash, password):
            attempts = (row.failed_attempts or 0) + 1
            new_locked_until = None
            if attempts >= MAX_FAILED_ATTEMPTS:
                new_locked_until = now + timedelta(minutes=LOCKOUT_MINUTES)

            db.execute(
                text(
                    "UPDATE users SET failed_attempts = :attempts, locked_until = :locked_until "
                    "WHERE id = :uid"
                ),
                {
                    "attempts": attempts,
                    "locked_until": new_locked_until,
                    "uid": row.id,
                },
            )
            db.commit()

            detail = "locked_15m" if new_locked_until else f"attempt={attempts}"
            log_audit(
                db,
                "LOGIN_FAILED",
                user_id=row.id,
                email=email,
                detail=detail,
                level="WARNING",
            )
            flash("Email atau password salah.", "danger")
            return render_template("login.html"), 401

        db.execute(
            text("UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE id = :uid"),
            {"uid": row.id},
        )
        db.commit()

        user = User(id=row.id, email=row.email, role=row.role)
        login_user(user)
        session.permanent = True
        log_audit(db, "LOGIN_OK", user_id=row.id, email=email)
        return redirect(url_for("files.list_files"))

    return render_template("login.html")


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    db = get_db()
    log_audit(db, "LOGOUT", user_id=current_user.id, email=current_user.email)
    logout_user()
    flash("Anda telah keluar.", "info")
    return redirect(url_for("auth.login"))
