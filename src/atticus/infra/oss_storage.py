"""Aliyun OSS image storage for chat uploads."""

import logging
import uuid
from datetime import datetime, timezone
from io import BytesIO
from typing import Optional
from urllib.parse import urlparse, urlunparse

import oss2

from atticus.infra.config import dynamic_settings

logger = logging.getLogger(__name__)

_MIME_TO_EXT = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/webp": "webp",
}

_OSS_PATH_PREFIX = "atticus/chat-images"

_EXTERNAL_SKILL_PATH_PREFIX = "atticus/external-skills"

_PRESIGN_EXPIRE_SECONDS = 14 * 24 * 3600  # 14 days


def _get_oss_bucket() -> oss2.Bucket | None:
    ak = dynamic_settings["oss.aliyun.accessKeyId"]
    sk = dynamic_settings["oss.aliyun.accessKeySecret"]
    endpoint = dynamic_settings["oss.aliyun.endpoint"]
    bucket_name = dynamic_settings["oss.aliyun.bucket"]

    if not all([ak, sk, endpoint, bucket_name]):
        logger.warning("OSS not configured (missing accessKeyId/accessKeySecret/endpoint/bucket)")
        return None

    auth = oss2.Auth(ak, sk)
    return oss2.Bucket(auth, endpoint, bucket_name)


def _build_presigned_url(bucket: oss2.Bucket, object_key: str) -> str:
    """Generate a presigned GET URL for a private-bucket object."""
    domain = dynamic_settings["oss.aliyun.domain"]
    url = bucket.sign_url("GET", object_key, _PRESIGN_EXPIRE_SECONDS, slash_safe=True)
    parsed = urlparse(url)
    # Force HTTPS — oss2 defaults to http which triggers mixed-content blocking
    parsed = parsed._replace(scheme="https")
    if domain:
        domain_clean = domain.rstrip("/")
        if "://" in domain_clean:
            target = urlparse(domain_clean)
            parsed = parsed._replace(scheme=target.scheme, netloc=target.netloc)
        else:
            parsed = parsed._replace(netloc=domain_clean)
    return urlunparse(parsed)


def _extract_object_key(presigned_url: str) -> str | None:
    """Extract the OSS object key from a presigned URL.

    The URL path contains the object key (e.g. /atticus/chat-images/2026-03-25/abc.png).
    Returns None if it doesn't look like one of our chat image URLs.
    """
    parsed = urlparse(presigned_url)
    path = parsed.path.lstrip("/")
    if path.startswith(_OSS_PATH_PREFIX):
        return path
    return None


def refresh_presigned_urls(urls: list[str]) -> list[str]:
    """Re-sign a list of presigned OSS URLs, returning fresh URLs.

    URLs that cannot be refreshed (non-OSS or misconfigured) are returned as-is.
    """
    if not urls:
        return urls

    bucket = _get_oss_bucket()
    if bucket is None:
        return urls

    result: list[str] = []
    for url in urls:
        object_key = _extract_object_key(url)
        if object_key:
            try:
                result.append(_build_presigned_url(bucket, object_key))
                continue
            except Exception as e:
                logger.warning("Failed to refresh presigned URL for %s: %s", object_key, e)
        result.append(url)
    return result


def upload_image_to_oss(content: bytes, mime_type: str) -> str | None:
    """Upload image bytes to Aliyun OSS and return a presigned access URL.

    Args:
        content: Raw image bytes.
        mime_type: MIME type (e.g. "image/png").

    Returns:
        Presigned URL string, or None on failure.
    """
    bucket = _get_oss_bucket()
    if bucket is None:
        return None

    ext = _MIME_TO_EXT.get(mime_type, "bin")
    date_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    object_key = f"{_OSS_PATH_PREFIX}/{date_prefix}/{uuid.uuid4().hex}.{ext}"

    try:
        bucket.put_object(
            object_key,
            BytesIO(content),
            headers={"Content-Type": mime_type},
        )
    except Exception as e:
        logger.error("Failed to upload image to OSS: %s", e)
        return None

    url = _build_presigned_url(bucket, object_key)
    logger.info("Image uploaded to OSS: %s", object_key)
    return url


