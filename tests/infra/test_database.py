"""Tests for database module."""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from atticus.infra.database import (
    ExecutionReportStore,
    get_mongo_client,
    get_mongo_database,
    check_mongodb_connection,
)


class TestGetMongoClient:
    """Tests for get_mongo_client function."""

    def test_returns_none_when_url_not_configured(self):
        """Test returns None when MongoDB URL is not configured."""
        mock_settings = MagicMock()
        mock_settings.mongodb_url = None

        import atticus.infra.database as db
        db.reset_thread_mongo()

        with patch.object(db, "dynamic_settings", mock_settings):
            result = get_mongo_client()
            assert result is None

    def test_creates_client_when_url_configured(self):
        """Test creates client when URL is configured."""
        mock_settings = MagicMock()
        mock_settings.mongodb_url = "mongodb://localhost:27017"

        import atticus.infra.database as db
        db.reset_thread_mongo()

        with patch.object(db, "dynamic_settings", mock_settings):
            with patch("atticus.infra.database.AsyncIOMotorClient") as mock_client_class:
                mock_client = MagicMock()
                mock_client_class.return_value = mock_client

                result = get_mongo_client()
                assert result is not None
                mock_client_class.assert_called_once()

        db.reset_thread_mongo()

    def test_returns_cached_client(self):
        """Test returns cached client on subsequent calls."""
        mock_settings = MagicMock()
        mock_settings.mongodb_url = "mongodb://localhost:27017"

        import atticus.infra.database as db
        db.reset_thread_mongo()

        with patch.object(db, "dynamic_settings", mock_settings):
            with patch("atticus.infra.database.AsyncIOMotorClient") as mock_client_class:
                mock_client = MagicMock()
                mock_client_class.return_value = mock_client

                # First call creates client
                result1 = get_mongo_client()
                # Second call returns cached client
                result2 = get_mongo_client()

                assert result1 is result2
                mock_client_class.assert_called_once()

        db.reset_thread_mongo()


class TestGetMongoDatabase:
    """Tests for get_mongo_database function."""

    def test_returns_none_when_client_not_available(self):
        """Test returns None when client is not available."""
        import atticus.infra.database as db
        db.reset_thread_mongo()

        with patch("atticus.infra.database.get_mongo_client", return_value=None):
            result = get_mongo_database()
            assert result is None

    def test_returns_database_when_client_available(self):
        """Test returns database when client is available."""
        mock_settings = MagicMock()
        mock_settings.mongodb_database = "test_db"

        mock_db = MagicMock()
        mock_client = MagicMock()
        mock_client.__getitem__.return_value = mock_db

        import atticus.infra.database as db
        db.reset_thread_mongo()

        with patch.object(db, "dynamic_settings", mock_settings):
            with patch("atticus.infra.database.get_mongo_client", return_value=mock_client):
                result = get_mongo_database()
                assert result is mock_db
                mock_client.__getitem__.assert_called_with("test_db")

        db.reset_thread_mongo()


class TestCheckMongoDBConnection:
    """Tests for check_mongodb_connection function."""

    @pytest.mark.asyncio
    async def test_returns_false_when_no_client(self):
        """Test returns False when no client available."""
        with patch("atticus.infra.database.get_mongo_client", return_value=None):
            result = await check_mongodb_connection()
            assert result is False

    @pytest.mark.asyncio
    async def test_returns_true_when_ping_succeeds(self):
        """Test returns True when ping succeeds."""
        mock_client = MagicMock()
        mock_admin = MagicMock()
        mock_admin.command = AsyncMock(return_value={"ok": 1})
        mock_client.admin = mock_admin
        
        with patch("atticus.infra.database.get_mongo_client", return_value=mock_client):
            result = await check_mongodb_connection()
            assert result is True

    @pytest.mark.asyncio
    async def test_returns_false_on_connection_failure(self):
        """Test returns False on connection failure."""
        from pymongo.errors import ConnectionFailure
        
        mock_client = MagicMock()
        mock_admin = MagicMock()
        mock_admin.command = AsyncMock(side_effect=ConnectionFailure("Connection failed"))
        mock_client.admin = mock_admin
        
        with patch("atticus.infra.database.get_mongo_client", return_value=mock_client):
            result = await check_mongodb_connection()
            assert result is False


class TestExecutionReportStore:
    """Tests for ExecutionReportStore class."""

    def test_store_initialization(self):
        """Test store initialization."""
        with patch("atticus.infra.database.get_mongo_database", return_value=None):
            store = ExecutionReportStore()
            assert store.collection_name == "execution_reports"
            assert store.db is None


