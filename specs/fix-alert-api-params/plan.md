# Implementation Plan: Fix Alert API Params

## 1. Overview

Update `AlertApiClient` to align with the latest yqg_alert backend API parameters.

### Goals
- Add missing params to `process_ticket` method
- Fix type hints for ticket ID params (str → int)
- Update docstrings to reflect new response fields

### Non-Goals
- Not adding new API methods
- Not changing existing behavior

---

## 2. Current State Analysis

### Discrepancies Found

**process_ticket**: Missing 9 params that Java `ProcessTicketRequest` supports.

**Type issues**: `ticket_id` uses `str` but Java expects `Long`.

---

## 3. Agent Execution Graph

```
┌─────────────────────────────────────────────────────────────┐
│                   AWU-0: Fix process_ticket                 │
│         (Add missing params, fix types)                     │
└─────────────────────────────────┬───────────────────────────┘
                                  │
                    ┌─────────────┼─────────────┐
                    │             │             │
                    ▼             ▼             ▼
        ┌───────────────┐ ┌───────────────┐ ┌───────────────┐
        │  AWU-1: Fix   │ │  AWU-2: Fix   │ │  AWU-3: Update│
        │ resolve_tix   │ │ hands_off_tix │ │ docstrings    │
        │               │ │               │ │               │
        │ ⏱ Parallel    │ │ ⏱ Parallel    │ │ ⏱ Parallel    │
        └───────────────┘ └───────────────┘ └───────────────┘
```

### Execution Waves

| Wave | AWUs (Parallel) | Depends On | Estimated Complexity |
|------|-----------------|------------|---------------------|
| 1    | AWU-0           | —          | Medium              |
| 2    | AWU-1, AWU-2, AWU-3 | AWU-0  | Low each            |

---

## 4. Agent Work Units

### AWU-0: Fix process_ticket Method

**Purpose**: Add missing params to process_ticket

**Depends On**: None

**Context Files**:
- `src/atticus/tools/alert_api/client.py` (lines 453-500)
- Java: `ProcessTicketRequest.java`

**Tasks**:

#### Task 0.1: Update process_ticket signature and body
**File:** `src/atticus/tools/alert_api/client.py`

Update the method signature to include all params:

```python
async def process_ticket(
    self,
    ticket_id: int,  # Changed from str to int
    cookie: Optional[str] = None,
    ticket_status: Optional[str] = None,
    tags: Optional[list[str]] = None,
    reason: str = "",
    processing: str = "",
    desc: str = "",
    reach: str = "",
    handler: Optional[list[str]] = None,
    future_plans: str = "",
    responsible_user: Optional[list[str]] = None,
    enable_notify: bool = False,
    # New params
    relation_ticket_id: Optional[int] = None,
    create_bug: bool = False,
    tapd_bug_title: str = "",
    overwrite_bug: bool = False,
    bug_tapd: Optional[dict[str, Any]] = None,  # {id, workspaceId, url}
    story_tapds: Optional[list[dict[str, Any]]] = None,
    atticus_agent_name: Optional[str] = None,
    atticus_report_version: Optional[int] = None,
    atticus_trace_id: Optional[str] = None,
) -> tuple[bool, str]:
```

Update the body construction:

```python
body: dict[str, Any] = {
    "ticketIds": [ticket_id],
    "tags": tags or [],
    "reason": reason,
    "processing": processing,
    "desc": desc,
    "reach": reach,
    "handler": handler or [],
    "futurePlans": future_plans,
    "responsibleUser": responsible_user or [],
    "enableNotify": enable_notify,
}
if ticket_status:
    body["ticketStatus"] = ticket_status
if relation_ticket_id is not None:
    body["relationTicketId"] = relation_ticket_id
if create_bug:
    body["createBug"] = create_bug
if tapd_bug_title:
    body["tapdBugTitle"] = tapd_bug_title
if overwrite_bug:
    body["overwriteBug"] = overwrite_bug
if bug_tapd:
    body["bugTapd"] = bug_tapd
if story_tapds:
    body["storyTapds"] = story_tapds
if atticus_agent_name:
    body["atticusAgentName"] = atticus_agent_name
if atticus_report_version is not None:
    body["atticusReportVersion"] = atticus_report_version
if atticus_trace_id:
    body["atticusTraceId"] = atticus_trace_id
```

**Verification**:
- [ ] All 9 new params added
- [ ] ticket_id type changed to int

---

### AWU-1: Fix resolve_tickets Type

**Purpose**: Fix ticket_ids type from list[str] to list[int]

**Depends On**: AWU-0

**Context Files**:
- `src/atticus/tools/alert_api/client.py` (lines 502-525)

**Tasks**:

#### Task 1.1: Update resolve_tickets signature
**File:** `src/atticus/tools/alert_api/client.py`

```python
async def resolve_tickets(
    self,
    ticket_ids: list[int],  # Changed from list[str]
    cookie: Optional[str] = None,
) -> tuple[bool, str]:
```

**Verification**:
- [ ] Type annotation updated

---

### AWU-2: Fix hands_off_ticket Type

**Purpose**: Fix ticket_id type from str to int

**Depends On**: AWU-0

**Context Files**:
- `src/atticus/tools/alert_api/client.py` (lines 527-554)

**Tasks**:

#### Task 2.1: Update hands_off_ticket signature
**File:** `src/atticus/tools/alert_api/client.py`

```python
async def hands_off_ticket(
    self,
    ticket_id: int,  # Changed from str
    new_owner: str,
    cookie: Optional[str] = None,
) -> tuple[bool, str]:
```

**Verification**:
- [ ] Type annotation updated

---

### AWU-3: Update Docstrings

**Purpose**: Update docstrings to reflect new response fields

**Depends On**: AWU-0

**Context Files**:
- `src/atticus/tools/alert_api/client.py` (lines 338-372)

**Tasks**:

#### Task 3.1: Update get_ticket_detail docstring
**File:** `src/atticus/tools/alert_api/client.py`

Add atticus fields to the docstring:

```python
"""Get ticket detail by ID.

Args:
    ticket_id: The ticket ID to query

Returns:
    Full ticket detail dict or None if not found.
    Contains: ticketId, startTime, endTime, activeTimes, groupKey,
    configName, ticketProcessStatus, ticketStatus, tags, showTags,
    reason, processing, desc, reach, handler, responsibleUser,
    futurePlans, alertEventList, fileUrlMap, tapdGroupId,
    linkStoryList, linkBug, groupId, relationTicketId,
    atticusAgentName, atticusReportVersion, atticusTraceId
"""
```

**Verification**:
- [ ] Docstring includes all 3 new atticus fields

---

## 5. File Changes Summary

| File | AWU | Change Type | Description |
|------|-----|-------------|-------------|
| `src/atticus/tools/alert_api/client.py` | 0 | Modify | Add 9 params to process_ticket |
| `src/atticus/tools/alert_api/client.py` | 1 | Modify | Fix resolve_tickets type |
| `src/atticus/tools/alert_api/client.py` | 2 | Modify | Fix hands_off_ticket type |
| `src/atticus/tools/alert_api/client.py` | 3 | Modify | Update get_ticket_detail docstring |

---

## 6. Verification Checklist

### Final Verification
- [ ] `ruff check src/atticus/tools/alert_api/client.py` passes
- [ ] `ruff format src/atticus/tools/alert_api/client.py` passes
- [ ] All type hints match Java types
- [ ] All process_ticket params match ProcessTicketRequest.java
