# Implementation Plan: Native Ticket Handling API

**Status: COMPLETED** (2026-04-01)

## 1. Overview

Build ticket management APIs in atticus that proxy write operations to yqg_alert's Rhino backend. This enables atticus to provide a unified API surface for ticket lifecycle management while keeping yqg_alert as the single source of truth.

### Goals
- Proxy ticket write operations (process, resolve, handsOff) to yqg_alert
- Extract dedicated `AlertApiClient` with connection pooling and retry
- Maintain consistency with existing alert-analysis API patterns

### Non-Goals
- Creating a separate ticket storage in atticus (MongoDB)
- Replacing yqg_alert's ticket management system
- Supporting risk assessment tickets (only alert tickets for now)

---

## 2. Design Decisions

### Decision 1: Proxy vs Native Storage

**Choice: Proxy to yqg_alert**
- Keeps single source of truth in yqg_alert
- Avoids data sync complexity
- yqg_alert already handles permissions, audit logs, TAPD integration

### Decision 2: Dedicated HTTP Client

**Choice: Extract AlertApiClient** (following PhabricatorClient pattern)
- Connection pooling via shared `httpx.AsyncClient`
- Retry with exponential backoff for transient failures
- TTL-based caching for groups and employees (5 min)
- Singleton factory pattern

### Decision 3: Cookie Authentication

**Choice: Cookie passthrough**
- Consistent with existing endpoints
- Respects user permissions in yqg_alert
- Supports `X-Prod-Admin-Cookie` header for test environments

---

## 3. Architecture

### Final Module Structure

```
src/atticus/
├── tools/
│   └── alert_api/
│       ├── __init__.py          # Exports AlertApiClient, get_alert_client
│       ├── client.py            # AlertApiClient class (NEW)
│       └── tools.py             # LangChain tools
├── services/
│   └── alert_analysis_service.py  # Thin wrapper using AlertApiClient
├── api/
│   └── alert_analysis/
│       └── routes.py            # FastAPI endpoints
└── models/
    └── alert_analysis_schemas.py  # Request/Response schemas
```

### Data Flow

```
Frontend
    │
    ▼
FastAPI Routes (routes.py)
    │
    ▼
Service Layer (alert_analysis_service.py)
    │
    ▼
AlertApiClient (client.py)  ←── Connection pooling, retry, caching
    │
    ▼
yqg_alert (Rhino)
```

---

## 4. Implementation Summary

### Phase 1: API Endpoints (Initial)

Added 3 new endpoints and schemas:

| Endpoint | Description |
|----------|-------------|
| `POST /ticket/process` | Update ticket with report/tags/status |
| `POST /ticket/resolve` | Resolve ticket(s) |
| `POST /ticket/hands-off` | Transfer ownership |

### Phase 2: AlertApiClient Extraction (Refactor)

Extracted all HTTP calls into dedicated client class:

**AlertApiClient Features:**
- Shared `httpx.AsyncClient` with connection limits (10 max, 5 keepalive)
- `@with_retry` decorator for transient failures (2 retries, exponential backoff)
- TTL caching for `list_groups()` and `list_employees()` (5 min)
- `get_alert_client()` singleton factory

**Methods:**
| Method | Description |
|--------|-------------|
| `list_groups()` | Get alert groups (cached) |
| `list_employees()` | Get employee list (cached) |
| `query_tickets()` | Query tickets with filters |
| `get_alert_config()` | Get alert rule config |
| `process_ticket()` | Update ticket |
| `resolve_tickets()` | Resolve tickets |
| `hands_off_ticket()` | Transfer ownership |

---

## 5. Files Changed

| File | Change | Lines |
|------|--------|-------|
| `src/atticus/tools/alert_api/client.py` | **Created** | ~380 |
| `src/atticus/tools/alert_api/__init__.py` | Updated exports | +5 |
| `src/atticus/models/alert_analysis_schemas.py` | Added 5 models | +45 |
| `src/atticus/services/alert_analysis_service.py` | Refactored to use client | ~320 |
| `src/atticus/api/alert_analysis/routes.py` | Added 3 endpoints | +110 |
| `CLAUDE.md` | Added HTTP client guidelines | +35 |

---

## 6. API Reference

### New Endpoints

| Method | Path | Description |
|--------|------|-------------|
| POST | `/atticus/alert-analysis/ticket/process` | Update ticket with report |
| POST | `/atticus/alert-analysis/ticket/resolve` | Resolve ticket(s) |
| POST | `/atticus/alert-analysis/ticket/hands-off` | Transfer ownership |

### Request/Response Schemas

```python
# Requests
ProcessTicketRequest(ticketId, ticketStatus?, tags, reason, processing, ...)
ResolveTicketRequest(ticketIds)
HandsOffTicketRequest(ticketId, newOwner)

# Response
TicketOperationResponse(status, body: TicketOperationBody)
TicketOperationBody(ticketId, success, message)
```

---

## 7. Verification

### Tests
```
991 passed, 2 warnings in 17.48s
```

### Import Check
```python
from atticus.tools.alert_api.client import AlertApiClient, get_alert_client
from atticus.services.alert_analysis_service import process_ticket, resolve_tickets, hands_off_ticket
# All imports successful
```

---

## 8. Lessons Learned

**Added to CLAUDE.md:**

> Before implementing HTTP calls to external services, check if a preset client 
> exists or should be created. Follow the `PhabricatorClient` / `AlertApiClient` pattern.

**Criteria for dedicated client:**
- 3+ functions calling the same external API
- Need retry logic for transient failures
- Data suitable for caching
