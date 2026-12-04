import json
import logging
import os
from urllib.parse import unquote_plus

import boto3

logger = logging.getLogger("sv-upload-validator")
logger.setLevel(logging.INFO)

MAX_BYTES = int(os.getenv("MAX_UPLOAD_MB", "10")) * 1024 * 1024
REQUIRED_PREFIX = "users/"

s3_client = boto3.client("s3")


def lambda_handler(event, context):
    results = []
    for record in event.get("Records", []):
        bucket = record.get("s3", {}).get("bucket", {}).get("name", "")
        raw_key = record.get("s3", {}).get("object", {}).get("key", "")
        key = unquote_plus(raw_key)
        size = record.get("s3", {}).get("object", {}).get("size")

        if size is None and bucket and key:
            head = s3_client.head_object(Bucket=bucket, Key=key)
            size = head.get("ContentLength", 0)

        reasons = []
        if not key.startswith(REQUIRED_PREFIX):
            reasons.append(f"invalid_prefix:{key}")
        if size is None or size <= 0 or size > MAX_BYTES:
            reasons.append(f"invalid_size:{size}")

        status = "VALID" if not reasons else "INVALID"
        entry = {
            "bucket": bucket,
            "key": key,
            "size_bytes": size,
            "status": status,
            "reasons": reasons,
        }
        results.append(entry)

        if status == "VALID":
            logger.info("UPLOAD_VALIDATED %s", json.dumps(entry))
        else:
            logger.warning("UPLOAD_VALIDATION_FAILED %s", json.dumps(entry))

    return {"statusCode": 200, "results": results}
