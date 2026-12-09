# Implementation Plan: Alert API Endpoints 扩展

## 1. Overview

为 `AlertApiClient` 添加三个新接口方法，支持工单详情查询、原因标签获取和文件上传功能。

### Goals
- 添加 `get_ticket_detail(ticket_id)` 方法获取工单详情
- 添加 `query_reason_tags(group_ids)` 方法获取原因标签列表
- 添加 `upload_oncall_file(file_bytes, filename)` 方法支持图片上传

### Non-Goals
- 不修改现有方法签名
- 不添加 LangChain tools 封装（后续需求）

---

## 2. Current State Analysis

### Existing Support
- `AlertApiClient` 已有完整的连接池、重试、缓存基础设施
- 现有 `_get` / `_post` 方法支持 JSON 请求
- 文件上传需要新的 multipart 请求方法

### 现有 Endpoints 常量
```python
ALERT_GROUP_QUERY_PATH = "/alert-admin/alertGroup/queryNameList"
ALERT_QUERY_PATH = "/alert-admin/v2/alert/query"
ALERT_CONFIG_PATH = "/alert-admin/alertConfig"
EMPLOYEE_INFO_LIST_PATH = "/alert-admin/employeeInfo/list"
TICKET_PROCESS_PATH = "/alert-admin/v2/ticket/process"
TICKET_RESOLVE_PATH = "/alert-admin/v2/ticket/resolve"
TICKET_HANDSOFF_PATH = "/alert-admin/v2/ticket/handsOff"
```

### 新增 Endpoints
```python
TICKET_DETAIL_PATH = "/alert-admin/v2/ticket/queryDetail"
REASON_TAGS_PATH = "/alert-admin/v2/template/queryReasonTags"
FILE_UPLOAD_PATH = "/alert-admin/file/uploadOnCallFile"
```

---

## 3. Design Decisions

### Decision 1: 文件上传实现方式

**Options:**
- Option A: 在 `_post` 方法中添加 multipart 支持
- Option B: 新增专用 `_post_multipart` 方法

**Choice: Option B** - 保持现有 `_post` 方法简洁，文件上传语义明确且需要不同的 Content-Type 处理

### Decision 2: 原因标签缓存策略

**Options:**
- Option A: 不缓存，每次实时查询
- Option B: 使用现有 TTL 缓存机制

**Choice: Option A** - 原因标签可能频繁更新，且调用频率不高，不需要缓存

### Decision 3: 工单详情返回类型

**Options:**
- Option A: 返回完整 response dict
- Option B: 返回扁平化的关键字段

**Choice: Option A** - 保持与后端响应结构一致，便于后续扩展

---

## 4. Architecture Design

### Module Structure
```
src/atticus/tools/alert_api/
├── __init__.py        # (不变)
├── client.py          # 新增 3 个方法 + 1 个辅助方法
└── tools.py           # (本次不变，后续可扩展)
```

### API 签名设计

```python
# 1. 工单详情
async def get_ticket_detail(
    self,
    ticket_id: int,
    cookie: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Get ticket detail by ID.
    
    Returns:
        Full ticket detail dict or None if not found
    """

# 2. 原因标签
async def query_reason_tags(
    self,
    group_ids: Optional[list[int]] = None,
    cookie: Optional[str] = None,
) -> list[str]:
    """Get reason tags for given groups.
    
    Args:
        group_ids: Group IDs to filter (optional, all groups if None)
    
    Returns:
        List of reason tag strings
    """

# 3. 文件上传
async def upload_oncall_file(
    self,
    file_bytes: bytes,
    filename: str,
    cookie: Optional[str] = None,
) -> tuple[str, str]:
    """Upload file for oncall ticket.
    
    Args:
        file_bytes: File content as bytes
        filename: Original filename (extension used for MIME type)
    
    Returns:
        Tuple of (storage_key, download_url)
    """
```

---

## 5. Agent Execution Graph

