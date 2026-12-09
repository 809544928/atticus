"""Logging configuration for Atticus.

Mimics Java Logback structure:
- application.log - All logs
- error.log - ERROR level only
- warn.log - WARN level only
- metric_time.log - Performance metrics
- Console output (STDOUT)

All logs rotate daily with compression and retention policies.

Log format follows Java infra-basic-log-logback convention:
  %d [%thread] ${HOSTNAME} %level %c{25} trace_id=%X{trace_id:-}
  pod_name=%pod_name service_name=%service_name deploy_stage=%deploy_stage %msg%n
"""

import contextvars
import gzip
import logging
import logging.handlers
import os
import shutil
import socket
from pathlib import Path
from typing import Optional

# Global flag to ensure logging is only initialized once
_logging_initialized = False

# trace_id context variable (similar to Java MDC)
trace_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("trace_id", default="")


# =============================================================================
# Environment Context (mirrors Java BuiltInEnvContext)
# =============================================================================


def get_pod_name() -> str:
    """Get pod name from environment (K8s sets HOSTNAME to pod name)."""
    return os.environ.get("HOSTNAME", os.environ.get("POD_NAME", socket.gethostname()))


def get_service_name() -> str:
    """Get service name from environment."""
    return os.environ.get("SERVICE_NAME", os.environ.get("APP_NAME", "cn-infra-atticus"))


def get_deploy_stage() -> str:
    """Get deploy stage from environment (Normal, Blue, Green, etc.)."""
    return os.environ.get("DEPLOY_STAGE", "Normal")


def set_trace_id(trace_id: str) -> contextvars.Token[str]:
    """Set trace_id for current context (similar to Java MDC.put)."""
    return trace_id_var.set(trace_id)


def get_trace_id() -> str:
    """Get trace_id from current context."""
    return trace_id_var.get()


def clear_trace_id(token: Optional[contextvars.Token[str]] = None) -> None:
    """Clear trace_id from current context."""
    if token:
        trace_id_var.reset(token)
    else:
        trace_id_var.set("")


class TraceIdFilter(logging.Filter):
    """Filter that injects trace_id into log records (similar to Java MDC)."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.trace_id = trace_id_var.get() or "-"
        record.pod_name = get_pod_name()
        record.service_name = get_service_name()
        record.deploy_stage = get_deploy_stage()
        return True


class CompressingTimedRotatingFileHandler(logging.handlers.TimedRotatingFileHandler):
    """TimedRotatingFileHandler with automatic gzip compression.

    Mimics Logback's behavior: compress old log files to .gz format.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def doRollover(self):
        """Override to compress the rolled-over file."""
        super().doRollover()

        # Find the rolled-over file (TimedRotatingFileHandler adds a suffix)
        # The rolled file will be at self.baseFilename + suffix
        # We need to compress it

        # Get the list of log files in the directory
        log_dir = os.path.dirname(self.baseFilename)
        base_name = os.path.basename(self.baseFilename)

        # Find files that match our pattern and are not compressed
        for filename in os.listdir(log_dir):
            if filename.startswith(base_name.replace(".log", "-log-")) and not filename.endswith(
                ".gz"
            ):
                file_path = os.path.join(log_dir, filename)

                # Compress the file
                try:
                    with open(file_path, "rb") as f_in:
                        with gzip.open(f"{file_path}.gz", "wb") as f_out:
                            shutil.copyfileobj(f_in, f_out)

                    # Remove the original uncompressed file
                    os.remove(file_path)
                    logging.debug(f"Compressed log file: {file_path} -> {file_path}.gz")
                except Exception as e:
                    logging.error(f"Failed to compress log file {file_path}: {e}")


class ErrorFilter(logging.Filter):
    """Filter that only allows ERROR level logs."""

    def filter(self, record):
        return record.levelno >= logging.ERROR


class WarnFilter(logging.Filter):
    """Filter that only allows WARN level logs."""

    def filter(self, record):
        return record.levelno == logging.WARN


