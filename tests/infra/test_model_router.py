"""Unit tests for the multi-vendor model-routing core (``infra.model_router``)."""

from __future__ import annotations

import json

import pytest

from atticus.infra import model_router as mr


class FakeRedis:
    """Minimal async Redis fake: hash counters + string keys with TTL."""

    def __init__(self) -> None:
        self._hash: dict[str, dict[str, int]] = {}
        self._string: dict[str, str] = {}
        self._ttl: dict[str, int] = {}

    async def hincrby(self, key, field, amount=1):
        h = self._hash.setdefault(key, {})
        h[field] = int(h.get(field, 0)) + amount
        return h[field]

    async def hgetall(self, key):
        return {k: str(v) for k, v in self._hash.get(key, {}).items()}

    async def expire(self, key, seconds):
        self._ttl[key] = int(seconds)
        return 1

    async def set(self, key, value, ex=None, **kw):
        self._string[key] = str(value)
        if ex is not None:
            self._ttl[key] = int(ex)
        return True

    async def ttl(self, key):
        if key in self._string:
            return self._ttl.get(key, -1)
        return -2

    async def exists(self, key):
        return int(key in self._string or key in self._hash)


@pytest.fixture
def fake_redis(monkeypatch):
    r = FakeRedis()
    monkeypatch.setattr(mr, "get_redis_client", lambda: r)
    mr.reset_caches_for_tests()
    yield r
    mr.reset_caches_for_tests()


def _set_model_config(monkeypatch, mapping: dict):
    monkeypatch.setattr(mr.dynamic_settings, "llm_model_config", json.dumps(mapping), raising=False)


def _set_pools(monkeypatch, mapping: dict):
    monkeypatch.setattr(mr.dynamic_settings, "llm_model_pools", json.dumps(mapping), raising=False)


# --------------------------------------------------------------------------- #
# group_of / pools / params                                                    #
# --------------------------------------------------------------------------- #


def test_group_of_defaults_to_model_key(monkeypatch):
    monkeypatch.setattr(mr.dynamic_settings, "llm_model_config", None, raising=False)
    assert mr.group_of("gpt-5.4") == "gpt-5.4"


def test_group_of_reads_capacity_group(monkeypatch):
    _set_model_config(monkeypatch, {"a": {"capacity_group": "shared"}, "b": {}})
    assert mr.group_of("a") == "shared"
    assert mr.group_of("b") == "b"  # no capacity_group -> key itself


def test_get_pool_order_preserving_and_dedup(monkeypatch):
    _set_pools(monkeypatch, {"p": {"models": ["a", "b", "a", "c"]}})
    assert mr.get_pool("p") == ["a", "b", "c"]
    assert mr.is_pool_name("p") is True
    assert mr.get_pool("missing") is None
    assert mr.is_pool_name("missing") is False


@pytest.mark.parametrize(
    "raw,expected_threshold",
    [
        (None, 0.85),
        ('{"unhealthy_threshold": 0.5}', 0.5),
        ("not-json", 0.85),
        ('{"unhealthy_threshold": "oops"}', 0.85),
    ],
)
def test_load_params_per_field_fallback(monkeypatch, raw, expected_threshold):
    monkeypatch.setattr(mr.dynamic_settings, "model_routing_params", raw, raising=False)
    assert mr.load_params().unhealthy_threshold == expected_threshold


# --------------------------------------------------------------------------- #
# health / counts                                                              #
# --------------------------------------------------------------------------- #


async def test_health_unproven_model_is_one(fake_redis, monkeypatch):
    monkeypatch.setattr(mr.dynamic_settings, "model_routing_params", None, raising=False)
    # below min_samples -> treated healthy
    await mr.record_success("m")
    assert await mr.health_of("m") == 1.0


async def test_health_excludes_reject(fake_redis, monkeypatch):
    monkeypatch.setattr(
        mr.dynamic_settings, "model_routing_params", '{"min_samples": 4}', raising=False
    )
    _set_model_config(monkeypatch, {"m": {}})
    for _ in range(8):
        await mr.record_success("m")
    for _ in range(2):
        await mr.record_failure("m")
    for _ in range(50):
        await mr.record_reject("m")  # 429s must not lower health
    # 8 / (8+2) = 0.8
    assert await mr.health_of("m") == pytest.approx(0.8)


