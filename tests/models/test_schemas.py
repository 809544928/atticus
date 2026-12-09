"""Tests for API request/response schemas."""

import pytest
from pydantic import ValidationError

from atticus.models.schemas import (
    AgentConfigCreate,
    ColumnSchema,
    DataSourceConfig,
    MCPServerConfigSchema,
    MetricSchema,
    TableSchema,
)


class TestColumnSchema:
    """Tests for ColumnSchema model."""

    def test_basic_column(self):
        """Test creating a basic column schema."""
        column = ColumnSchema(
            name="id",
            type="bigint",
            description="Primary key",
        )
        assert column.name == "id"
        assert column.type == "bigint"
        assert column.description == "Primary key"
        assert column.is_primary_key is False

    def test_primary_key_column(self):
        """Test creating a primary key column."""
        column = ColumnSchema(
            name="id",
            type="bigint",
            description="Primary key",
            is_primary_key=True,
        )
        assert column.is_primary_key is True

    def test_missing_required_field_raises_error(self):
        """Test that missing required fields raise error."""
        with pytest.raises(ValidationError):
            ColumnSchema(name="id")


class TestTableSchema:
    """Tests for TableSchema model."""

    def test_table_with_columns(self):
        """Test creating table schema with columns."""
        table = TableSchema(
            name="users",
            description="User table",
            columns=[
                ColumnSchema(name="id", type="bigint", description="PK", is_primary_key=True),
                ColumnSchema(name="name", type="varchar", description="User name"),
            ],
        )
        assert table.name == "users"
        assert table.description == "User table"
        assert len(table.columns) == 2
        assert table.columns[0].is_primary_key is True

    def test_empty_columns_list(self):
        """Test creating table with empty columns list."""
        table = TableSchema(
            name="empty_table",
            description="No columns",
            columns=[],
        )
        assert table.columns == []


class TestMetricSchema:
    """Tests for MetricSchema model."""

    def test_counter_metric(self):
        """Test creating a counter metric schema."""
        metric = MetricSchema(
            name="http_requests_total",
            type="counter",
            description="Total HTTP requests",
            labels=["method", "status"],
        )
        assert metric.name == "http_requests_total"
        assert metric.type == "counter"
        assert metric.labels == ["method", "status"]

    def test_metric_without_labels(self):
        """Test creating metric without labels."""
        metric = MetricSchema(
            name="cpu_usage",
            type="gauge",
            description="CPU usage percentage",
        )
        assert metric.labels == []


class TestDataSourceConfig:
    """Tests for DataSourceConfig model."""

    def test_mysql_datasource(self):
        """Test creating MySQL data source config."""
        config = DataSourceConfig(
            name="main-db",
            type="mysql",
            description="Main MySQL database",
            tables=[
                TableSchema(
                    name="users",
                    description="Users",
                    columns=[
                        ColumnSchema(name="id", type="bigint", description="ID"),
                    ],
                )
            ],
        )
        assert config.name == "main-db"
        assert config.type == "mysql"
        assert len(config.tables) == 1
        assert config.metrics is None

    def test_prometheus_datasource(self):
        """Test creating Prometheus data source config."""
        config = DataSourceConfig(
            name="monitoring",
            type="prometheus",
            description="Prometheus metrics",
            metrics=[
                MetricSchema(
                    name="up",
                    type="gauge",
                    description="Target up",
                )
            ],
        )
        assert config.type == "prometheus"
        assert len(config.metrics) == 1
        assert config.tables is None

    def test_invalid_type_raises_error(self):
        """Test that invalid type raises validation error."""
        with pytest.raises(ValidationError):
            DataSourceConfig(
                name="invalid",
                type="invalid_type",
                description="Invalid",
            )


class TestMCPServerConfigSchema:
    """Tests for MCPServerConfigSchema model."""

    def test_sse_server(self):
        """Test creating SSE type MCP server config."""
        config = MCPServerConfigSchema(
            name="my-server",
            type="sse",
            url="http://localhost:8080",
        )
        assert config.name == "my-server"
        assert config.type == "sse"
        assert config.url == "http://localhost:8080"

    def test_stdio_server(self):
        """Test creating stdio type MCP server config (url not required)."""
        config = MCPServerConfigSchema(
            name="stdio-server",
            type="stdio",
        )
        assert config.type == "stdio"
        assert config.url is None

    def test_default_type(self):
        """Test that default type is 'sse'."""
        config = MCPServerConfigSchema(name="server")
        assert config.type == "sse"


class TestSchemasSerialization:
    """Tests for model serialization."""

    def test_nested_schema_serialization(self):
        """Test serializing nested DataSourceConfig with tables and columns."""
        config = AgentConfigCreate(
            agent_name="app",
            agent_type="custom",
            metrics_sources=[
                DataSourceConfig(
                    name="db",
                    type="mysql",
                    description="Database",
                    tables=[
                        TableSchema(
                            name="users",
                            description="Users table",
                            columns=[
                                ColumnSchema(
                                    name="id",
                                    type="bigint",
                                    description="ID",
                                )
                            ],
                        )
                    ],
                )
            ],
        )
        data = config.model_dump()
        assert data["metrics_sources"][0]["tables"][0]["columns"][0]["name"] == "id"