```
┌─────────────────────────────────────────────────────────────┐
│                   AWU-0: Endpoint Constants                 │
│            (添加 3 个 endpoint 路径常量)                      │
└─────────────────────────────┬───────────────────────────────┘
                              │
        ┌─────────────────────┼─────────────────────┐
        │                     │                     │
        ▼                     ▼                     ▼
┌───────────────┐   ┌───────────────┐   ┌───────────────┐
│  AWU-1: GET   │   │  AWU-2: GET   │   │  AWU-3: POST  │
│ ticket_detail │   │ reason_tags   │   │ upload_file   │
│               │   │               │   │               │
│ ⏱ Parallel    │   │ ⏱ Parallel    │   │ ⏱ Parallel    │
└───────┬───────┘   └───────┬───────┘   └───────┬───────┘
        │                   │                   │
        └───────────────────┼───────────────────┘
                            │
                            ▼
            ┌───────────────────────────────┐
            │    AWU-4: Docstring Update    │
            │   (更新模块顶部文档字符串)       │
            └───────────────────────────────┘
```

### Execution Waves

| Wave | AWUs (Parallel) | Depends On | Estimated Complexity |
|------|-----------------|------------|---------------------|
| 1    | AWU-0           | —          | Low                 |
| 2    | AWU-1, AWU-2, AWU-3 | AWU-0  | Low/Low/Medium      |
| 3    | AWU-4           | All above  | Low                 |

---

## 6. Agent Work Units

### AWU-0: Endpoint Constants

**Purpose**: 添加新接口的路径常量

**Depends On**: None

**Context Files**:
- `src/atticus/tools/alert_api/client.py` (lines 56-64)

**Produces**:
- 3 个新的 endpoint 常量

**Tasks**:

#### Task 0.1: Add Endpoint Constants
**File:** `src/atticus/tools/alert_api/client.py`

在现有 endpoint 常量后添加：
```python
# 在 TICKET_HANDSOFF_PATH 之后添加
TICKET_DETAIL_PATH = "/alert-admin/v2/ticket/queryDetail"
REASON_TAGS_PATH = "/alert-admin/v2/template/queryReasonTags"
FILE_UPLOAD_PATH = "/alert-admin/file/uploadOnCallFile"
```

**Verification**:
- [ ] 常量命名遵循现有风格 (全大写 + _PATH 后缀)
- [ ] 路径与 Java Controller 中的 @RequestMapping 一致

---

### AWU-1: get_ticket_detail Method

**Purpose**: 实现工单详情查询

**Depends On**: AWU-0

**Context Files**:
- `src/atticus/tools/alert_api/client.py` (全文)
- Java: `AlertV2Controller.java:345-349` (queryTicketDetail)
- Java: `TicketDetailResponse.java` (响应结构)

**Produces**:
- `get_ticket_detail` 方法

**Parallelizable With**: AWU-2, AWU-3

**Tasks**:

#### Task 1.1: Implement get_ticket_detail
**File:** `src/atticus/tools/alert_api/client.py`

在 `get_alert_config` 方法之后（约 line 322）添加：
```python
async def get_ticket_detail(
    self,
    ticket_id: int,
    cookie: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Get ticket detail by ID.

    Args:
        ticket_id: The ticket ID to query

    Returns:
        Full ticket detail dict or None if not found.
        Contains: ticketId, startTime, endTime, activeTimes, groupKey,
        configName, ticketProcessStatus, ticketStatus, tags, showTags,
        reason, processing, desc, reach, handler, responsibleUser,
        futurePlans, alertEventList, fileUrlMap, tapdGroupId,
        linkStoryList, linkBug, groupId, relationTicketId
    """
    url = f"{self.base_url}{TICKET_DETAIL_PATH}"
    params = {"ticketId": ticket_id}

    try:
        resp = await self._get(url, self._headers(cookie), params=params)
        resp.raise_for_status()
        data = resp.json()
    except TRANSIENT_EXCEPTIONS as e:
        raise AlertApiError(f"get_ticket_detail: connection failed - {e}") from e
    except httpx.HTTPStatusError as e:
        raise AlertApiError(f"get_ticket_detail: HTTP {e.response.status_code}") from e

    self._check_response(data, "get_ticket_detail")
    body_data = data.get("body")
    if not isinstance(body_data, dict):
        return None
    return body_data
```

**Verification**:
- [ ] 方法签名与设计一致
- [ ] 错误处理遵循现有模式
- [ ] 返回 body 内容或 None

---

### AWU-2: query_reason_tags Method

**Purpose**: 实现原因标签查询

