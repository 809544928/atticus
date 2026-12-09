"""Tests for atticus.infra.trace_lifecycle."""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest

import atticus.infra.trace_lifecycle as tlm

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_module_state():
    """Reset module-level state between tests."""
    tlm._active_traces.clear()
    tlm._renewal_task = None
    yield
    tlm._active_traces.clear()
    tlm._renewal_task = None


class FakeRedis:
    """Minimal async Redis mock using in-memory dicts."""

    def __init__(self):
        self._zset: dict[str, dict[str, float]] = {}
        self._hash: dict[str, dict[str, str]] = {}
        self._string: dict[str, str] = {}
        self._set: dict[str, set[str]] = {}
        self._ttl: dict[str, int] = {}

    async def zadd(self, key, mapping, *, xx=False, nx=False):
        zs = self._zset.setdefault(key, {})
        added = 0
        for member, score in mapping.items():
            if xx and member not in zs:
                continue
            if nx and member in zs:
                continue
            existed = member in zs
            zs[member] = score
            if not existed:
                added += 1
        return added

    async def zrem(self, key, *members):
        zs = self._zset.get(key, {})
        removed = 0
        for m in members:
            if m in zs:
                del zs[m]
                removed += 1
        return removed

    async def zrange(self, key, start, end, **kw):
        zs = self._zset.get(key, {})
        items = sorted(zs.items(), key=lambda x: x[1])
        if end == -1:
            end = len(items)
        else:
            end = end + 1
        return [k for k, v in items[start:end]]

    async def zrangebyscore(self, key, min_score, max_score):
        zs = self._zset.get(key, {})
        results = []
        for member, score in sorted(zs.items(), key=lambda x: x[1]):
            if min_score != "-inf" and score < float(min_score):
                continue
            if max_score != "+inf" and score > float(max_score):
                continue
            results.append(member)
        return results

    async def zscore(self, key, member):
        return self._zset.get(key, {}).get(member)

    async def zcard(self, key):
        return len(self._zset.get(key, {}))

    async def hset(self, key, mapping=None, **kw):
        h = self._hash.setdefault(key, {})
        if mapping:
            h.update({str(k): str(v) for k, v in mapping.items()})
        if kw:
            h.update({str(k): str(v) for k, v in kw.items()})
        return len(mapping or {}) + len(kw)

    async def hgetall(self, key):
        return dict(self._hash.get(key, {}))

    async def hmget(self, key, *fields):
        h = self._hash.get(key, {})
        return [h.get(f) for f in fields]

    async def delete(self, *keys):
        removed = 0
        for k in keys:
            for store in (self._hash, self._string, self._set, self._zset):
                if k in store:
                    del store[k]
                    removed += 1
            self._ttl.pop(k, None)
        return removed

    async def exists(self, key):
        return int(
            key in self._string or key in self._hash or key in self._zset or key in self._set
        )

    async def expire(self, key, seconds):
        self._ttl[key] = seconds
        return 1

    async def srem(self, key, *members):
        s = self._set.get(key, set())
        removed = 0
        for m in members:
            if m in s:
                s.discard(m)
                removed += 1
        return removed

    async def sadd(self, key, *members):
        s = self._set.setdefault(key, set())
        added = 0
        for m in members:
            if m not in s:
                s.add(m)
                added += 1
        return added

    async def smembers(self, key):
        return self._set.get(key, set())

    async def set(self, key, value, **kw):
        self._string[key] = str(value)
        return True

    async def hget(self, key, field):
        return self._hash.get(key, {}).get(field)

    async def eval(self, script, num_keys, *args):
        """Implement just the _REGISTER_LIMIT_LUA semantics for tests."""
        # Match by signature, not text — keep the test brittleness low.
        if "ZCARD" in script and "ZADD" in script and num_keys == 1:
            key = args[0]
            trace_id = args[1]
            limit = int(args[2])
            score = float(args[3])
            cnt = len(self._zset.get(key, {}))
            if cnt >= limit:
                return [0, cnt]
            self._zset.setdefault(key, {})[trace_id] = score
            return [1, cnt + 1]
        raise NotImplementedError("FakeRedis.eval: unsupported script")

    def scan_iter(self, match=None, count=100):
        """Async iterator over all keys (union across stores) filtered by match."""
        prefix = None
        if match and match.endswith("*"):
            prefix = match[:-1]
        all_keys: set[str] = set()
        for store in (self._zset, self._hash, self._string, self._set):
            all_keys.update(store.keys())

        async def _iter():
            for k in all_keys:
                if prefix is None or k.startswith(prefix):
                    yield k

        return _iter()

    def pipeline(self, transaction=False):
        return FakePipeline(self)