# ---------------------------------------------------------------------------
# External skill content storage
# ---------------------------------------------------------------------------
#
# 设计 §2.1 Layer 1 / §6.4：
# - 路径约定：atticus/external-skills/<item_id>/<commit_sha>.md
# - 唯一真源；运行期工具按 (item_id, sha) 拼路径直接读
# - sha 不变 → 内容不变；上游漂移防护 = 用户手动 refresh 才走新一轮


def build_external_skill_object_key(item_id: str, commit_sha: str) -> str:
    """构造外部 skill OSS 对象 key。

    设计 §6.4 命名：``atticus/external-skills/<item_id>/<commit_sha>.md``。
    """
    if not item_id or not commit_sha:
        raise ValueError("item_id and commit_sha are required")
    return f"{_EXTERNAL_SKILL_PATH_PREFIX}/{item_id}/{commit_sha}.md"


def build_external_skill_oss_uri(item_id: str, commit_sha: str) -> str:
    """构造外部 skill OSS URI（供 external_skill_versions.oss_uri 字段存储）。

    使用 ``oss://<bucket>/<object_key>`` 形式，运行期再解析。
    """
    bucket_name = dynamic_settings["oss.aliyun.bucket"] or "atticus"
    key = build_external_skill_object_key(item_id, commit_sha)
    return f"oss://{bucket_name}/{key}"


def write_external_skill(item_id: str, commit_sha: str, content: str) -> Optional[str]:
    """写入外部 skill 全文到 OSS；返回 OSS URI 或 None。

    Args:
        item_id: ai-hub plaza item id
        commit_sha: 锁定的 GitLab commit sha
        content: SKILL.md 原文（校验通过的全文）
    """
    bucket = _get_oss_bucket()
    if bucket is None:
        logger.warning(
            "OSS not configured, skipping external skill write: item=%s sha=%s",
            item_id, commit_sha,
        )
        return None

    object_key = build_external_skill_object_key(item_id, commit_sha)
    try:
        bucket.put_object(
            object_key,
            content.encode("utf-8"),
            headers={"Content-Type": "text/markdown; charset=utf-8"},
        )
    except Exception as e:
        logger.error(
            "Failed to write external skill to OSS (item=%s sha=%s): %s",
            item_id, commit_sha, e,
        )
        return None
    uri = build_external_skill_oss_uri(item_id, commit_sha)
    logger.info("External skill written to OSS: %s", object_key)
    return uri


def read_external_skill(item_id: str, commit_sha: str) -> Optional[str]:
    """从 OSS 读取外部 skill 全文；miss / 失败均返回 None。

    设计 §6.4：运行期只读 OSS，绝不回源 GitLab / ai-hub。miss → 触发报警逻辑由调用方负责。
    """
    bucket = _get_oss_bucket()
    if bucket is None:
        return None

    object_key = build_external_skill_object_key(item_id, commit_sha)
    try:
        result = bucket.get_object(object_key)
        raw = result.read()
        if isinstance(raw, bytes):
            return raw.decode("utf-8", errors="replace")
        return str(raw)
    except oss2.exceptions.NoSuchKey:
        logger.warning(
            "External skill not found in OSS: item=%s sha=%s key=%s",
            item_id, commit_sha, object_key,
        )
        return None
    except Exception as e:
        logger.error(
            "Failed to read external skill from OSS (item=%s sha=%s): %s",
            item_id, commit_sha, e,
        )
        return None


def delete_external_skill(item_id: str, commit_sha: str) -> bool:
    """删除外部 skill OSS 对象（用于 ref_count==0 触发的 GC）。

    NoSuchKey 视为成功（幂等）。
    """
    bucket = _get_oss_bucket()
    if bucket is None:
        return False

    object_key = build_external_skill_object_key(item_id, commit_sha)
    try:
        bucket.delete_object(object_key)
        logger.info("External skill deleted from OSS: %s", object_key)
        return True
    except oss2.exceptions.NoSuchKey:
        return True
    except Exception as e:
        logger.error(
            "Failed to delete external skill from OSS (item=%s sha=%s): %s",
            item_id, commit_sha, e,
        )
        return False
