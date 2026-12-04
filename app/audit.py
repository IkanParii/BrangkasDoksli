import hashlib
import logging
from datetime import datetime, timezone

from flask import request
from sqlalchemy import text

audit_logger = logging.getLogger("securevault.audit")


def hash_email(email: str | None) -> str:
    if not email:
        return "unknown"
    return hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()[:12]


def get_client_ip() -> str:
    if not request:
        return "0.0.0.0"
    return (request.remote_addr or "0.0.0.0")[:45]


def get_user_agent() -> str:
    if not request:
        return ""
    return (request.headers.get("User-Agent") or "")[:255]


def log_audit(
    db,
    action: str,
    user_id: int | None = None,
    file_id: int | None = None,
    detail: str | None = None,
    email: str | None = None,
    level: str = "INFO",
) -> None:
    ip = get_client_ip()
    ua = get_user_agent()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    safe_detail = (detail or "")[:255] or None

    db.execute(
        text(
            "INSERT INTO audit_log (user_id, action, file_id, ip, user_agent, detail, created_at) "
            "VALUES (:uid, :action, :fid, :ip, :ua, :detail, :created_at)"
        ),
        {
            "uid": user_id,
            "action": action[:40],
            "fid": file_id,
            "ip": ip,
            "ua": ua,
            "detail": safe_detail,
            "created_at": now,
        },
    )
    db.commit()

    log_parts = [action]
    if email:
        log_parts.append(f"email={hash_email(email)}")
    if user_id is not None:
        log_parts.append(f"user_id={user_id}")
    if file_id is not None:
        log_parts.append(f"file_id={file_id}")
    log_parts.append(f"ip={ip}")
    if safe_detail:
        log_parts.append(f"detail={safe_detail}")

    msg = " ".join(log_parts)
    log_fn = getattr(audit_logger, level.lower(), audit_logger.info)
    log_fn(msg)
