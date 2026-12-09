"""Per-agent external skill loader（设计 §6.1 / §6.3）。

入口：
- :func:`get_external_skill_specs_for_agent` ─ 按 ``agent_config.external_skills``
  反查版本表，得到运行期 :class:`ExternalSkillSpec` 列表
- :func:`build_external_skills_registry` ─ 把 spec 列表转成 ``name -> (item_id, sha)``
  字典，供 :func:`make_get_external_skill_procedure_tool` 使用

设计要点：
- registry 是 **agent 级**，endpoint 装配时实时构建
- name 由 frontmatter 决定（写入版本表 ``name`` 字段时已冷冻），LLM 视角对齐
- 找不到 OSS 对象时不在 loader 层兜底，由 tool 层返回明确错误并触发报警
"""

from __future__ import annotations

import logging
from typing import Iterable, Optional

from atticus.agents.prompt_template.config import ExternalSkillSpec
from atticus.business.config import BusinessConfig

logger = logging.getLogger(__name__)


async def get_external_skill_specs_for_agent(
    agent_config: Optional[BusinessConfig],
) -> list[ExternalSkillSpec]:
    """按当前 agent 配置返回外部 skill 列表。

    Args:
        agent_config: 当前 endpoint 装配上下文中的 :class:`BusinessConfig`

    Returns:
        ``list[ExternalSkillSpec]`` ─ 已剔除版本表里不存在的脏 ref；空列表表示无可用项

    设计 §6.3：name / description 取自版本表的冷冻值；item_id + sha 供 tool 层拼 OSS key。
    """
    if not agent_config or not agent_config.external_skills:
        return []

    # 过滤掉异步 LLM 校验未通过的条目（verifying / rejected）。
    # 缺省视为 verified ─ 兼容 LLM 校验功能上线前的历史数据。
    active_refs: list[dict] = []
    for x in agent_config.external_skills:
        if not isinstance(x, dict):
            continue
        if not x.get("item_id") or not x.get("commit_sha"):
            continue
        status = x.get("verification_status") or "verified"
        if status != "verified":
            logger.info(
                "skipping un-verified external skill: agent=%s item=%s sha=%s status=%s",
                agent_config.agent_name,
                x.get("item_id"),
                str(x.get("commit_sha"))[:7],
                status,
            )
            continue
        active_refs.append(x)

    if not active_refs:
        return []

    refs = [
        (str(x.get("item_id") or ""), str(x.get("commit_sha") or ""))
        for x in active_refs
    ]

    # 优先用 agent_config 自带的 name / description（冷冻快照）
    # 缺失时回查版本表补全
    fallback_meta: dict[tuple[str, str], dict[str, str]] = {}
    for x in active_refs:
        iid = str(x.get("item_id") or "")
        sha = str(x.get("commit_sha") or "")
        if not iid or not sha:
            continue
        fallback_meta[(iid, sha)] = {
            "name": str(x.get("name") or ""),
            "description": str(x.get("description") or ""),
        }

    try:
        from atticus.infra.external_skill_store import get_external_skill_store
    except Exception:  # pragma: no cover - defensive
        logger.warning("external_skill_store unavailable; returning empty spec list")
        return []
    store = get_external_skill_store()
    docs = await store.get_versions_by_refs(
        [{"item_id": iid, "commit_sha": sha} for iid, sha in refs]
    )
    by_key: dict[tuple[str, str], dict] = {
        (str(d.get("item_id")), str(d.get("commit_sha"))): d for d in docs
    }

    out: list[ExternalSkillSpec] = []
    for iid, sha in refs:
        doc = by_key.get((iid, sha))
        snap = fallback_meta.get((iid, sha), {})
        name = (doc or {}).get("name") or snap.get("name") or ""
        description = (doc or {}).get("description") or snap.get("description") or ""
        if not name:
            # 没有 name 的脏 ref 直接跳过 ─ LLM 没法寻址
            logger.warning(
                "external skill ref has no resolvable name; skipped: item=%s sha=%s",
                iid, sha,
            )
            continue
        out.append(
            ExternalSkillSpec(
                name=name,
                description=description,
                item_id=iid,
                commit_sha=sha,
            )
        )
    return out


def build_external_skills_registry(
    specs: Iterable[ExternalSkillSpec],
) -> dict[str, tuple[str, str]]:
    """从 :class:`ExternalSkillSpec` 列表构建 ``name -> (item_id, sha)`` registry。

    若同 name 出现多个，后者覆盖前者（极少见 ─ 已被 ``_check_external_skills`` 在保存前硬阻断）。
    """
    out: dict[str, tuple[str, str]] = {}
    for s in specs:
        if not s.name:
            continue
        out[s.name] = (s.item_id, s.commit_sha)
    return out


__all__ = [
    "get_external_skill_specs_for_agent",
    "build_external_skills_registry",
]
