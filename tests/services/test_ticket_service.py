"""工单纯逻辑单测：配置合并、幂等键、状态机、verify_state 初始化与判定分支。

仅覆盖与 IO 解耦的纯函数（对齐 sketch「验证方式」的 UT 部分），不触达 Mongo。
按 CLAUDE.md 约定，多状态/多输入用 @pytest.mark.parametrize。
"""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from atticus.models.ticket_models import TicketEventKind, TicketStatus, is_valid_transition
from atticus.services.ticket_service import (
    VERIFY_DECISION_BACK_TO_CONFIRM,
    VERIFY_DECISION_CLOSE,
    VERIFY_DECISION_CONTINUE,
    compute_idempotency_key,
    confirm,
    decide_verify,
    delete_ticket,
    init_verify_state,
    merge_config,
    process_verify_result,
    reanalyze,
    resolve_priority,
    set_effective_analysis,
    source_label,
)

NOW = datetime(2026, 6, 4, 10, 0, 0)


# ======================= 配置合并 =======================


def test_merge_config_event_overrides_default():
    cfg = merge_config(
        "evt-sop",
        {"consecutive": 5},
        default_sop="def-sop",
        default_verify_plan={
            "initial_delay_min": 1,
            "interval_min": 1,
            "consecutive": 3,
            "max_runs": 12,
        },
        agent_name="coordinator",
    )
    # 事件优先：sop 用事件值
    assert cfg["sop"] == "evt-sop"
    # verify_plan 逐字段合并
    assert cfg["verify_plan"]["consecutive"] == 5
    assert cfg["verify_plan"]["max_runs"] == 12
    assert cfg["agent_name"] == "coordinator"


def test_merge_config_all_default_when_no_event():
    cfg = merge_config(
        None,
        None,
        default_sop="a",
        default_verify_plan={
            "initial_delay_min": 2,
            "interval_min": 3,
            "consecutive": 4,
            "max_runs": 8,
        },
        agent_name=None,
    )
    assert cfg["sop"] == "a"
    assert cfg["verify_plan"] == {
        "initial_delay_min": 2,
        "interval_min": 3,
        "consecutive": 4,
        "max_runs": 8,
        "checks": [],
    }


# ======================= 优先级兜底 =======================


@pytest.mark.parametrize(
    "event_priority,default,expected",
    [
        ("P0", "P3", "P0"),
        ("p1", "P3", "P1"),
        (None, "P2", "P2"),
        ("", "P2", "P2"),
        ("garbage", "P3", "P3"),
        (None, "garbage", "P3"),
    ],
)
def test_resolve_priority(event_priority, default, expected):
    assert resolve_priority(event_priority, default=default) == expected


# ======================= 幂等键 =======================


def test_idempotency_key_with_external_id():
    assert compute_idempotency_key("pay", external_id="evt-123") == "pay:evt-123"
    # external_id 优先于内容哈希
    k1 = compute_idempotency_key("pay", external_id="evt-123", title="x")
    k2 = compute_idempotency_key("pay", external_id="evt-123", title="y")
    assert k1 == k2


def test_idempotency_key_content_hash_stable_and_distinct():
    k1 = compute_idempotency_key("pay", title="DB 超时", occurred_at=NOW, content="详情A")
    k2 = compute_idempotency_key("pay", title="DB 超时", occurred_at=NOW, content="详情A")
    k3 = compute_idempotency_key("pay", title="DB 超时", occurred_at=NOW, content="详情B")
    assert k1 == k2  # 同输入稳定
    assert k1 != k3  # 内容不同 → 键不同
    assert k1.startswith("pay:")


# ======================= 状态机合法/非法流转 =======================