async def test_qps_counts_all_three(fake_redis, monkeypatch):
    monkeypatch.setattr(
        mr.dynamic_settings, "model_routing_params", '{"window_s": 10}', raising=False
    )
    _set_model_config(monkeypatch, {"m": {}})
    await mr.record_success("m")
    await mr.record_failure("m")
    await mr.record_reject("m")
    assert await mr.qps_of("m") == pytest.approx(3 / 10)


# --------------------------------------------------------------------------- #
# freeze                                                                       #
# --------------------------------------------------------------------------- #


async def test_record_reject_freezes_group(fake_redis, monkeypatch):
    _set_model_config(monkeypatch, {"a": {"capacity_group": "g"}, "b": {"capacity_group": "g"}})
    assert await mr.is_frozen("g") is False
    await mr.record_reject("a")
    # whole group frozen (b shares the group)
    assert await mr.is_frozen("g") is True
    assert await mr.is_frozen(mr.group_of("b")) is True


async def test_freeze_falls_back_to_local_when_no_redis(monkeypatch):
    monkeypatch.setattr(mr, "get_redis_client", lambda: None)
    mr.reset_caches_for_tests()
    _set_model_config(monkeypatch, {"a": {}})
    await mr.record_reject("a")
    assert await mr.is_frozen("a") is True
    mr.reset_caches_for_tests()


# --------------------------------------------------------------------------- #
# pick                                                                         #
# --------------------------------------------------------------------------- #


async def test_pick_returns_first_in_order(fake_redis, monkeypatch):
    _set_model_config(monkeypatch, {"a": {}, "b": {}, "c": {}})
    assert await mr.pick(["a", "b", "c"]) == "a"


async def test_pick_skips_frozen(fake_redis, monkeypatch):
    _set_model_config(monkeypatch, {"a": {}, "b": {}, "c": {}})
    await mr.record_reject("a")  # freezes group a
    assert await mr.pick(["a", "b", "c"]) == "b"


async def test_pick_skips_tried(fake_redis, monkeypatch):
    _set_model_config(monkeypatch, {"a": {}, "b": {}})
    assert await mr.pick(["a", "b"], tried={"a"}) == "b"


async def test_pick_returns_none_when_all_frozen(fake_redis, monkeypatch):
    _set_model_config(monkeypatch, {"a": {}, "b": {}})
    await mr.record_reject("a")
    await mr.record_reject("b")
    assert await mr.pick(["a", "b"]) is None


async def test_pick_best_effort_highest_health_when_all_unhealthy(fake_redis, monkeypatch):
    monkeypatch.setattr(
        mr.dynamic_settings,
        "model_routing_params",
        '{"min_samples": 4, "unhealthy_threshold": 0.9}',
        raising=False,
    )
    _set_model_config(monkeypatch, {"a": {}, "b": {}})
    # a: 5/10 = 0.5 ; b: 7/10 = 0.7 ; both < 0.9 and not frozen -> pick b (higher health)
    for _ in range(5):
        await mr.record_success("a")
    for _ in range(5):
        await mr.record_failure("a")
    for _ in range(7):
        await mr.record_success("b")
    for _ in range(3):
        await mr.record_failure("b")
    assert await mr.pick(["a", "b"]) == "b"


async def test_pick_empty_candidates(fake_redis):
    assert await mr.pick([]) is None


# --------------------------------------------------------------------------- #
# snapshot                                                                     #
# --------------------------------------------------------------------------- #


async def test_snapshot_shape(fake_redis, monkeypatch):
    _set_model_config(monkeypatch, {"a": {"capacity_group": "g"}})
    await mr.record_success("a")
    await mr.record_reject("a")
    snap = await mr.snapshot(["a"])
    assert {"models", "groups", "params"} <= snap.keys()
    assert snap["models"][0]["model"] == "a"
    assert snap["models"][0]["capacity_group"] == "g"
    assert snap["groups"][0]["capacity_group"] == "g"
    assert snap["groups"][0]["frozen"] is True
