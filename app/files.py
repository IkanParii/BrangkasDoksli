import hashlib
import hmac
import os
import uuid
from datetime import datetime, timezone

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import text
from werkzeug.utils import secure_filename

from app import storage
from app.audit import log_audit
from app.db import get_db

files_bp = Blueprint("files", __name__)

ALLOWED_TYPES = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "txt": "text/plain",
}


def _max_upload_bytes() -> int:
    return int(os.getenv("MAX_UPLOAD_MB", "10")) * 1024 * 1024


def detect_mime_from_bytes(data: bytes) -> str | None:
    """Lightweight pure-Python magic-bytes signature check with optional python-magic fallback."""
    if not data:
        return None
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"

    # Plain text check: reject binary/null bytes and ensure valid UTF-8
    sample = data[:4096]
    if b"\x00" not in sample:
        try:
            sample.decode("utf-8")
            return "text/plain"
        except UnicodeDecodeError:
            pass

    try:
        import magic  # type: ignore

        detected = magic.from_buffer(sample, mime=True)
        if detected in ALLOWED_TYPES.values():
            return detected
    except Exception:
        pass

    return None


@files_bp.route("/files", methods=["GET"])
@login_required
def list_files():
    db = get_db()
    files = db.execute(
        text(
            "SELECT id, original_name, mime, size_bytes, sha256, created_at "
            "FROM files WHERE owner_id = :uid AND deleted_at IS NULL "
            "ORDER BY created_at DESC"
        ),
        {"uid": current_user.id},
    ).all()

    shares = db.execute(
        text(
            "SELECT s.id, s.file_id, s.expires_at, s.max_downloads, s.download_count, s.revoked, "
            "f.original_name "
            "FROM share_links s "
            "JOIN files f ON f.id = s.file_id "
            "WHERE s.created_by = :uid AND f.deleted_at IS NULL "
            "ORDER BY s.created_at DESC LIMIT 20"
        ),
        {"uid": current_user.id},
    ).all()

    max_share_minutes = int(os.getenv("SHARE_MAX_MINUTES", "60"))
    return render_template(
        "files.html",
        files=files,
        shares=shares,
        max_share_minutes=max_share_minutes,
        max_upload_mb=int(os.getenv("MAX_UPLOAD_MB", "10")),
    )


@files_bp.route("/upload", methods=["GET", "POST"])
@login_required
def upload():
    if request.method == "GET":
        return redirect(url_for("files.list_files"))

    uploaded = request.files.get("file")
    if uploaded is None or not uploaded.filename:
        flash("Pilih berkas untuk diunggah.", "danger")
        return redirect(url_for("files.list_files"))

    original_name = secure_filename(uploaded.filename)
    if not original_name or "." not in original_name:
        db = get_db()
        log_audit(db, "UPLOAD_REJECTED", user_id=current_user.id, detail="missing extension", level="WARNING")
        flash("Nama atau ekstensi berkas tidak valid.", "danger")
        return redirect(url_for("files.list_files")), 400

    ext = original_name.rsplit(".", 1)[1].lower()
    if ext not in ALLOWED_TYPES:
        db = get_db()
        log_audit(db, "UPLOAD_REJECTED", user_id=current_user.id, detail=f"ext={ext}", level="WARNING")
        flash("Tipe berkas tidak diizinkan (hanya PDF, PNG, JPG, TXT).", "danger")
        return redirect(url_for("files.list_files")), 400

    max_bytes = _max_upload_bytes()
    data = uploaded.read(max_bytes + 1)
    if len(data) == 0:
        flash("Berkas kosong tidak dapat diunggah.", "danger")
        return redirect(url_for("files.list_files")), 400
    if len(data) > max_bytes:
        abort(413)

    detected_mime = detect_mime_from_bytes(data)
    expected_mime = ALLOWED_TYPES[ext]
    if detected_mime != expected_mime:
        db = get_db()
        log_audit(
            db,
            "UPLOAD_REJECTED",
            user_id=current_user.id,
            detail=f"mime_mismatch ext={ext} detected={detected_mime}",
            level="WARNING",
        )
        flash("Isi berkas tidak sesuai dengan ekstensinya (magic bytes ditolak).", "danger")
        return redirect(url_for("files.list_files")), 400

    sha256_hex = hashlib.sha256(data).hexdigest()
    s3_key = f"users/{current_user.id}/{uuid.uuid4()}"

    storage.put_object(s3_key, data, expected_mime)

    db = get_db()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    result = db.execute(
        text(
            "INSERT INTO files (owner_id, original_name, s3_key, mime, size_bytes, sha256, created_at) "
            "VALUES (:uid, :name, :key, :mime, :size, :sha256, :now)"
        ),
        {
            "uid": current_user.id,
            "name": original_name[:255],
            "key": s3_key,
            "mime": expected_mime,
            "size": len(data),
            "sha256": sha256_hex,
            "now": now,
        },
    )
    db.commit()

    log_audit(
        db,
        "UPLOAD",
        user_id=current_user.id,
        file_id=result.lastrowid,
        detail=f"size={len(data)} mime={expected_mime}",
    )
    flash(f"Berkas '{original_name}' berhasil diunggah.", "success")
    return redirect(url_for("files.list_files"))