@pytest.mark.parametrize(
    "src,dst,ok",
    [
        (TicketStatus.PENDING_ANALYSIS, TicketStatus.PENDING_CONFIRM, True),
        (TicketStatus.PENDING_ANALYSIS, TicketStatus.CLOSED, True),
        (TicketStatus.PENDING_CONFIRM, TicketStatus.PENDING_VERIFY, True),
        (TicketStatus.PENDING_CONFIRM, TicketStatus.PENDING_ANALYSIS, True),
        (TicketStatus.PENDING_CONFIRM, TicketStatus.CLOSED, True),
        (TicketStatus.PENDING_VERIFY, TicketStatus.CLOSED, True),
        (TicketStatus.PENDING_VERIFY, TicketStatus.PENDING_CONFIRM, True),
        # 非法
        (TicketStatus.PENDING_ANALYSIS, TicketStatus.PENDING_VERIFY, False),
        (TicketStatus.PENDING_VERIFY, TicketStatus.PENDING_ANALYSIS, False),
        (TicketStatus.CLOSED, TicketStatus.PENDING_ANALYSIS, False),
        (TicketStatus.CLOSED, TicketStatus.PENDING_VERIFY, False),
    ],
)
def test_state_machine_transitions(src, dst, ok):
    assert is_valid_transition(src, dst) is ok


# ======================= verify_state 初始化 =======================


def test_init_verify_state():
    cfg = {
        "verify_plan": {"initial_delay_min": 5, "interval_min": 2, "consecutive": 3, "max_runs": 10}
    }
    vs = init_verify_state(cfg, analysis_event_id="evt-x", now=NOW)
    assert vs["next_run_at"] == NOW + timedelta(minutes=5)
    assert vs["runs_executed"] == 0
    assert vs["consecutive_pass"] == 0
    assert vs["consecutive_required"] == 3
    assert vs["max_runs"] == 10
    assert vs["interval_min"] == 2
    assert vs["analysis_event_id"] == "evt-x"


# ======================= POST CHECK 三种判定分支 =======================


def _vs(**kw):
    base = {
        "consecutive_pass": 0,
        "runs_executed": 0,
        "consecutive_required": 3,
        "max_runs": 12,
        "interval_min": 1,
    }
    base.update(kw)
    return base


def test_decide_verify_pass_accumulates_then_closes():
    vs, decision = decide_verify(_vs(consecutive_pass=2), "pass", now=NOW)
    assert vs["consecutive_pass"] == 3
    assert vs["runs_executed"] == 1
    assert decision == VERIFY_DECISION_CLOSE


def test_decide_verify_pass_not_yet_enough_continues():
    vs, decision = decide_verify(_vs(consecutive_pass=0), "pass", now=NOW)
    assert vs["consecutive_pass"] == 1
    assert decision == VERIFY_DECISION_CONTINUE


def test_decide_verify_fail_resets_consecutive():
    vs, decision = decide_verify(_vs(consecutive_pass=2, runs_executed=4), "fail", now=NOW)
    assert vs["consecutive_pass"] == 0
    assert vs["runs_executed"] == 5
    assert decision == VERIFY_DECISION_CONTINUE


def test_decide_verify_fail_at_max_runs_back_to_confirm():
    vs, decision = decide_verify(
        _vs(consecutive_pass=1, runs_executed=11, max_runs=12), "fail", now=NOW
    )
    assert vs["runs_executed"] == 12
    assert vs["consecutive_pass"] == 0
    assert decision == VERIFY_DECISION_BACK_TO_CONFIRM


def test_decide_verify_undecidable_counts_and_resets():
    vs, decision = decide_verify(_vs(consecutive_pass=2, runs_executed=3), "undecidable", now=NOW)
    # undecidable 计入 runs_executed、连续通过清零；未达上限则继续并推后 next_run_at
    assert vs["consecutive_pass"] == 0
    assert vs["runs_executed"] == 4
    assert vs["last_result"] == "undecidable"
    assert vs["next_run_at"] == NOW + timedelta(minutes=1)
    assert decision == VERIFY_DECISION_CONTINUE


def test_decide_verify_undecidable_reaches_max_runs_back_to_confirm():
    # 一直 undecidable 也会因累计达 max_runs 退回待确认，避免无限重试
    vs, decision = decide_verify(
        _vs(consecutive_pass=0, runs_executed=11, max_runs=12), "undecidable", now=NOW
    )
    assert vs["runs_executed"] == 12
    assert decision == VERIFY_DECISION_BACK_TO_CONFIRM


