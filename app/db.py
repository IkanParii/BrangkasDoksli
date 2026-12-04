import os
from datetime import datetime
from urllib.parse import quote_plus

from sqlalchemy import create_engine, text
from sqlalchemy.orm import scoped_session, sessionmaker

_engine = None
SessionLocal = None


def parse_dt(value):
    """Normalize a datetime value from MySQL (datetime) or SQLite (str) to naive UTC datetime."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    return value


def _build_database_url():
    db_host = os.getenv("DB_HOST", "").strip()
    if not db_host:
        sqlite_path = os.getenv("LOCAL_DB_PATH", "securevault_local.db")
        return f"sqlite:///{sqlite_path}", {"check_same_thread": False}

    db_port = os.getenv("DB_PORT", "3306").strip() or "3306"
    db_name = os.getenv("DB_NAME", "securevault").strip() or "securevault"
    db_user = quote_plus(os.getenv("DB_USER", "sv_app").strip())
    db_pass = quote_plus(os.getenv("DB_PASSWORD", ""))

    connect_args = {}
    ssl_ca = os.getenv("DB_SSL_CA", "").strip()
    if ssl_ca:
        connect_args["ssl"] = {"ca": ssl_ca}
    elif os.getenv("DB_SSL_REQUIRED", "1").strip().lower() in ("1", "true", "yes"):
        connect_args["ssl"] = {"ssl_mode": "REQUIRED"}

    url = f"mysql+pymysql://{db_user}:{db_pass}@{db_host}:{db_port}/{db_name}?charset=utf8mb4"
    return url, connect_args


def _init_sqlite_schema(engine):
    statements = [
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email VARCHAR(255) NOT NULL UNIQUE,
            password_hash VARCHAR(255) NOT NULL,
            role VARCHAR(10) NOT NULL DEFAULT 'user',
            failed_attempts INTEGER NOT NULL DEFAULT 0,
            locked_until DATETIME NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER NOT NULL,
            original_name VARCHAR(255) NOT NULL,
            s3_key VARCHAR(255) NOT NULL UNIQUE,
            mime VARCHAR(100) NOT NULL,
            size_bytes INTEGER NOT NULL,
            sha256 CHAR(64) NOT NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            deleted_at DATETIME NULL,
            FOREIGN KEY (owner_id) REFERENCES users(id)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_files_owner ON files(owner_id, deleted_at)",
        """
        CREATE TABLE IF NOT EXISTS share_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_id INTEGER NOT NULL,
            token_hash CHAR(64) NOT NULL UNIQUE,
            expires_at DATETIME NOT NULL,
            max_downloads INTEGER NOT NULL DEFAULT 1,
            download_count INTEGER NOT NULL DEFAULT 0,
            revoked INTEGER NOT NULL DEFAULT 0,
            created_by INTEGER NOT NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (file_id) REFERENCES files(id),
            FOREIGN KEY (created_by) REFERENCES users(id)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_shares_file ON share_links(file_id)",
        """
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NULL,
            action VARCHAR(40) NOT NULL,
            file_id INTEGER NULL,
            ip VARCHAR(45) NOT NULL,
            user_agent VARCHAR(255) NULL,
            detail VARCHAR(255) NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_log(created_at)",
        "CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_log(user_id)",
    ]
    with engine.begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))


def init_db(app):
    global _engine, SessionLocal

    url, connect_args = _build_database_url()
    engine_kwargs = {"pool_pre_ping": True}
    if connect_args:
        engine_kwargs["connect_args"] = connect_args

    _engine = create_engine(url, **engine_kwargs)
    if _engine.dialect.name == "sqlite":
        _init_sqlite_schema(_engine)

    SessionLocal = scoped_session(
        sessionmaker(bind=_engine, autocommit=False, autoflush=False)
    )

    @app.teardown_appcontext
    def remove_session(_exception=None):
        if SessionLocal is not None:
            SessionLocal.remove()

    return SessionLocal


def get_db():
    if SessionLocal is None:
        raise RuntimeError("Database is not initialized. Call init_db(app) first.")
    return SessionLocal()