class FakePipeline:
    """Async context-manager pipeline that batches and executes on FakeRedis."""

    def __init__(self, redis: FakeRedis):
        self._redis = redis
        self._commands: list[tuple] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    def zadd(self, key, mapping, **kw):
        self._commands.append(("zadd", key, mapping, kw))

    def zrem(self, key, *members):
        self._commands.append(("zrem", key, members))

    def zrange(self, key, start, end, **kw):
        self._commands.append(("zrange", key, start, end, kw))

    def zcard(self, key):
        self._commands.append(("zcard", key))

    def hset(self, key, mapping=None, **kw):
        self._commands.append(("hset", key, mapping, kw))

    def hmget(self, key, *fields):
        self._commands.append(("hmget", key, fields))

    def hgetall(self, key):
        self._commands.append(("hgetall", key))

    def exists(self, key):
        self._commands.append(("exists", key))

    def delete(self, *keys):
        self._commands.append(("delete", keys))

    def expire(self, key, seconds):
        self._commands.append(("expire", key, seconds))

    def srem(self, key, *members):
        self._commands.append(("srem", key, members))

    async def execute(self):
        results = []
        for cmd in self._commands:
            op = cmd[0]
            if op == "zadd":
                results.append(await self._redis.zadd(cmd[1], cmd[2], **cmd[3]))
            elif op == "zrem":
                results.append(await self._redis.zrem(cmd[1], *cmd[2]))
            elif op == "hset":
                results.append(await self._redis.hset(cmd[1], mapping=cmd[2], **cmd[3]))
            elif op == "hmget":
                results.append(await self._redis.hmget(cmd[1], *cmd[2]))
            elif op == "hgetall":
                results.append(await self._redis.hgetall(cmd[1]))
            elif op == "exists":
                results.append(await self._redis.exists(cmd[1]))
            elif op == "delete":
                results.append(await self._redis.delete(*cmd[1]))
            elif op == "expire":
                results.append(await self._redis.expire(cmd[1], cmd[2]))
            elif op == "srem":
                results.append(await self._redis.srem(cmd[1], *cmd[2]))
            elif op == "zrange":
                results.append(await self._redis.zrange(cmd[1], cmd[2], cmd[3], **cmd[4]))
            elif op == "zcard":
                results.append(await self._redis.zcard(cmd[1]))
        self._commands.clear()
        return results


def _make_fake_redis() -> FakeRedis:
    r = FakeRedis()
    r._string["atticus:pod:test-pod"] = "1"
    return r


@pytest.fixture
def fake_redis():
    return _make_fake_redis()


@pytest.fixture
def patched(fake_redis):
    async def _fake_list_agents():
        # Derive agent names from whatever agent_running ZSETs exist in fake redis.
        prefix = f"{tlm._AGENT_RUNNING_KEY_PREFIX}:"
        return sorted(k[len(prefix) :] for k in fake_redis._zset.keys() if k.startswith(prefix))

    with (
        patch.object(tlm, "get_redis_client", return_value=fake_redis),
        patch.object(tlm, "get_pod_id", return_value="test-pod"),
        patch.object(tlm, "_get_agent_limit", return_value=3),
        patch.object(tlm, "_list_agent_names_from_mongo", side_effect=_fake_list_agents),
    ):
        yield fake_redis