class TestRequestLogStore:
    """Tests for RequestLogStore class."""

    def test_store_initialization(self):
        """Test store initialization."""
        with patch("atticus.infra.database.get_mongo_database", return_value=None):
            from atticus.infra.database import RequestLogStore
            store = RequestLogStore()
            assert store.collection_name == "request_logs"
            assert store.db is None

    @pytest.mark.asyncio
    async def test_log_request_returns_empty_when_no_db(self):
        """Test log_request returns empty string when no database."""
        with patch("atticus.infra.database.get_mongo_database", return_value=None):
            from atticus.infra.database import RequestLogStore
            store = RequestLogStore()
            result = await store.log_request(
                trace_id="trace-123",
                query="test query",
            )
            assert result == ""

    @pytest.mark.asyncio
    async def test_update_answer_returns_false_when_no_db(self):
        """Test update_answer returns False when no database."""
        with patch("atticus.infra.database.get_mongo_database", return_value=None):
            from atticus.infra.database import RequestLogStore
            store = RequestLogStore()
            result = await store.update_answer(
                trace_id="trace-123",
                answer="test answer",
            )
            assert result is False


class TestExecutionReportStoreMethods:
    """Tests for ExecutionReportStore methods."""

    @pytest.mark.asyncio
    async def test_save_report_returns_empty_when_no_db(self):
        """Test save_report returns empty string when no database."""
        with patch("atticus.infra.database.get_mongo_database", return_value=None):
            store = ExecutionReportStore()
            result = await store.save_report(
                report_id="report-123",
                query="test query",
                report_content="# Report",
            )
            assert result == ""

    @pytest.mark.asyncio
    async def test_get_report_returns_none_when_no_db(self):
        """Test get_report returns None when no database."""
        with patch("atticus.infra.database.get_mongo_database", return_value=None):
            store = ExecutionReportStore()
            result = await store.get_report("report-123")
            assert result is None

    @pytest.mark.asyncio
    async def test_list_recent_reports_returns_empty_when_no_db(self):
        """Test list_recent_reports returns empty list when no database."""
        with patch("atticus.infra.database.get_mongo_database", return_value=None):
            store = ExecutionReportStore()
            result = await store.list_recent_reports()
            assert result == []


class TestExecutionReportStoreSaveReport:
    """Tests for ExecutionReportStore.save_report method."""

    @pytest.mark.asyncio
    async def test_save_report_success(self):
        """Test save_report success."""
        mock_result = MagicMock()
        mock_result.inserted_id = "inserted-123"
        
        mock_collection = MagicMock()
        mock_collection.insert_one = AsyncMock(return_value=mock_result)
        
        mock_db = MagicMock()
        mock_db.__getitem__ = MagicMock(return_value=mock_collection)
        
        with patch("atticus.infra.database.get_mongo_database", return_value=mock_db):
            store = ExecutionReportStore()
            store.db = mock_db
            
            result = await store.save_report(
                report_id="report-123",
                query="test query",
                report_content="# Report",
                metadata={"key": "value"},
            )
            
            assert result == "inserted-123"

    @pytest.mark.asyncio
    async def test_save_report_handles_exception(self):
        """Test save_report handles exception."""
        mock_collection = MagicMock()
        mock_collection.insert_one = AsyncMock(side_effect=Exception("Insert failed"))
        
        mock_db = MagicMock()
        mock_db.__getitem__ = MagicMock(return_value=mock_collection)
        
        with patch("atticus.infra.database.get_mongo_database", return_value=mock_db):
            store = ExecutionReportStore()
            store.db = mock_db
            
            result = await store.save_report(
                report_id="report-123",
                query="test query",
                report_content="# Report",
            )
            
            assert result == ""