@pytest.mark.parametrize("result", ["unknown", "", None])
def test_decide_verify_non_pass_fail_treated_as_undecidable(result):
    vs, decision = decide_verify(_vs(consecutive_pass=1, runs_executed=2), result, now=NOW)
    assert vs["consecutive_pass"] == 0
    assert vs["runs_executed"] == 3
    assert vs["last_result"] == "undecidable"
    assert decision == VERIFY_DECISION_CONTINUE


# ======================= 分析版本锁定相关（集成式，mock 出 store） =======================


def _make_stores(ticket: dict, events: list[dict] | None = None):
    """构造 store / event_store 的 AsyncMock，行为对齐 ticket_store.py。"""
    store = MagicMock()
    store.get_by_ticket_id = AsyncMock(return_value=ticket)
    store.update = AsyncMock(return_value=True)
    store.update_verify_state = AsyncMock(return_value=True)

    evt_map = {e.get("event_id"): e for e in (events or [])}
    event_store = MagicMock()
    event_store.append = AsyncMock(return_value="evt-new")
    event_store.get_by_event_id = AsyncMock(side_effect=lambda eid: evt_map.get(eid))
    event_store.get_latest = AsyncMock(return_value=None)
    return store, event_store


@pytest.mark.asyncio
async def test_confirm_no_analysis_event_id_falls_back_to_verify_state():
    """没传 analysisEventId 时，使用 verify_state.analysis_event_id（自动同步到最新分析）。"""
    ticket = {
        "ticket_id": "tic-1",
        "status": TicketStatus.PENDING_CONFIRM.value,
        "config": {"verify_plan": {"initial_delay_min": 1, "consecutive": 3, "max_runs": 12}},
        "verify_state": {"analysis_event_id": "evt-latest"},
    }
    latest_evt = {
        "event_id": "evt-latest",
        "ticket_id": "tic-1",
        "kind": TicketEventKind.ANALYSIS.value,
    }
    store, event_store = _make_stores(ticket, events=[latest_evt])
    res, err = await confirm(
        "tic-1", actor="user:a", analysis_event_id="", store=store, event_store=event_store
    )
    assert err is None
    # 校验 verify_state 已正确初始化并锚定到 latest
    store.update.assert_awaited()
    updates = store.update.call_args.args[1]
    assert updates["verify_state"]["analysis_event_id"] == "evt-latest"


@pytest.mark.asyncio
async def test_confirm_rejects_when_no_analysis_at_all():
    """既没传 analysisEventId 也没有 verify_state 锚点 → 拒绝（无可用版本）。"""
    ticket = {
        "ticket_id": "tic-1",
        "status": TicketStatus.PENDING_CONFIRM.value,
        "config": {},
        "verify_state": None,
    }
    store, event_store = _make_stores(ticket)
    res, err = await confirm(
        "tic-1", actor="user:a", analysis_event_id=None, store=store, event_store=event_store
    )
    assert res is None
    assert err and "暂无生效" in err


@pytest.mark.asyncio
async def test_confirm_rejects_invalid_analysis_event_id():
    """传了 id 但不属于本工单 / 非 analysis kind，也报错。"""
    ticket = {"ticket_id": "tic-1", "status": TicketStatus.PENDING_CONFIRM.value, "config": {}}
    # 注意：事件归属在 ticket_id="other"，应当判为非法
    other_evt = {
        "event_id": "evt-x",
        "ticket_id": "other",
        "kind": TicketEventKind.ANALYSIS.value,
    }
    store, event_store = _make_stores(ticket, events=[other_evt])
    res, err = await confirm(
        "tic-1",
        actor="user:a",
        analysis_event_id="evt-x",
        store=store,
        event_store=event_store,
    )
    assert res is None
    assert err and "无效" in err


@pytest.mark.asyncio
async def test_set_effective_analysis_only_in_pending_confirm():
    """仅 pending_confirm 允许设置生效版本。"""
    ticket = {
        "ticket_id": "tic-1",
        "status": TicketStatus.PENDING_VERIFY.value,  # 错误状态
        "config": {},
    }
    evt = {
        "event_id": "evt-a1",
        "ticket_id": "tic-1",
        "kind": TicketEventKind.ANALYSIS.value,
    }
    store, event_store = _make_stores(ticket, events=[evt])
    res, err = await set_effective_analysis(
        "tic-1", "evt-a1", actor="user:a", store=store, event_store=event_store
    )
    assert res is None
    assert err and "待确认" in err
    store.update.assert_not_awaited()