@files_bp.route("/files/<int:file_id>/delete", methods=["POST"])
@login_required
def delete_file(file_id: int):
    db = get_db()
    row = db.execute(
        text(
            "SELECT id, original_name, s3_key FROM files "
            "WHERE id = :fid AND owner_id = :uid AND deleted_at IS NULL"
        ),
        {"fid": file_id, "uid": current_user.id},
    ).first()

    if row is None:
        log_audit(
            db,
            "ACCESS_DENIED",
            user_id=current_user.id,
            file_id=file_id,
            detail="delete not owner or not found",
            level="WARNING",
        )
        abort(404)

    storage.delete_object(row.s3_key)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db.execute(
        text("UPDATE files SET deleted_at = :now WHERE id = :fid AND owner_id = :uid"),
        {"now": now, "fid": file_id, "uid": current_user.id},
    )
    db.commit()

    log_audit(db, "DELETE", user_id=current_user.id, file_id=file_id)
    flash(f"Berkas '{row.original_name}' telah dihapus.", "info")
    return redirect(url_for("files.list_files"))


@files_bp.route("/files/<int:file_id>/verify", methods=["POST"])
@login_required
def verify_file(file_id: int):
    db = get_db()
    row = db.execute(
        text(
            "SELECT id, original_name, s3_key, sha256 FROM files "
            "WHERE id = :fid AND owner_id = :uid AND deleted_at IS NULL"
        ),
        {"fid": file_id, "uid": current_user.id},
    ).first()

    if row is None:
        log_audit(
            db,
            "ACCESS_DENIED",
            user_id=current_user.id,
            file_id=file_id,
            detail="verify not owner or not found",
            level="WARNING",
        )
        abort(404)

    try:
        content = storage.get_object_bytes(row.s3_key)
    except Exception:
        log_audit(
            db,
            "VERIFY_FAIL",
            user_id=current_user.id,
            file_id=file_id,
            detail="object missing or unreadable",
            level="WARNING",
        )
        flash(f"Verifikasi gagal: objek '{row.original_name}' tidak ditemukan di penyimpanan.", "danger")
        return redirect(url_for("files.list_files"))

    actual_hash = hashlib.sha256(content).hexdigest()
    if hmac.compare_digest(actual_hash, row.sha256):
        log_audit(db, "VERIFY_OK", user_id=current_user.id, file_id=file_id)
        flash(f"Integritas '{row.original_name}' VALID (SHA-256 cocok).", "success")
    else:
        log_audit(
            db,
            "VERIFY_FAIL",
            user_id=current_user.id,
            file_id=file_id,
            detail="sha256 mismatch",
            level="WARNING",
        )
        flash(f"PERINGATAN: Integritas '{row.original_name}' TIDAK COCOK!", "danger")

    return redirect(url_for("files.list_files"))