def setup_logging(
    log_dir: Optional[str] = None,
    log_level: str = "INFO",
    enable_console: bool = True,
) -> None:
    """Setup logging configuration.

    Creates multiple log files similar to Java Logback:
    - application.log - All logs (INFO+)
    - error.log - ERROR level only
    - warn.log - WARN level only
    - metric_time.log - Performance metrics

    All files rotate daily and compress to .gz format.

    Args:
        log_dir: Log directory (default: ./logs)
        log_level: Root log level (default: INFO)
        enable_console: Whether to enable console output (default: True)
    """
    global _logging_initialized

    # Skip if already initialized (prevent duplicate initialization in uvicorn reload mode)
    if _logging_initialized:
        return

    _logging_initialized = True

    # Determine log directory
    if log_dir is None:
        log_dir = os.environ.get("LOG_DIR", "./logs")

    # Create log directory if it doesn't exist
    log_path = Path(log_dir)
    log_path.mkdir(parents=True, exist_ok=True)

    # Log format pattern (matches Java infra-basic-log-logback PATTERN)
    # Java: %d [%thread] ${HOSTNAME} %level %c{25} trace_id=%X{trace_id:-}
    #       pod_name=%pod_name service_name=%service_name deploy_stage=%deploy_stage %msg%n
    log_format = (
        "%(asctime)s,%(msecs)03d [%(threadName)s] %(pod_name)s %(levelname)s %(name)s "
        "trace_id=%(trace_id)s pod_name=%(pod_name)s service_name=%(service_name)s "
        "deploy_stage=%(deploy_stage)s %(message)s"
    )
    date_format = "%Y-%m-%d %H:%M:%S"
    formatter = logging.Formatter(log_format, datefmt=date_format)

    # Create the filter that injects context fields
    trace_filter = TraceIdFilter()

    # Get root logger
    root_logger = logging.getLogger()
    root_logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))

    # Clear existing handlers
    root_logger.handlers.clear()

    # =========================================================================
    # 1. STDOUT Appender (Console)
    # =========================================================================
    if enable_console:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        console_handler.addFilter(trace_filter)
        console_handler.setLevel(logging.INFO)
        root_logger.addHandler(console_handler)

    # =========================================================================
    # 2. APPLICATION_FILE Appender (all logs)
    # =========================================================================
    application_handler = CompressingTimedRotatingFileHandler(
        filename=log_path / "application.log",
        when="midnight",
        interval=1,
        backupCount=90,  # Keep 90 days
        encoding="utf-8",
    )
    application_handler.suffix = "%Y-%m-%d"  # Date suffix
    application_handler.setFormatter(formatter)
    application_handler.addFilter(trace_filter)
    application_handler.setLevel(logging.INFO)
    root_logger.addHandler(application_handler)

    # =========================================================================
    # 3. ERROR_FILE Appender (ERROR level only)
    # =========================================================================
    error_handler = CompressingTimedRotatingFileHandler(
        filename=log_path / "error.log",
        when="midnight",
        interval=1,
        backupCount=90,  # Keep 90 days
        encoding="utf-8",
    )
    error_handler.suffix = "%Y-%m-%d"
    error_handler.setFormatter(formatter)
    error_handler.addFilter(trace_filter)
    error_handler.addFilter(ErrorFilter())
    error_handler.setLevel(logging.ERROR)
    root_logger.addHandler(error_handler)

    # =========================================================================
    # 4. WARN_FILE Appender (WARN level only)
    # =========================================================================
    warn_handler = CompressingTimedRotatingFileHandler(
        filename=log_path / "warn.log",
        when="midnight",
        interval=1,
        backupCount=90,  # Keep 90 days
        encoding="utf-8",
    )
    warn_handler.suffix = "%Y-%m-%d"
    warn_handler.setFormatter(formatter)
    warn_handler.addFilter(trace_filter)
    warn_handler.addFilter(WarnFilter())
    warn_handler.setLevel(logging.WARN)
    root_logger.addHandler(warn_handler)

    # =========================================================================
    # 5. METRIC_TIME_FILE Appender (performance metrics)
    # =========================================================================
    # Create a separate logger for metrics
    metric_logger = logging.getLogger("metric_time")
    metric_logger.setLevel(logging.INFO)
    metric_logger.propagate = False  # Don't propagate to root logger

    metric_handler = CompressingTimedRotatingFileHandler(
        filename=log_path / "metric_time.log",
        when="midnight",
        interval=1,
        backupCount=30,  # Keep 30 days
        encoding="utf-8",
    )
    metric_handler.suffix = "%Y-%m-%d"
    metric_handler.setFormatter(formatter)
    metric_handler.addFilter(trace_filter)
    metric_logger.addHandler(metric_handler)

    # =========================================================================
    # 6. Configure Uvicorn loggers to use our format
    # =========================================================================
    # Uvicorn uses these loggers:
    # - uvicorn: main logger
    # - uvicorn.error: startup/shutdown messages
    # - uvicorn.access: HTTP access logs
    for uvicorn_logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(uvicorn_logger_name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True  # Let root logger handle it

    # =========================================================================
    # Log initialization message
    # =========================================================================
    root_logger.info("=" * 70)
    root_logger.info("Logging system initialized")
    root_logger.info(f"Log directory: {log_path.absolute()}")
    root_logger.info(f"Log level: {log_level}")
    root_logger.info(f"Console output: {'enabled' if enable_console else 'disabled'}")
    root_logger.info("Log files:")
    root_logger.info("  - application.log (all logs, 90 days retention)")
    root_logger.info("  - error.log (ERROR only, 90 days retention)")
    root_logger.info("  - warn.log (WARN only, 90 days retention)")
    root_logger.info("  - metric_time.log (metrics, 30 days retention)")
    root_logger.info("=" * 70)


def get_metric_logger() -> logging.Logger:
    """Get the metrics logger instance.

    Use this logger for performance metrics:

    Example:
        metric_logger = get_metric_logger()
        metric_logger.info(f"API_CALL|endpoint=/api/v1/query|duration=1.23s|status=200")

    Returns:
        Logger instance for metrics
    """
    return logging.getLogger("metric_time")


# Convenience function for metric logging (mirrors Java MetricsLogger)
def log_metric(
    metric_name: str,
    value: float,
    unit: str = "",
    tags: Optional[dict] = None,
) -> None:
    """Log a metric in structured key=value format (matches Java MetricsLogger).

    Args:
        metric_name: Metric name (e.g., "api_call_duration")
        value: Metric value
        unit: Unit (e.g., "ms", "s", "count")
        tags: Additional tags/dimensions

    Example:
        log_metric("api_call_duration", 1.234, "s", {
            "endpoint": "/api/v1/query",
            "status": 200
        })

    Output format (key=value, space-separated, matches Java):
        metric=api_call_duration value=1.234 unit=s endpoint=/api/v1/query status=200
    """
    metric_logger = get_metric_logger()

    # Build metric line in key=value format (matches Java MetricsLogger)
    parts = [
        f"metric={metric_name}",
        f"value={value}",
    ]

    if unit:
        parts.append(f"unit={unit}")

    if tags:
        for key, val in tags.items():
            parts.append(f"{key}={val}")

    # Use space separator (matches Java MetricsLogger.append())
    metric_line = " ".join(parts)
    metric_logger.info(metric_line)


# =============================================================================
# Trace ID Middleware for FastAPI
# =============================================================================

# Common trace ID header names (check in order)
TRACE_ID_HEADERS = [
    "X-Trace-Id",
    "X-Request-Id",
    "X-B3-TraceId",  # Zipkin/Jaeger
    "traceparent",  # W3C Trace Context
]


def generate_trace_id() -> str:
    """Generate a new trace ID (32-char hex string like Java)."""
    import uuid

    return uuid.uuid4().hex


def extract_trace_id_from_headers(headers: dict) -> Optional[str]:
    """Extract trace_id from request headers."""
    for header_name in TRACE_ID_HEADERS:
        # Headers are case-insensitive
        value = headers.get(header_name) or headers.get(header_name.lower())
        if value:
            # For W3C traceparent format: 00-{trace_id}-{span_id}-{flags}
            if header_name == "traceparent" and "-" in value:
                parts = value.split("-")
                if len(parts) >= 2:
                    return parts[1]
            return value
    return None


class MetricsLogger:
    """Chainable metrics logger (mirrors Java MetricsLogger API).
    
    Example:
        MetricsLogger.get().append("api", "/healthCheck").append("method", "GET") \\
            .append("response_time", 0).log()
    """

    _current: contextvars.ContextVar["MetricsLogger"] = contextvars.ContextVar("metrics_logger")

    def __init__(self) -> None:
        self._parts: list[str] = []

    @classmethod
    def get(cls) -> "MetricsLogger":
        """Get or create MetricsLogger for current context."""
        try:
            return cls._current.get()
        except LookupError:
            instance = cls()
            cls._current.set(instance)
            return instance

    def append(self, key: str, value: object) -> "MetricsLogger":
        """Append a key=value pair."""
        self._parts.append(f"{key}={value}")
        return self

    def log(self, message: str = "") -> None:
        """Log the accumulated metrics and reset."""
        logger = get_metric_logger()
        if message:
            self._parts.append(message)
        logger.info(" ".join(self._parts))
        self._parts.clear()

    def warn(self, logger: logging.Logger, message: str = "") -> None:
        """Log as warning to specified logger and reset."""
        if message:
            self._parts.append(message)
        logger.warning(" ".join(self._parts))
        self._parts.clear()

    def error(self, logger: logging.Logger, message: str = "") -> None:
        """Log as error to specified logger and reset."""
        if message:
            self._parts.append(message)
        logger.error(" ".join(self._parts))
        self._parts.clear()
