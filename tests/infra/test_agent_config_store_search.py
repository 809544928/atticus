"""Tests for AgentConfigStore search filter (multi-field $or)."""

import re

import pytest

from atticus.infra.agent_config_store import AgentConfigStore


class _FakeCursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, *_args, **_kwargs):
        return self

    def skip(self, _n):
        return self

    def limit(self, _n):
        return self

    async def to_list(self, length=None):
        return self._docs


class _FakeCollection:
    def __init__(self):
        self.last_filter = None

    def find(self, filt):
        self.last_filter = filt
        return _FakeCursor([])

    async def count_documents(self, filt):
        self.last_filter = filt
        return 0


class _FakeDB(dict):
    pass


def _new_store():
    coll = _FakeCollection()
    db = _FakeDB({"agent_config": coll})
    store = AgentConfigStore()
    store.db = db
    return store, coll


def _search_clause(filt):
    """Extract the $or search_clause from the composite {$and: [active, search]} filter."""
    assert "$and" in filt, f"expected $and-wrapped filter, got {filt}"
    for part in filt["$and"]:
        if "$or" in part:
            return part["$or"]
    raise AssertionError(f"no $or clause found in {filt}")


@pytest.mark.asyncio
async def test_search_covers_displayed_and_owner_fields():
    store, coll = _new_store()
    await store.list_configs(search="alice")
    or_clauses = _search_clause(coll.last_filter)
    fields = {list(c.keys())[0] for c in or_clauses}
    assert fields == {
        "agent_name",
        "description",
        "operators",
        "created_by",
        "updated_by",
        "tags",
        "business_line",
    }


@pytest.mark.asyncio
async def test_search_is_case_insensitive():
    store, coll = _new_store()
    await store.list_configs(search="RISK")
    or_clauses = _search_clause(coll.last_filter)
    for clause in or_clauses:
        (regex_spec,) = clause.values()
        assert regex_spec["$options"] == "i"
        assert regex_spec["$regex"] == "RISK"


@pytest.mark.asyncio
async def test_search_escapes_regex_metacharacters():
    store, coll = _new_store()
    await store.list_configs(search=".*")
    or_clauses = _search_clause(coll.last_filter)
    for clause in or_clauses:
        (regex_spec,) = clause.values()
        assert regex_spec["$regex"] == re.escape(".*")


@pytest.mark.asyncio
@pytest.mark.parametrize("empty", ["", "   ", None])
async def test_empty_search_shortcircuits(empty):
    store, coll = _new_store()
    await store.list_configs(search=empty)
    # No $and / $or wrapping when search is empty; only the base active filter.
    assert "$and" not in coll.last_filter
    assert "$or" not in coll.last_filter
    assert coll.last_filter.get("is_deleted") == {"$ne": True}


@pytest.mark.asyncio
async def test_count_configs_applies_same_search_filter():
    store, coll = _new_store()
    await store.count_configs(search="风控")
    or_clauses = _search_clause(coll.last_filter)
    fields = {list(c.keys())[0] for c in or_clauses}
    assert "business_line" in fields
    assert "tags" in fields


@pytest.mark.asyncio
async def test_search_combines_with_agent_type_filter():
    store, coll = _new_store()
    await store.list_configs(agent_type="custom", search="ops")
    # The composite filter should carry both agent_type and the $or clause.
    assert coll.last_filter["$and"][0]["agent_type"] == "custom"
    _search_clause(coll.last_filter)