@pytest.mark.asyncio
async def test_set_effective_analysis_writes_verify_state_and_comment():
    """合法路径：把生效版本写到 verify_state.analysis_event_id 并追加 comment 事件。"""
    ticket = {
        "ticket_id": "tic-1",
        "status": TicketStatus.PENDING_CONFIRM.value,
        "config": {},
        "verify_state": None,
    }
    evt = {
        "event_id": "evt-a1",
        "ticket_id": "tic-1",
        "kind": TicketEventKind.ANALYSIS.value,
    }
    store, event_store = _make_stores(ticket, events=[evt])
    res, err = await set_effective_analysis(
        "tic-1", "evt-a1", actor="user:a", store=store, event_store=event_store
    )
    assert err is None
    store.update.assert_awaited_once()
    updates = store.update.call_args.args[1]
    assert updates["verify_state"]["analysis_event_id"] == "evt-a1"

    event_store.append.assert_awaited_once()
    appended = event_store.append.call_args.args[0]
    assert appended["kind"] == TicketEventKind.COMMENT.value
    assert appended["payload"]["effective_analysis_event_id"] == "evt-a1"
    # 用户显式选择 → user_set=True，后续新分析不应自动覆盖
    assert updates["verify_state"]["analysis_event_id_user_set"] is True


@pytest.mark.asyncio
async def test_confirm_preserves_user_set_flag():
    """用户已显式 lock 的版本，confirm 后仍保留 user_set=True 标志。"""
    ticket = {
        "ticket_id": "tic-1",
        "status": TicketStatus.PENDING_CONFIRM.value,
        "config": {"verify_plan": {"initial_delay_min": 1, "consecutive": 3, "max_runs": 12}},
        "verify_state": {
            "analysis_event_id": "evt-user-pick",
            "analysis_event_id_user_set": True,
        },
    }
    evt = {
        "event_id": "evt-user-pick",
        "ticket_id": "tic-1",
        "kind": TicketEventKind.ANALYSIS.value,
    }
    store, event_store = _make_stores(ticket, events=[evt])
    res, err = await confirm("tic-1", actor="user:a", store=store, event_store=event_store)
    assert err is None
    updates = store.update.call_args.args[1]
    assert updates["verify_state"]["analysis_event_id"] == "evt-user-pick"
    assert updates["verify_state"]["analysis_event_id_user_set"] is True


@pytest.mark.asyncio
async def test_process_verify_result_event_payload_carries_only_metadata():
    """VERIFY 事件 payload 只携带元信息；report 全文由调用方写 reports 集合，本函数不参与。"""
    ticket = {
        "ticket_id": "tic-1",
        "status": TicketStatus.PENDING_VERIFY.value,
        "verify_state": {
            "consecutive_pass": 0,
            "consecutive_required": 3,
            "runs_executed": 0,
            "max_runs": 12,
            "interval_min": 1,
            "analysis_event_id": "evt-a1",
        },
    }
    store, event_store = _make_stores(ticket)

    res, err = await process_verify_result(
        "tic-1",
        "undecidable",
        actor="system",
        summary="x" * 500,
        analysis_event_id="evt-a1",
        trace_id="tr-1",
        store=store,
        event_store=event_store,
    )
    assert err is None
    event_store.append.assert_awaited()
    verify_call = next(
        c for c in event_store.append.call_args_list
        if c.args[0].get("kind") == TicketEventKind.VERIFY.value
    )
    payload = verify_call.args[0]["payload"]
    assert "report" not in payload, "report 全文不应再写入 ticket_events.payload"
    assert payload["analysis_event_id"] == "evt-a1"
    assert payload["trace_id"] == "tr-1"