# ---------------------------------------------------------------------------
# register_trace / unregister_trace
# ---------------------------------------------------------------------------


class TestRegisterTrace:
    @pytest.mark.asyncio
    async def test_register_within_limit(self, patched):
        ok, count, limit = await tlm.register_trace("t1", "agent-a", "alert_analysis")
        assert ok is True
        assert count == 1
        assert limit == 3
        assert "t1" in tlm._active_traces

    @pytest.mark.asyncio
    async def test_register_at_limit_rejects(self, patched):
        for i in range(3):
            ok, _, _ = await tlm.register_trace(f"t{i}", "agent-a", "alert_analysis")
            assert ok is True

        ok, count, limit = await tlm.register_trace("t-extra", "agent-a", "alert_analysis")
        assert ok is False
        assert count == 3
        assert "t-extra" not in tlm._active_traces

    @pytest.mark.asyncio
    async def test_enforce_false_always_succeeds(self, patched):
        for i in range(3):
            await tlm.register_trace(f"t{i}", "agent-a", "alert_analysis")

        ok, _, _ = await tlm.register_trace(
            "t-recovery",
            "agent-a",
            "alert_analysis",
            enforce_limit=False,
        )
        assert ok is True
        assert "t-recovery" in tlm._active_traces

    @pytest.mark.asyncio
    async def test_different_agent_not_counted(self, patched):
        for i in range(3):
            await tlm.register_trace(f"t{i}", "agent-a", "alert_analysis")

        ok, count, _ = await tlm.register_trace("t-b", "agent-b", "alert_analysis")
        assert ok is True
        assert count == 1

    @pytest.mark.asyncio
    async def test_cross_pod_takeover_no_duplicate(self, patched, fake_redis):
        await tlm.register_trace("t1", "agent-a", "alert_analysis")
        zcard = await fake_redis.zcard(tlm._ZSET_KEY)
        assert zcard == 1

        with patch.object(tlm, "get_pod_id", return_value="other-pod"):
            fake_redis._string["atticus:pod:other-pod"] = "1"
            ok, _, _ = await tlm.register_trace(
                "t1",
                "agent-a",
                "alert_analysis",
                enforce_limit=False,
            )
            assert ok is True

        zcard = await fake_redis.zcard(tlm._ZSET_KEY)
        assert zcard == 1

        meta = await fake_redis.hgetall(tlm._meta_key("t1"))
        assert meta["pod_id"] == "other-pod"


class TestUnregisterTrace:
    @pytest.mark.asyncio
    async def test_unregister_cleans_all(self, patched, fake_redis):
        await tlm.register_trace("t1", "agent-a", "alert_analysis")
        assert "t1" in tlm._active_traces

        fake_redis._string[f"{tlm._LEGACY_TRACE_KEY_PREFIX}:t1"] = "x"
        fake_redis._set.setdefault(tlm._LEGACY_TRACE_INDEX_SET, set()).add("t1")

        await tlm.unregister_trace("t1")

        assert "t1" not in tlm._active_traces
        assert await fake_redis.zcard(tlm._ZSET_KEY) == 0
        assert await fake_redis.hgetall(tlm._meta_key("t1")) == {}
        assert f"{tlm._LEGACY_TRACE_KEY_PREFIX}:t1" not in fake_redis._string

    @pytest.mark.asyncio
    async def test_unregister_idempotent(self, patched):
        await tlm.register_trace("t1", "agent-a", "alert_analysis")
        await tlm.unregister_trace("t1")
        await tlm.unregister_trace("t1")

    @pytest.mark.asyncio
    async def test_release_then_acquire_succeeds(self, patched):
        for i in range(3):
            await tlm.register_trace(f"t{i}", "agent-a", "alert_analysis")

        await tlm.unregister_trace("t0")
        ok, _, _ = await tlm.register_trace("t-new", "agent-a", "alert_analysis")
        assert ok is True