**Depends On**: AWU-0

**Context Files**:
- `src/atticus/tools/alert_api/client.py` (全文)
- Java: `AlertTemplateController.java:114-119` (queryReasonTags)

**Produces**:
- `query_reason_tags` 方法

**Parallelizable With**: AWU-1, AWU-3

**Tasks**:

#### Task 2.1: Implement query_reason_tags
**File:** `src/atticus/tools/alert_api/client.py`

在 `get_ticket_detail` 方法之后添加：
```python
async def query_reason_tags(
    self,
    group_ids: Optional[list[int]] = None,
    cookie: Optional[str] = None,
) -> list[str]:
    """Get reason tags for ticket processing.

    Args:
        group_ids: Optional list of group IDs to filter tags.
                   If None, returns tags for all groups.

    Returns:
        List of reason tag strings
    """
    url = f"{self.base_url}{REASON_TAGS_PATH}"
    params: dict[str, Any] = {}
    if group_ids:
        params["groupIds"] = ",".join(str(gid) for gid in group_ids)

    try:
        resp = await self._get(url, self._headers(cookie), params=params)
        resp.raise_for_status()
        data = resp.json()
    except TRANSIENT_EXCEPTIONS as e:
        raise AlertApiError(f"query_reason_tags: connection failed - {e}") from e
    except httpx.HTTPStatusError as e:
        raise AlertApiError(f"query_reason_tags: HTTP {e.response.status_code}") from e

    self._check_response(data, "query_reason_tags")
    body_data = data.get("body")
    if not isinstance(body_data, (list, set)):
        return []
    return list(body_data)
```

**Verification**:
- [ ] group_ids 参数正确序列化为逗号分隔字符串
- [ ] 返回空列表而非 None（便于调用方处理）

---

### AWU-3: upload_oncall_file Method

**Purpose**: 实现文件上传（multipart/form-data）

**Depends On**: AWU-0

**Context Files**:
- `src/atticus/tools/alert_api/client.py` (全文)
- Java: `FileController.java:28-38` (uploadFile)

**Produces**:
- `_post_multipart` 辅助方法
- `upload_oncall_file` 方法

**Parallelizable With**: AWU-1, AWU-2

**Tasks**:

#### Task 3.1: Add _post_multipart Helper
**File:** `src/atticus/tools/alert_api/client.py`

在 `_post` 方法之后（约 line 126）添加：
```python
@with_retry(max_retries=2)
async def _post_multipart(
    self, url: str, headers: dict[str, str], files: dict[str, Any]
) -> httpx.Response:
    """POST multipart/form-data request with automatic retry."""
    # Remove Content-Type header - httpx sets it automatically for multipart
    headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}
    return await self._client.post(url, headers=headers, files=files)
```

#### Task 3.2: Implement upload_oncall_file
**File:** `src/atticus/tools/alert_api/client.py`

在 `query_reason_tags` 方法之后添加：
```python
async def upload_oncall_file(
    self,
    file_bytes: bytes,
    filename: str,
    cookie: Optional[str] = None,
) -> tuple[str, str]:
    """Upload file for oncall ticket (e.g., screenshot paste).

    Args:
        file_bytes: File content as bytes
        filename: Original filename (extension determines MIME type)

    Returns:
        Tuple of (storage_key, download_url)

    Raises:
        AlertApiError: If upload fails
    """
    import mimetypes

    url = f"{self.base_url}{FILE_UPLOAD_PATH}"
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    files = {"file": (filename, file_bytes, content_type)}

    try:
        resp = await self._post_multipart(url, self._headers(cookie), files=files)
        resp.raise_for_status()
        data = resp.json()
    except TRANSIENT_EXCEPTIONS as e:
        raise AlertApiError(f"upload_oncall_file: connection failed - {e}") from e
    except httpx.HTTPStatusError as e:
        raise AlertApiError(f"upload_oncall_file: HTTP {e.response.status_code}") from e

    self._check_response(data, "upload_oncall_file")
    body_data = data.get("body") or {}
    key = body_data.get("key", "")
    download_url = body_data.get("url", "")
    if not key or not download_url:
        raise AlertApiError("upload_oncall_file: missing key or url in response")
    return key, download_url
```

