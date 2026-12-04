import os
from pathlib import Path

import boto3
from botocore.config import Config


def _s3_bucket() -> str:
    return os.getenv("S3_BUCKET", "").strip()


def _local_dir() -> Path:
    base = Path(os.getenv("LOCAL_STORAGE_DIR", "local_uploads").strip() or "local_uploads")
    base.mkdir(parents=True, exist_ok=True)
    return base


def _local_path(key: str) -> Path:
    base = _local_dir().resolve()
    target = (base / key).resolve()
    if base not in target.parents and target != base:
        raise ValueError("Invalid storage key path")
    return target


def _s3_client():
    region = os.getenv("AWS_REGION", "us-east-1").strip() or "us-east-1"
    return boto3.client(
        "s3",
        region_name=region,
        config=Config(signature_version="s3v4"),
    )


def is_s3_enabled() -> bool:
    return bool(_s3_bucket())


def put_object(key: str, data: bytes, content_type: str) -> None:
    bucket = _s3_bucket()
    if bucket:
        _s3_client().put_object(
            Bucket=bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            ServerSideEncryption="AES256",
        )
        return

    path = _local_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def delete_object(key: str) -> None:
    bucket = _s3_bucket()
    if bucket:
        _s3_client().delete_object(Bucket=bucket, Key=key)
        return

    path = _local_path(key)
    if path.exists():
        path.unlink()


def get_object_bytes(key: str) -> bytes:
    bucket = _s3_bucket()
    if bucket:
        resp = _s3_client().get_object(Bucket=bucket, Key=key)
        return resp["Body"].read()

    path = _local_path(key)
    return path.read_bytes()


def generate_presigned_url(key: str, filename: str = "download", expires_in: int = 60) -> str | None:
    bucket = _s3_bucket()
    if not bucket:
        return None

    safe_name = os.path.basename(filename).replace('"', "") or "download"
    return _s3_client().generate_presigned_url(
        "get_object",
        Params={
            "Bucket": bucket,
            "Key": key,
            "ResponseContentDisposition": f'attachment; filename="{safe_name}"',
        },
        ExpiresIn=expires_in,
    )