class TestPodHeartbeatFiltering:
    @pytest.mark.asyncio
    async def test_dead_pod_still_occupies_until_recovery(self, patched, fake_redis):
        """Under the agent_running design, dead-pod slots remain occupied
        until recovery or reconcile clears them. This is the documented
        ``30s + recovery cycle`` window — limit-small agents may briefly
        over-reject until cleanup completes."""
        await tlm.register_trace("t1", "agent-a", "alert_analysis")
        await tlm.register_trace("t2", "agent-a", "alert_analysis")
        await tlm.register_trace("t3", "agent-a", "alert_analysis")

        # Kill the original pod's heartbeat.
        del fake_redis._string["atticus:pod:test-pod"]

        # New pod tries to register; dead-pod slots still occupy the quota.
        with patch.object(tlm, "get_pod_id", return_value="new-pod"):
            fake_redis._string["atticus:pod:new-pod"] = "1"
            ok, count, _ = await tlm.register_trace("t4", "agent-a", "alert_analysis")
            assert ok is False
            assert count == 3

    @pytest.mark.asyncio
    async def test_snapshot_marks_dead_pod_status(self, patched, fake_redis):
        """Dead-pod occupants stay visible with status=pod_dead so the UI
        matches agent_running occupancy before recovery clears them."""
        await tlm.register_trace("t1", "agent-a", "alert_analysis")
        await tlm.register_trace("t2", "agent-a", "alert_analysis")
        del fake_redis._string["atticus:pod:test-pod"]

        snapshot = await tlm.get_agent_concurrency_snapshot()
        by_agent = {s["agentName"]: s for s in snapshot}
        agent_a = by_agent["agent-a"]
        assert agent_a["running"] == 2
        assert {t["status"] for t in agent_a["traces"]} == {"pod_dead"}


class TestAcquireDoesNotClean:
    @pytest.mark.asyncio
    async def test_acquire_preserves_stale_members(self, patched, fake_redis):
        """register_trace must never ZREM or DEL meta — cleanup is unregister_trace's job."""
        stale_score = int(time.time() * 1000) - tlm._LIFECYCLE_TTL_MS - 1000
        await fake_redis.zadd(tlm._ZSET_KEY, {"stale-trace": stale_score})
        await fake_redis.hset(
            tlm._meta_key("stale-trace"),
            mapping={
                "pod_id": "dead-pod",
                "agent_name": "agent-a",
                "source": "x",
                "started_at": "0",
            },
        )

        ok, _, _ = await tlm.register_trace("t-new", "agent-a", "alert_analysis")
        assert ok is True

        assert await fake_redis.zcard(tlm._ZSET_KEY) == 2
        assert await fake_redis.hgetall(tlm._meta_key("stale-trace")) != {}


# ---------------------------------------------------------------------------
# scan_interrupted_traces
# ---------------------------------------------------------------------------


class TestScanInterruptedTraces:
    @pytest.mark.asyncio
    async def test_pod_dead_reason(self, patched, fake_redis):
        await tlm.register_trace("t1", "agent-a", "alert_analysis")
        del fake_redis._string["atticus:pod:test-pod"]

        results = await tlm.scan_interrupted_traces(r=fake_redis)
        assert len(results) == 1
        assert results[0]["trace_id"] == "t1"
        assert results[0]["reason"] == "pod_dead"

    @pytest.mark.asyncio
    async def test_score_timeout_reason(self, patched, fake_redis):
        old_score = int(time.time() * 1000) - tlm._LIFECYCLE_TTL_MS - 1000
        await fake_redis.zadd(tlm._ZSET_KEY, {"t-old": old_score})
        await fake_redis.hset(
            tlm._meta_key("t-old"),
            mapping={
                "pod_id": "test-pod",
                "agent_name": "agent-a",
                "source": "x",
                "started_at": "0",
            },
        )

        results = await tlm.scan_interrupted_traces(r=fake_redis)
        timeout_entries = [r for r in results if r["reason"] == "score_timeout"]
        assert len(timeout_entries) == 1
        assert timeout_entries[0]["trace_id"] == "t-old"

    @pytest.mark.asyncio
    async def test_meta_missing_reason(self, patched, fake_redis):
        await fake_redis.zadd(tlm._ZSET_KEY, {"orphan": int(time.time() * 1000)})

        results = await tlm.scan_interrupted_traces(r=fake_redis)
        missing = [r for r in results if r["reason"] == "meta_missing"]
        assert len(missing) == 1
        assert missing[0]["trace_id"] == "orphan"