**Verification**:
- [ ] MIME type 自动推断正确
- [ ] multipart 请求 Content-Type 由 httpx 自动设置
- [ ] 返回 (key, url) 元组

---

### AWU-4: Update Module Docstring

**Purpose**: 更新模块顶部文档字符串，反映新增方法

**Depends On**: AWU-1, AWU-2, AWU-3

**Context Files**:
- `src/atticus/tools/alert_api/client.py` (lines 1-17)

**Produces**:
- 更新后的模块 docstring

**Tasks**:

#### Task 4.1: Update Module Docstring
**File:** `src/atticus/tools/alert_api/client.py`

更新模块顶部 docstring（lines 1-17）：
```python
"""Alert API client for yqg_alert (Rhino) backend.

Provides async methods for ticket and alert management:
- list_groups: Get alert groups
- list_employees: Get employee list for notifications
- query_tickets: Query tickets with filters
- get_ticket_detail: Get single ticket details
- get_alert_config: Get alert rule configuration
- query_reason_tags: Get reason tags for ticket processing
- process_ticket: Update ticket with report/tags/status
- resolve_tickets: Mark tickets as resolved
- hands_off_ticket: Transfer ticket ownership
- upload_oncall_file: Upload file for ticket (screenshot paste)

Optimizations:
- Connection pooling: shared httpx.AsyncClient per instance
- Retry with exponential backoff for transient failures
- TTL-based caching for groups and employees (rarely change)
"""
```

**Verification**:
- [ ] 所有公开方法都在 docstring 中列出
- [ ] 方法描述简洁准确

---

## 7. Parallel Execution Commands

```bash
# Wave 1: Sequential (constants)
Agent: "Execute AWU-0 from specs/alert-api-endpoints/plan.md"

# Wave 2: Parallel (3 methods)
Agent: "Execute AWU-1 from specs/alert-api-endpoints/plan.md"  # Agent 1
Agent: "Execute AWU-2 from specs/alert-api-endpoints/plan.md"  # Agent 2
Agent: "Execute AWU-3 from specs/alert-api-endpoints/plan.md"  # Agent 3

# Wave 3: Sequential (docstring)
Agent: "Execute AWU-4 from specs/alert-api-endpoints/plan.md"
```

---

## 8. File Changes Summary

| File | AWU | Change Type | Description |
|------|-----|-------------|-------------|
| `src/atticus/tools/alert_api/client.py` | 0 | Modify | 添加 3 个 endpoint 常量 |
| `src/atticus/tools/alert_api/client.py` | 1 | Modify | 添加 get_ticket_detail 方法 |
| `src/atticus/tools/alert_api/client.py` | 2 | Modify | 添加 query_reason_tags 方法 |
| `src/atticus/tools/alert_api/client.py` | 3 | Modify | 添加 _post_multipart + upload_oncall_file |
| `src/atticus/tools/alert_api/client.py` | 4 | Modify | 更新模块 docstring |

---

## 9. Migration & Backward Compatibility

- **完全向后兼容**: 只添加新方法，不修改现有接口
- **无数据库迁移**: 纯客户端代码
- **部署注意**: 确保 yqg_alert 后端已部署相应接口

---

## 10. Risks & Mitigation

| Risk | Impact | Mitigation |
|------|--------|------------|
| 文件上传超时 | Medium | httpx 默认 timeout 15s，大文件可能需要调整 |
| multipart 编码问题 | Low | 使用 httpx 原生支持，已验证格式 |
| 合并冲突 | Low | 所有 AWU 修改同一文件不同位置，按顺序合并 |

---

## 11. Verification Checklist

### AWU Completion Verification
- [ ] AWU-0: 常量添加完成，无语法错误
- [ ] AWU-1: get_ticket_detail 方法可调用
- [ ] AWU-2: query_reason_tags 方法可调用
- [ ] AWU-3: upload_oncall_file 方法可调用（需 mock 或 staging 环境测试）
- [ ] AWU-4: docstring 更新完成

### Final Verification
- [ ] `ruff check src/atticus/tools/alert_api/client.py` 无错误
- [ ] `ruff format src/atticus/tools/alert_api/client.py` 格式正确
- [ ] 所有新方法签名与设计一致
- [ ] 集成测试（需要后端环境）
