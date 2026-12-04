import logging
import os
import sys
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, render_template, url_for
from flask_login import LoginManager, current_user
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import text
from werkzeug.middleware.proxy_fix import ProxyFix

from app.db import get_db, init_db

csrf = CSRFProtect()
login_manager = LoginManager()


def _configure_logging():
    root_logger = logging.getLogger()
    if root_logger.handlers:
        return

    root_logger.setLevel(logging.INFO)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s [%(name)s] %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%SZ",
    )

    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setFormatter(formatter)
    root_logger.addHandler(stdout_handler)

    log_file = os.getenv("LOG_FILE", "/var/log/securevault/app.log").strip()
    if log_file:
        try:
            log_path = Path(log_file)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            file_handler = logging.FileHandler(log_path, encoding="utf-8")
            file_handler.setFormatter(formatter)
            root_logger.addHandler(file_handler)
        except OSError:
            fallback_path = Path("app.log")
            try:
                file_handler = logging.FileHandler(fallback_path, encoding="utf-8")
                file_handler.setFormatter(formatter)
                root_logger.addHandler(file_handler)
            except OSError:
                pass


def create_app():
    load_dotenv()
    _configure_logging()

    app = Flask(__name__)
    app.secret_key = os.getenv("FLASK_SECRET_KEY", "dev-insecure-change-me")

    max_mb = int(os.getenv("MAX_UPLOAD_MB", "10"))
    app.config["MAX_CONTENT_LENGTH"] = max_mb * 1024 * 1024
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_SECURE"] = (
        os.getenv("SESSION_COOKIE_SECURE", "1").strip().lower() in ("1", "true", "yes")
    )
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(minutes=30)
    app.config["SESSION_REFRESH_EACH_REQUEST"] = True

    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)

    init_db(app)
    csrf.init_app(app)

    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Silakan login terlebih dahulu."
    login_manager.login_message_category = "warning"

    from app.auth import User, auth_bp
    from app.files import files_bp
    from app.share import share_bp
    from app.admin import admin_bp

    @login_manager.user_loader
    def load_user(user_id):
        db = get_db()
        row = db.execute(
            text("SELECT id, email, role FROM users WHERE id = :uid"),
            {"uid": int(user_id)},
        ).first()
        if row is None:
            return None
        return User(id=row.id, email=row.email, role=row.role)

    app.register_blueprint(auth_bp)
    app.register_blueprint(files_bp)
    app.register_blueprint(share_bp)
    app.register_blueprint(admin_bp)

    @app.route("/health", methods=["GET"])
    def health():
        return jsonify({"status": "ok"}), 200

    @app.route("/", methods=["GET"])
    def index():
        return render_template("home.html")

    @app.errorhandler(400)
    def err_400(_e):
        return render_template("error.html", code=400, message="Permintaan tidak valid."), 400

    @app.errorhandler(403)
    def err_403(_e):
        return render_template("error.html", code=403, message="Akses ditolak."), 403

    @app.errorhandler(404)
    def err_404(_e):
        return render_template("error.html", code=404, message="Sumber daya tidak ditemukan."), 404

    @app.errorhandler(413)
    def err_413(_e):
        return (
            render_template(
                "error.html",
                code=413,
                message=f"Ukuran berkas melebihi batas maksimal ({max_mb} MB).",
            ),
            413,
        )

    @app.errorhandler(500)
    def err_500(_e):
        return render_template("error.html", code=500, message="Terjadi kesalahan pada server."), 500

    return app
