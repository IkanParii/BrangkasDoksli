import hashlib
import io
import os
import secrets
from datetime import datetime, timedelta, timezone

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import text

from app import storage
from app.audit import log_audit
from app.db import get_db, parse_dt

share_bp = Blueprint("share", __name__)


@share_bp.route("/files/<int:file_id>/share", methods=["POST"])
@login_required
def create_share(file_id: int):
    db = get_db()
    file_row = db.execute(
        text(
            "SELECT id, original_name FROM files "
            "WHERE id = :fid AND owner_id = :uid AND deleted_at IS NULL"
        ),
        {"fid": file_id, "uid": current_user.id},
    ).first()

    if file_row is None:
        log_audit(
            db,
            "ACCESS_DENIED",
            user_id=current_user.id,
            file_id=file_id,
            detail="share not owner or not found",
            level="WARNING",
        )
        abort(404)

    max_allowed_minutes = int(os.getenv("SHARE_MAX_MINUTES", "60"))
    try:
        expires_minutes = int(request.form.get("expires_minutes", "15"))
    except ValueError:
        expires_minutes = 15
    expires_minutes = max(1, min(expires_minutes, max_allowed_minutes))

    try:
        max_downloads = int(request.form.get("max_downloads", "1"))
    except ValueError:
        max_downloads = 1
    max_downloads = max(1, min(max_downloads, 100))

    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    expires_at = now + timedelta(minutes=expires_minutes)

    db.execute(
        text(
            "INSERT INTO share_links "
            "(file_id, token_hash, expires_at, max_downloads, download_count, revoked, created_by, created_at) "
            "VALUES (:fid, :thash, :exp, :max_dl, 0, 0, :uid, :now)"
        ),
        {
            "fid": file_id,
            "thash": token_hash,
            "exp": expires_at,
            "max_dl": max_downloads,
            "uid": current_user.id,
            "now": now,
        },
    )
    db.commit()

    log_audit(
        db,
        "SHARE_CREATE",
        user_id=current_user.id,
        file_id=file_id,
        detail=f"expires_m={expires_minutes} max_dl={max_downloads}",
    )

    share_url = url_for("share.download_shared", token=token, _external=True)
    return render_template(
        "share_created.html",
        file_name=file_row.original_name,
        share_url=share_url,
        expires_minutes=expires_minutes,
        max_downloads=max_downloads,
    )


@share_bp.route("/shares/<int:share_id>/revoke", methods=["POST"])
@login_required
def revoke_share(share_id: int):
    db = get_db()
    row = db.execute(
        text("SELECT id, file_id FROM share_links WHERE id = :sid AND created_by = :uid"),
        {"sid": share_id, "uid": current_user.id},
    ).first()

    if row is None:
        log_audit(
            db,
            "ACCESS_DENIED",
            user_id=current_user.id,
            detail=f"revoke share_id={share_id} denied",
            level="WARNING",
        )
        abort(404)

    db.execute(
        text("UPDATE share_links SET revoked = 1 WHERE id = :sid AND created_by = :uid"),
        {"sid": share_id, "uid": current_user.id},
    )
    db.commit()

    log_audit(
        db,
        "SHARE_REVOKE",
        user_id=current_user.id,
        file_id=row.file_id,
        detail=f"share_id={share_id}",
    )
    flash("Tautan berbagi telah dicabut.", "info")
    return redirect(url_for("files.list_files"))


@share_bp.route("/s/<token>", methods=["GET"])
def download_shared(token: str):
    db = get_db()
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

    row = db.execute(
        text(
            "SELECT s.id, s.file_id, s.expires_at, s.max_downloads, s.download_count, s.revoked, "
            "f.s3_key, f.original_name, f.mime, f.deleted_at "
            "FROM share_links s "
            "JOIN files f ON f.id = s.file_id "
            "WHERE s.token_hash = :thash"
        ),
        {"thash": token_hash},
    ).first()

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if row is None or row.deleted_at is not None:
        log_audit(db, "SHARE_DENIED", detail="invalid or deleted", level="WARNING")
        abort(404)

    expires_at = parse_dt(row.expires_at)
    if row.revoked or (expires_at is not None and expires_at <= now) or row.download_count >= row.max_downloads:
        log_audit(
            db,
            "SHARE_DENIED",
            file_id=row.file_id,
            detail="expired, revoked, or quota exceeded",
            level="WARNING",
        )
        abort(404)

    # Atomic increment to prevent concurrent race over max_downloads
    upd = db.execute(
        text(
            "UPDATE share_links SET download_count = download_count + 1 "
            "WHERE id = :sid AND revoked = 0 AND download_count < max_downloads"
        ),
        {"sid": row.id},
    )
    db.commit()

    if upd.rowcount != 1:
        log_audit(db, "SHARE_DENIED", file_id=row.file_id, detail="quota race", level="WARNING")
        abort(404)

    log_audit(
        db,
        "SHARE_DOWNLOAD",
        file_id=row.file_id,
        detail=f"share_id={row.id}",
    )

    presigned_url = storage.generate_presigned_url(
        row.s3_key,
        filename=row.original_name,
        expires_in=60,
    )
    if presigned_url:
        return redirect(presigned_url, code=302)

    data = storage.get_object_bytes(row.s3_key)
    return send_file(
        io.BytesIO(data),
        mimetype=row.mime,
        as_attachment=True,
        download_name=row.original_name,
    )
