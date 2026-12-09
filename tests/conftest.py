"""Pytest configuration and shared fixtures."""

import asyncio
from datetime import datetime, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.fixture
def mock_runtime():
    """Create a mock ToolRuntime for testing tools that require runtime context."""
    runtime = MagicMock()
    runtime.config = {
        "configurable": {
            "atticus_context": {
                "trace_id": "test-trace-123",
                "session_id": "test-session-456",
                "agent_name": "test-app",
            }
        }
    }
    return runtime


@pytest.fixture
def mock_runtime_no_context():
    """Create a mock ToolRuntime without atticus_context."""
    runtime = MagicMock()
    runtime.config = {}
    return runtime


@pytest.fixture
def fixed_now():
    """Return a fixed datetime for reproducible time-related tests."""
    return datetime(2026, 1, 28, 14, 30, 0, tzinfo=timezone.utc)


@pytest.fixture
def fixed_now_ms(fixed_now):
    """Return fixed now as epoch milliseconds."""
    return int(fixed_now.timestamp() * 1000)


@pytest.fixture
def mock_http_client():
    """Create a mock HTTP client for testing API integrations."""
    client = AsyncMock()
    client.post_json = AsyncMock()
    client.get = AsyncMock()
    return client


@pytest.fixture
def sample_apm_response():
    """Sample APM API response for testing."""
    return {
        "body": [
            {"type": "request", "value": "1000"},
            {"type": "qps", "value": "10.5"},
            {"type": "latency", "value": "50ms"},
            {"type": "err", "value": "0.5%"},
            {"type": "logErr", "value": "5"},
            {"type": "gc", "value": "10"},
            {"type": "cpu", "value": "25%"},
            {"type": "mem", "value": "60%"},
        ]
    }


@pytest.fixture
def sample_feishu_blocks():
    """Sample Feishu document blocks for testing."""
    return [
        {
            "block_id": "block1",
            "block_type": 2,  # Text
            "text": {
                "elements": [
                    {"text_run": {"content": "Hello World"}}
                ]
            }
        },
        {
            "block_id": "block2",
            "block_type": 3,  # Heading1
            "heading1": {
                "elements": [
                    {"text_run": {"content": "Test Heading"}}
                ]
            }
        },
        {
            "block_id": "block3",
            "block_type": 12,  # Bullet
            "bullet": {
                "elements": [
                    {"text_run": {"content": "Bullet item"}}
                ]
            }
        },
    ]