# ---------------------------------------------------------------------------
# enforce=True vs enforce=False concurrency
# ---------------------------------------------------------------------------


class TestEnforceMixedConcurrency:
    @pytest.mark.asyncio
    async def test_enforce_true_and_false_mixed(self, patched):
        """limit=3: 2 enforce=True + 1 enforce=False = 3 total.
        4th enforce=True rejected. 5th enforce=False passes.
        """
        ok1, _, _ = await tlm.register_trace("t1", "agent-a", "s")
        ok2, _, _ = await tlm.register_trace("t2", "agent-a", "s")
        ok3, _, _ = await tlm.register_trace(
            "t-rec",
            "agent-a",
            "s",
            enforce_limit=False,
        )
        assert ok1 and ok2 and ok3

        ok4, _, _ = await tlm.register_trace("t4", "agent-a", "s")
        assert ok4 is False

        ok5, _, _ = await tlm.register_trace(
            "t-rec2",
            "agent-a",
            "s",
            enforce_limit=False,
        )
        assert ok5 is True


# ---------------------------------------------------------------------------
# Redis failure → fail-open
# ---------------------------------------------------------------------------


class TestRedisFailOpen:
    @pytest.mark.asyncio
    async def test_no_redis_client(self):
        with (
            patch.object(tlm, "get_redis_client", return_value=None),
            patch.object(tlm, "get_pod_id", return_value="test-pod"),
        ):
            ok, count, limit = await tlm.register_trace("t1", "agent-a", "s")
            assert ok is True
            assert count == 0
            assert limit == 0


# ---------------------------------------------------------------------------
# _get_agent_limit resolver: explicit → "default" key → fallback
# ---------------------------------------------------------------------------


class TestGetAgentLimit:
    def _patch_setting(self, value):
        from atticus.infra import config as cfg

        return patch.object(cfg.dynamic_settings, "agent_max_concurrent", value, create=True)

    def test_explicit_overrides_default(self):
        with self._patch_setting('{"default": 30, "alert_x": 5}'):
            assert tlm._get_agent_limit("alert_x") == 5

    def test_falls_back_to_default_key(self):
        with self._patch_setting('{"default": 30, "alert_x": 5}'):
            assert tlm._get_agent_limit("not_listed") == 30

    def test_falls_back_to_code_constant_when_unconfigured(self):
        with self._patch_setting(None):
            assert tlm._get_agent_limit("anything") == tlm._FALLBACK_AGENT_LIMIT

    def test_falls_back_to_code_constant_when_no_default(self):
        with self._patch_setting('{"alert_x": 5}'):
            assert tlm._get_agent_limit("not_listed") == tlm._FALLBACK_AGENT_LIMIT

    def test_invalid_json_uses_code_constant(self):
        with self._patch_setting("{not json"):
            assert tlm._get_agent_limit("a") == tlm._FALLBACK_AGENT_LIMIT

    def test_zero_or_negative_clamped_to_one(self):
        with self._patch_setting('{"default": 0}'):
            assert tlm._get_agent_limit("anything") == 1


# ---------------------------------------------------------------------------
# Meta TTL
# ---------------------------------------------------------------------------


class TestMetaTTL:
    @pytest.mark.asyncio
    async def test_meta_ttl_set_on_register(self, patched, fake_redis):
        await tlm.register_trace("t1", "agent-a", "alert_analysis")
        ttl = fake_redis._ttl.get(tlm._meta_key("t1"))
        assert ttl == tlm._META_TTL_S


# ---------------------------------------------------------------------------
# get_agent_concurrency_snapshot
# ---------------------------------------------------------------------------