@pytest.mark.asyncio
async def test_process_verify_result_falls_back_to_locked_analysis_event_id():
    """没传 analysis_event_id 时，事件 payload 沿用 verify_state 上锁定的版本。"""
    ticket = {
        "ticket_id": "tic-1",
        "status": TicketStatus.PENDING_VERIFY.value,
        "verify_state": {
            "consecutive_pass": 0,
            "consecutive_required": 3,
            "runs_executed": 0,
            "max_runs": 12,
            "interval_min": 1,
            "analysis_event_id": "evt-locked",
        },
    }
    store, event_store = _make_stores(ticket)
    await process_verify_result(
        "tic-1",
        "pass",
        actor="system",
        summary="ok",
        store=store,
        event_store=event_store,
    )
    verify_call = next(
        c for c in event_store.append.call_args_list
        if c.args[0].get("kind") == TicketEventKind.VERIFY.value
    )
    assert verify_call.args[0]["payload"]["analysis_event_id"] == "evt-locked"


# ======================= reanalyze 保留用户的版本锁定 =======================


@pytest.mark.asyncio
async def test_reanalyze_preserves_user_set_lock():
    """用户显式 lock 过 v1 → reanalyze → user_set + analysis_event_id 都保留，运行时字段清掉。"""
    from unittest.mock import patch

    ticket = {
        "ticket_id": "tic-1",
        "status": TicketStatus.PENDING_CONFIRM.value,
        "config": {},
        "verify_state": {
            "analysis_event_id": "evt-user-pick",
            "analysis_event_id_user_set": True,
            "runs_executed": 5,
            "consecutive_pass": 1,
            "next_run_at": NOW,
        },
    }
    store, event_store = _make_stores(ticket)
    with patch("atticus.services.ticket_agent_service.enqueue_analysis"):
        res, err = await reanalyze(
            "tic-1", actor="user:a", store=store, event_store=event_store
        )
    assert err is None
    updates = store.update.call_args.args[1]
    new_vs = updates.get("verify_state") or {}
    assert new_vs.get("analysis_event_id") == "evt-user-pick"
    assert new_vs.get("analysis_event_id_user_set") is True
    # 运行时字段被清掉，避免 stale 数据被后续 init_verify_state 误读
    assert "runs_executed" not in new_vs
    assert "consecutive_pass" not in new_vs
    assert "next_run_at" not in new_vs


@pytest.mark.asyncio
async def test_reanalyze_clears_verify_state_when_no_user_lock():
    """缺省 user_set=False 时，verify_state 被整片清空，等新分析自动同步到最新。"""
    from unittest.mock import patch

    ticket = {
        "ticket_id": "tic-1",
        "status": TicketStatus.PENDING_CONFIRM.value,
        "config": {},
        "verify_state": {
            "analysis_event_id": "evt-auto",
            "runs_executed": 2,
        },
    }
    store, event_store = _make_stores(ticket)
    with patch("atticus.services.ticket_agent_service.enqueue_analysis"):
        res, err = await reanalyze(
            "tic-1", actor="user:a", store=store, event_store=event_store
        )
    assert err is None
    updates = store.update.call_args.args[1]
    assert updates.get("verify_state") is None


# ======================= delete_ticket 边界 =======================


@pytest.mark.asyncio
async def test_delete_ticket_allows_creator_when_owner_differs():
    """与前端 isMine 一致：created_by 命中也可删（即便 owner_email 是别人）。"""
    ticket = {
        "ticket_id": "tic-1",
        "status": TicketStatus.PENDING_CONFIRM.value,
        "owner_email": "alice@example.com",
        "created_by": "bob@example.com",
    }
    store, event_store = _make_stores(ticket)
    store.delete_by_ticket_id = AsyncMock(return_value=True)
    event_store.delete_by_ticket_id = AsyncMock(return_value=0)
    ok, err = await delete_ticket(
        "tic-1", actor_email="bob@example.com", store=store, event_store=event_store
    )
    assert ok is True, err


@pytest.mark.asyncio
async def test_delete_ticket_rejects_stranger():
    """既不是 owner 也不是 creator → 拒绝。"""
    ticket = {
        "ticket_id": "tic-1",
        "status": TicketStatus.PENDING_CONFIRM.value,
        "owner_email": "alice@example.com",
        "created_by": "bob@example.com",
    }
    store, event_store = _make_stores(ticket)
    ok, err = await delete_ticket(
        "tic-1", actor_email="carol@example.com", store=store, event_store=event_store
    )
    assert ok is False
    assert err and "无权限" in err


