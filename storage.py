"""Object storage abstraction — local disk (dev) or S3-compatible (prod).

Uploaded documents are written through this interface instead of directly to
the filesystem, so a container redeploy (or horizontal scaling) doesn't lose
files. Switch backends with env:

    STORAGE_BACKEND=local                      (default)
    STORAGE_DIR=data/uploads                   (local root)

    STORAGE_BACKEND=s3
    S3_BUCKET=my-bucket
    S3_ENDPOINT_URL=https://...                (optional: R2/MinIO/Spaces)
    AWS_REGION / AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY

Keys are backend-agnostic paths like "<user_id>/<doc_id>.pdf".
"""
import os
import logging

logger = logging.getLogger("synapse.storage")

BACKEND = os.getenv("STORAGE_BACKEND", "local").lower()
LOCAL_DIR = os.getenv("STORAGE_DIR", os.path.join("data", "uploads"))
S3_BUCKET = os.getenv("S3_BUCKET", "")
S3_ENDPOINT = os.getenv("S3_ENDPOINT_URL") or None

_s3 = None


def _client():
    global _s3
    if _s3 is None:
        import boto3
        _s3 = boto3.client("s3", endpoint_url=S3_ENDPOINT, region_name=os.getenv("AWS_REGION"))
    return _s3


def save(key: str, data: bytes) -> None:
    """Persist bytes under `key`."""
    if BACKEND == "s3":
        _client().put_object(Bucket=S3_BUCKET, Key=key, Body=data)
        return
    path = os.path.join(LOCAL_DIR, key)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def load(key: str) -> bytes:
    """Read the bytes stored under `key`."""
    if BACKEND == "s3":
        return _client().get_object(Bucket=S3_BUCKET, Key=key)["Body"].read()
    with open(os.path.join(LOCAL_DIR, key), "rb") as f:
        return f.read()


def local_path(key: str):
    """Absolute local path for `key`, or None on remote backends.
    Lets the parser read big files by path instead of buffering in memory."""
    if BACKEND == "local":
        return os.path.join(LOCAL_DIR, key)
    return None


def delete(key: str) -> None:
    if BACKEND == "s3":
        try:
            _client().delete_object(Bucket=S3_BUCKET, Key=key)
        except Exception as e:
            logger.warning(f"S3 delete failed for {key}: {e}")
        return
    path = os.path.join(LOCAL_DIR, key)
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError as e:
        logger.warning(f"Local delete failed for {path}: {e}")