class TestGetAgentConcurrencySnapshot:
    @pytest.mark.asyncio
    async def test_snapshot_counts(self, patched):
        await tlm.register_trace("t1", "agent-a", "s")
        await tlm.register_trace("t2", "agent-a", "s")
        await tlm.register_trace("t3", "agent-b", "s")

        snapshot = await tlm.get_agent_concurrency_snapshot()
        by_agent = {s["agentName"]: s for s in snapshot}
        assert by_agent["agent-a"]["running"] == 2
        assert by_agent["agent-b"]["running"] == 1

    @pytest.mark.asyncio
    async def test_snapshot_includes_trace_details(self, patched, fake_redis):
        await tlm.register_trace("t1", "agent-a", "alert_analysis")

        snapshot = await tlm.get_agent_concurrency_snapshot()
        agent_a = next(s for s in snapshot if s["agentName"] == "agent-a")
        assert agent_a["running"] == 1
        assert len(agent_a["traces"]) == 1
        trace = agent_a["traces"][0]
        assert trace["traceId"] == "t1"
        assert trace["source"] == "alert_analysis"
        assert trace["podId"] == "test-pod"
        assert trace["startedAt"] > 0
        assert trace["status"] == "running"


# ---------------------------------------------------------------------------
# agent_running ZSET (single source of truth for rate-limiting)
# ---------------------------------------------------------------------------


class TestAgentRunningZSet:
    @pytest.mark.asyncio
    async def test_register_adds_to_agent_running(self, patched, fake_redis):
        await tlm.register_trace("t1", "agent-a", "alert_analysis")
        agent_key = tlm._agent_running_key("agent-a")
        assert await fake_redis.zcard(agent_key) == 1
        members = await fake_redis.zrange(agent_key, 0, -1)
        assert members == ["t1"]

    @pytest.mark.asyncio
    async def test_per_agent_isolation(self, patched, fake_redis):
        await tlm.register_trace("t1", "agent-a", "s")
        await tlm.register_trace("t2", "agent-b", "s")

        assert await fake_redis.zcard(tlm._agent_running_key("agent-a")) == 1
        assert await fake_redis.zcard(tlm._agent_running_key("agent-b")) == 1

    @pytest.mark.asyncio
    async def test_unregister_releases_agent_running_first(self, patched, fake_redis):
        """unregister_trace must ZREM agent_running before lifecycle/meta."""
        await tlm.register_trace("t1", "agent-a", "s")
        agent_key = tlm._agent_running_key("agent-a")

        await tlm.unregister_trace("t1")

        assert await fake_redis.zcard(agent_key) == 0
        assert await fake_redis.zcard(tlm._ZSET_KEY) == 0
        assert await fake_redis.hgetall(tlm._meta_key("t1")) == {}


# ---------------------------------------------------------------------------
# Burst concurrency: Lua atomicity guarantees strict limit enforcement
# ---------------------------------------------------------------------------


class TestBurstAtomicity:
    @pytest.mark.asyncio
    async def test_concurrent_burst_does_not_exceed_limit(self, patched, fake_redis):
        """100 concurrent register calls with limit=3 → exactly 3 succeed."""
        import asyncio

        async def _try(tid):
            ok, _, _ = await tlm.register_trace(tid, "agent-a", "s")
            return ok

        results = await asyncio.gather(*[_try(f"t{i}") for i in range(100)])
        successes = sum(1 for r in results if r)
        assert successes == 3
        assert await fake_redis.zcard(tlm._agent_running_key("agent-a")) == 3


# ---------------------------------------------------------------------------
# Reconcile: agent_running converges to lifecycle (idempotent)
# ---------------------------------------------------------------------------