class TestExecutionReportStoreGetReport:
    """Tests for ExecutionReportStore.get_report method."""

    @pytest.mark.asyncio
    async def test_get_report_success(self):
        """Test get_report success."""
        mock_collection = MagicMock()
        mock_collection.find_one = AsyncMock(return_value={
            "report_id": "report-123",
            "report_content": "# Report",
        })
        
        mock_db = MagicMock()
        mock_db.__getitem__ = MagicMock(return_value=mock_collection)
        
        with patch("atticus.infra.database.get_mongo_database", return_value=mock_db):
            store = ExecutionReportStore()
            store.db = mock_db
            
            result = await store.get_report("report-123")
            
            assert result is not None
            assert result["report_id"] == "report-123"

    @pytest.mark.asyncio
    async def test_get_report_handles_exception(self):
        """Test get_report handles exception."""
        mock_collection = MagicMock()
        mock_collection.find_one = AsyncMock(side_effect=Exception("Find failed"))
        
        mock_db = MagicMock()
        mock_db.__getitem__ = MagicMock(return_value=mock_collection)
        
        with patch("atticus.infra.database.get_mongo_database", return_value=mock_db):
            store = ExecutionReportStore()
            store.db = mock_db
            
            result = await store.get_report("report-123")
            
            assert result is None


class TestRequestLogStoreLogRequest:
    """Tests for RequestLogStore.log_request method."""

    @pytest.mark.asyncio
    async def test_log_request_success(self):
        """Test log_request success."""
        from atticus.infra.database import RequestLogStore
        
        mock_result = MagicMock()
        mock_result.inserted_id = "inserted-456"
        
        mock_collection = MagicMock()
        mock_collection.insert_one = AsyncMock(return_value=mock_result)
        
        mock_db = MagicMock()
        mock_db.__getitem__ = MagicMock(return_value=mock_collection)
        
        with patch("atticus.infra.database.get_mongo_database", return_value=mock_db):
            store = RequestLogStore()
            store.db = mock_db
            
            result = await store.log_request(
                trace_id="trace-123",
                query="Test query",
                agent_name="test-app",
                user_id="user-123",
            )
            
            assert result == "inserted-456"

    @pytest.mark.asyncio
    async def test_log_request_handles_exception(self):
        """Test log_request handles exception."""
        from atticus.infra.database import RequestLogStore
        
        mock_collection = MagicMock()
        mock_collection.insert_one = AsyncMock(side_effect=Exception("Insert failed"))
        
        mock_db = MagicMock()
        mock_db.__getitem__ = MagicMock(return_value=mock_collection)
        
        with patch("atticus.infra.database.get_mongo_database", return_value=mock_db):
            store = RequestLogStore()
            store.db = mock_db
            
            result = await store.log_request(
                trace_id="trace-123",
                query="Test query",
            )
            
            assert result == ""


class TestRequestLogStoreUpdateAnswer:
    """Tests for RequestLogStore.update_answer method."""

    @pytest.mark.asyncio
    async def test_update_answer_success(self):
        """Test update_answer success."""
        from atticus.infra.database import RequestLogStore
        
        mock_result = MagicMock()
        mock_result.matched_count = 1
        
        mock_collection = MagicMock()
        mock_collection.update_one = AsyncMock(return_value=mock_result)
        
        mock_db = MagicMock()
        mock_db.__getitem__ = MagicMock(return_value=mock_collection)
        
        with patch("atticus.infra.database.get_mongo_database", return_value=mock_db):
            store = RequestLogStore()
            store.db = mock_db
            
            result = await store.update_answer(
                trace_id="trace-123",
                answer="Test answer",
            )
            
            assert result is True

    @pytest.mark.asyncio
    async def test_update_answer_not_found(self):
        """Test update_answer when document not found."""
        from atticus.infra.database import RequestLogStore
        
        mock_result = MagicMock()
        mock_result.matched_count = 0
        
        mock_collection = MagicMock()
        mock_collection.update_one = AsyncMock(return_value=mock_result)
        
        mock_db = MagicMock()
        mock_db.__getitem__ = MagicMock(return_value=mock_collection)
        
        with patch("atticus.infra.database.get_mongo_database", return_value=mock_db):
            store = RequestLogStore()
            store.db = mock_db
            
            result = await store.update_answer(
                trace_id="trace-123",
                answer="Test answer",
            )
            
            assert result is False


class TestRequestLogStoreException:
    """Tests for RequestLogStore exception handling."""

    @pytest.mark.asyncio
    async def test_update_answer_handles_exception(self):
        """Test update_answer handles exception."""
        from atticus.infra.database import RequestLogStore
        
        mock_collection = MagicMock()
        mock_collection.update_one = AsyncMock(side_effect=Exception("Update failed"))
        
        mock_db = MagicMock()
        mock_db.__getitem__ = MagicMock(return_value=mock_collection)
        
        with patch("atticus.infra.database.get_mongo_database", return_value=mock_db):
            store = RequestLogStore()
            store.db = mock_db
            
            result = await store.update_answer(trace_id="trace-123", answer="test")
            
            assert result is False