@pytest.mark.asyncio
async def test_delete_ticket_owner_check_case_insensitive():
    """owner 邮箱比较应大小写不敏感。"""
    ticket = {
        "ticket_id": "tic-1",
        "status": TicketStatus.PENDING_CONFIRM.value,
        "owner_email": "Alice@Example.com",
    }
    store, event_store = _make_stores(ticket)
    store.delete_by_ticket_id = AsyncMock(return_value=True)
    event_store.delete_by_ticket_id = AsyncMock(return_value=1)
    ok, err = await delete_ticket(
        "tic-1", actor_email="alice@example.com", store=store, event_store=event_store
    )
    assert ok is True
    assert err is None


@pytest.mark.asyncio
async def test_delete_ticket_rejects_closed_with_inflight_writeback():
    """closed + 有 SOP + 还没 writeback/agent_failed 事件 → 拒绝删除。"""
    ticket = {
        "ticket_id": "tic-1",
        "status": TicketStatus.CLOSED.value,
        "owner_email": "a@b",
        "config": {"sop": "wiki://write-back"},
    }
    store, event_store = _make_stores(ticket)
    # get_latest 默认 return_value=None → 模拟"没看到 writeback / agent_failed"
    store.delete_by_ticket_id = AsyncMock(return_value=True)
    ok, err = await delete_ticket(
        "tic-1", actor_email="a@b", store=store, event_store=event_store
    )
    assert ok is False
    assert err and "回写尚未完成" in err
    store.delete_by_ticket_id.assert_not_awaited()


@pytest.mark.asyncio
async def test_delete_ticket_closed_allows_when_writeback_done():
    """closed + 已存在 writeback 事件 → 允许删除（先删 ticket 后删 events）。"""
    ticket = {
        "ticket_id": "tic-1",
        "status": TicketStatus.CLOSED.value,
        "owner_email": "a@b",
        "config": {"sop": "wiki://x"},
    }
    store, event_store = _make_stores(ticket)
    store.delete_by_ticket_id = AsyncMock(return_value=True)
    event_store.delete_by_ticket_id = AsyncMock(return_value=3)
    event_store.get_latest = AsyncMock(side_effect=lambda tid, kind: (
        {"event_id": "evt-wb", "kind": kind} if kind == TicketEventKind.WRITEBACK.value else None
    ))
    ok, err = await delete_ticket(
        "tic-1", actor_email="a@b", store=store, event_store=event_store
    )
    assert ok is True
    # 先删 ticket，再删 events
    store.delete_by_ticket_id.assert_awaited_once_with("tic-1")
    event_store.delete_by_ticket_id.assert_awaited_once_with("tic-1")


@pytest.mark.asyncio
async def test_delete_ticket_closed_allows_false_positive_with_sop():
    """closed + 有 SOP + 「误报」标签 → 允许删除（误报关闭不投递 writeback）。"""
    ticket = {
        "ticket_id": "tic-1",
        "status": TicketStatus.CLOSED.value,
        "owner_email": "a@b",
        "config": {"sop": "wiki://x"},
        "labels": ["误报"],
    }
    store, event_store = _make_stores(ticket)
    store.delete_by_ticket_id = AsyncMock(return_value=True)
    event_store.delete_by_ticket_id = AsyncMock(return_value=2)
    ok, err = await delete_ticket(
        "tic-1", actor_email="a@b", store=store, event_store=event_store
    )
    assert ok is True
    # 误报路径不查 writeback / agent_failed 事件，跳过保护
    event_store.get_latest.assert_not_awaited()


# ======================= source_label =======================


@pytest.mark.parametrize(
    "src,expected",
    [
        ("atticus.page", "手动创建"),
        ("alert-api", "alert-api"),  # 未知 source 原样返回
        ("", ""),
        (None, ""),
    ],
)
def test_source_label(src, expected):
    assert source_label(src) == expected