class TestReconcileAgentZsets:
    @pytest.mark.asyncio
    async def test_old_orphan_in_agent_running_swept(self, patched, fake_redis):
        """Orphans older than the grace window are removed; live entries kept."""
        await tlm.register_trace("t1", "agent-a", "s")

        # Inject an orphan whose registered_at is well before grace cutoff.
        agent_key = tlm._agent_running_key("agent-a")
        await fake_redis.zadd(agent_key, {"t-orphan": 0.0})
        assert await fake_redis.zcard(agent_key) == 2

        await tlm.reconcile_agent_zsets()

        assert await fake_redis.zcard(agent_key) == 1
        members = await fake_redis.zrange(agent_key, 0, -1)
        assert members == ["t1"]

    @pytest.mark.asyncio
    async def test_recent_orphan_within_grace_is_skipped(self, patched, fake_redis):
        """A freshly-written agent_running entry that has not yet appeared in
        lifecycle (in-flight register) must NOT be swept — otherwise reconcile
        would race with register and leak quota in the opposite direction."""
        agent_key = tlm._agent_running_key("agent-a")
        now_ms = int(time.time() * 1000)
        # Simulate in-flight register: agent_running written 'now',
        # lifecycle ZADD still en route (never happens in this test).
        await fake_redis.zadd(agent_key, {"t-inflight": float(now_ms)})

        await tlm.reconcile_agent_zsets()

        # Entry must survive — grace window protects it from being misjudged.
        assert await fake_redis.zcard(agent_key) == 1
        assert "t-inflight" in await fake_redis.zrange(agent_key, 0, -1)

    @pytest.mark.asyncio
    async def test_grace_window_override_for_test(self, patched, fake_redis):
        """Tests can pass a tiny grace_ms to exercise sweep behavior end-to-end."""
        agent_key = tlm._agent_running_key("agent-a")
        # Old orphan (score < cutoff even with grace_ms=0).
        await fake_redis.zadd(agent_key, {"old-orphan": 0.0})
        await tlm.reconcile_agent_zsets(grace_ms=0)
        assert await fake_redis.zcard(agent_key) == 0

    @pytest.mark.asyncio
    async def test_reconcile_idempotent(self, patched, fake_redis):
        await tlm.register_trace("t1", "agent-a", "s")
        await tlm.reconcile_agent_zsets()
        await tlm.reconcile_agent_zsets()
        await tlm.reconcile_agent_zsets()
        assert await fake_redis.zcard(tlm._agent_running_key("agent-a")) == 1

    @pytest.mark.asyncio
    async def test_reconcile_no_op_when_consistent(self, patched, fake_redis):
        await tlm.register_trace("t1", "agent-a", "s")
        await tlm.register_trace("t2", "agent-b", "s")
        await tlm.reconcile_agent_zsets()
        assert await fake_redis.zcard(tlm._agent_running_key("agent-a")) == 1
        assert await fake_redis.zcard(tlm._agent_running_key("agent-b")) == 1


# ---------------------------------------------------------------------------
# Renewal loop must NOT refresh agent_running scores
# ---------------------------------------------------------------------------


class TestRenewalLoopScope:
    @pytest.mark.asyncio
    async def test_renewal_only_touches_lifecycle(self, patched, fake_redis):
        """agent_running scores are static (registered_at_ms); reconcile alone
        garbage-collects them. Renewal must only refresh lifecycle + meta TTL."""
        import asyncio

        await tlm.register_trace("t1", "agent-a", "alert_analysis")
        agent_key = tlm._agent_running_key("agent-a")
        agent_score_before = await fake_redis.zscore(agent_key, "t1")
        lifecycle_score_before = await fake_redis.zscore(tlm._ZSET_KEY, "t1")

        # Run one iteration of the renewal loop manually.
        with patch.object(tlm, "_RENEW_INTERVAL_S", 0):
            task = asyncio.create_task(tlm._renewal_loop())
            await asyncio.sleep(0.05)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        lifecycle_score_after = await fake_redis.zscore(tlm._ZSET_KEY, "t1")
        agent_score_after = await fake_redis.zscore(agent_key, "t1")

        assert lifecycle_score_after >= lifecycle_score_before
        assert agent_score_after == agent_score_before  # unchanged
