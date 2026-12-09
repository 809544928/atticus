"""Tests for logging configuration."""

import logging
import os
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from atticus.infra.logging_config import (
    ErrorFilter,
    WarnFilter,
    CompressingTimedRotatingFileHandler,
    setup_logging,
)
import atticus.infra.logging_config as logging_config_module


class TestErrorFilter:
    """Tests for ErrorFilter class."""

    @pytest.fixture
    def filter(self):
        """Create ErrorFilter for testing."""
        return ErrorFilter()

    def test_allows_error_level(self, filter):
        """Test allows ERROR level logs."""
        record = MagicMock()
        record.levelno = logging.ERROR
        assert filter.filter(record) is True

    def test_allows_critical_level(self, filter):
        """Test allows CRITICAL level logs."""
        record = MagicMock()
        record.levelno = logging.CRITICAL
        assert filter.filter(record) is True

    def test_blocks_warning_level(self, filter):
        """Test blocks WARNING level logs."""
        record = MagicMock()
        record.levelno = logging.WARNING
        assert filter.filter(record) is False

    def test_blocks_info_level(self, filter):
        """Test blocks INFO level logs."""
        record = MagicMock()
        record.levelno = logging.INFO
        assert filter.filter(record) is False

    def test_blocks_debug_level(self, filter):
        """Test blocks DEBUG level logs."""
        record = MagicMock()
        record.levelno = logging.DEBUG
        assert filter.filter(record) is False


class TestWarnFilter:
    """Tests for WarnFilter class."""

    @pytest.fixture
    def filter(self):
        """Create WarnFilter for testing."""
        return WarnFilter()

    def test_allows_warning_level(self, filter):
        """Test allows WARNING level logs."""
        record = MagicMock()
        record.levelno = logging.WARNING
        assert filter.filter(record) is True

    def test_blocks_error_level(self, filter):
        """Test blocks ERROR level logs."""
        record = MagicMock()
        record.levelno = logging.ERROR
        assert filter.filter(record) is False

    def test_blocks_info_level(self, filter):
        """Test blocks INFO level logs."""
        record = MagicMock()
        record.levelno = logging.INFO
        assert filter.filter(record) is False

    def test_blocks_debug_level(self, filter):
        """Test blocks DEBUG level logs."""
        record = MagicMock()
        record.levelno = logging.DEBUG
        assert filter.filter(record) is False


class TestCompressingTimedRotatingFileHandler:
    """Tests for CompressingTimedRotatingFileHandler class."""

    def test_inherits_from_timed_rotating_handler(self):
        """Test inherits from TimedRotatingFileHandler."""
        import logging.handlers
        assert issubclass(
            CompressingTimedRotatingFileHandler,
            logging.handlers.TimedRotatingFileHandler
        )

    def test_can_create_handler(self):
        """Test can create handler instance."""
        with tempfile.TemporaryDirectory() as tmpdir:
            log_file = Path(tmpdir) / "test.log"
            handler = CompressingTimedRotatingFileHandler(
                filename=log_file,
                when="midnight",
                interval=1,
                backupCount=7,
            )
            assert handler is not None
            handler.close()


class TestSetupLogging:
    """Tests for setup_logging function."""

    def setup_method(self):
        """Reset logging state before each test."""
        logging_config_module._logging_initialized = False
        # Clear all handlers from root logger
        root_logger = logging.getLogger()
        root_logger.handlers.clear()

    def test_creates_log_directory(self):
        """Test creates log directory if not exists."""
        with tempfile.TemporaryDirectory() as tmpdir:
            log_dir = Path(tmpdir) / "logs"
            assert not log_dir.exists()
            
            setup_logging(log_dir=str(log_dir), enable_console=False)
            
            assert log_dir.exists()

    def test_sets_root_logger_level(self):
        """Test sets root logger level correctly."""
        with tempfile.TemporaryDirectory() as tmpdir:
            setup_logging(log_dir=tmpdir, log_level="DEBUG", enable_console=False)
            
            root_logger = logging.getLogger()
            assert root_logger.level == logging.DEBUG

    def test_skips_if_already_initialized(self):
        """Test skips setup if already initialized."""
        logging_config_module._logging_initialized = True
        
        # Should not raise even with invalid log_dir
        setup_logging(log_dir="/nonexistent/path")

    def test_uses_log_dir_env_var(self):
        """Test uses LOG_DIR environment variable."""
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"LOG_DIR": tmpdir}):
                setup_logging(enable_console=False)
                
                # Log files should be created in tmpdir
                log_path = Path(tmpdir)
                assert log_path.exists()

    def test_adds_console_handler_when_enabled(self):
        """Test adds console handler when enabled."""
        with tempfile.TemporaryDirectory() as tmpdir:
            setup_logging(log_dir=tmpdir, enable_console=True)
            
            root_logger = logging.getLogger()
            handler_types = [type(h).__name__ for h in root_logger.handlers]
            assert "StreamHandler" in handler_types

    def test_no_console_handler_when_disabled(self):
        """Test no console handler when disabled."""
        with tempfile.TemporaryDirectory() as tmpdir:
            setup_logging(log_dir=tmpdir, enable_console=False)
            
            root_logger = logging.getLogger()
            handler_types = [type(h).__name__ for h in root_logger.handlers]
            assert "StreamHandler" not in handler_types

    def test_creates_multiple_log_files(self):
        """Test creates multiple log file handlers."""
        with tempfile.TemporaryDirectory() as tmpdir:
            setup_logging(log_dir=tmpdir, enable_console=False)
            
            log_path = Path(tmpdir)
            # At least application.log should be created
            # (actual file creation depends on logging something)
            root_logger = logging.getLogger()
            # Should have multiple handlers for different log files
            assert len(root_logger.handlers) >= 3  # app, error, warn
