"""External skills diff → ref_count 调整 + OSS GC（设计 §9.4）。

新增 incr / 删除 decr，归 0 时同步删 OSS + 版本表。原子 $inc 无锁，
允许"刚 GC 又被加回来"。
"""

from __future__ import annotations

import logging
from typing import Iterable

from atticus.infra.external_skill_store import get_external_skill_store
from atticus.infra.oss_storage import delete_external_skill

logger = logging.getLogger(__name__)


def _ref_set(items: Iterable[dict]) -> set[tuple[str, str]]:
    """external_skills → {(item_id, commit_sha)}；缺字段静默跳过。"""
    out: set[tuple[str, str]] = set()
    for x in items or []:
        if not isinstance(x, dict):
            continue
        item_id = x.get("item_id")
        sha = x.get("commit_sha")
        if not item_id or not sha:
            continue
        out.add((str(item_id), str(sha)))
    return out


async def sync_external_skills_diff(
    new_external_skills: list[dict],
    existing_external_skills: list[dict] | None = None,
) -> None:
    """diff new vs existing 调整 ref_count。永不抛异常（GC 失败只 log）。"""
    store = get_external_skill_store()
    new_set = _ref_set(new_external_skills)
    existing_set = _ref_set(existing_external_skills or [])

    to_add = new_set - existing_set
    to_remove = existing_set - new_set

    for item_id, sha in to_add:
        try:
            ok = await store.incr_ref_count(item_id, sha)
            if not ok:
                logger.warning(
                    "incr_ref_count miss: item=%s sha=%s (条目可能未先经过 /skill/add 流程)",
                    item_id, sha,
                )
        except Exception:
            logger.exception("incr_ref_count failed: item=%s sha=%s", item_id, sha)

    for item_id, sha in to_remove:
        try:
            new_count = await store.decr_ref_count(item_id, sha)
            if new_count == 0:
                # OSS 删除先行；失败则保留 Mongo 行，留待 draft-style 后台 GC 重试
                # （否则版本行先没了、其它 agent 仍持有同 sha 时元数据查不到）。
                deleted = delete_external_skill(item_id, sha)
                if not deleted:
                    logger.warning(
                        "OSS delete failed; keeping version row for retry: item=%s sha=%s",
                        item_id, sha,
                    )
                    continue
                await store.delete_version(item_id, sha)
                logger.info(
                    "GC'd external skill (ref_count==0): item=%s sha=%s",
                    item_id, sha,
                )
        except Exception:
            logger.exception("decr_ref_count failed: item=%s sha=%s", item_id, sha)


async def gc_orphan_drafts(*, older_than_hours: int = 24) -> int:
    """扫描 draft=true && ref_count==0 && 创建超过 N 小时的版本，删 OSS + 版本行。

    只回收 add 之后用户从未 save 的孤儿草稿（典型场景：用户打开 add 窗口选了 skill，
    后端写了 OSS + 版本表，但用户关页没保存）。OSS 删失败保留版本行，下次扫描再试。
    """
    store = get_external_skill_store()
    drafts = await store.list_draft_versions_for_gc(older_than_hours=older_than_hours)
    cleaned = 0
    for doc in drafts:
        item_id = str(doc.get("item_id") or "")
        sha = str(doc.get("commit_sha") or "")
        if not item_id or not sha:
            continue
        try:
            deleted = delete_external_skill(item_id, sha)
            if not deleted:
                logger.warning(
                    "gc_orphan_drafts: OSS delete failed, will retry next round (item=%s sha=%s)",
                    item_id, sha,
                )
                continue
            await store.delete_version(item_id, sha)
            cleaned += 1
        except Exception:
            logger.exception(
                "gc_orphan_drafts: unexpected error (item=%s sha=%s)", item_id, sha
            )
    if cleaned:
        logger.info("gc_orphan_drafts: cleaned %d orphan draft(s)", cleaned)
    return cleaned


__all__ = ["sync_external_skills_diff", "gc_orphan_drafts"]
