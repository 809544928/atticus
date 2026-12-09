"""Tests for logs package initialization."""


class TestGetLogTools:
    """Tests for get_log_tools factory function."""

    def test_returns_list_of_tools(self):
        """Test returns list of tools."""
        from atticus.tools.logs import get_log_tools

        tools = get_log_tools()

        assert isinstance(tools, list)
        assert len(tools) == 5

    def test_tools_have_names(self):
        """Test all tools have names."""
        from atticus.tools.logs import get_log_tools

        tools = get_log_tools()

        expected_names = {
            "log_stats",
            "log_search",
            "log_trace",
            "istio_access_log",
            "k8s_event_query",
        }
        actual_names = {tool.name for tool in tools}

        assert actual_names == expected_names

    def test_app_name_is_required_in_input_schema(self):
        """Test app_name is a required field in tool input schemas."""
        from atticus.tools.logs import get_log_tools

        tools = get_log_tools()

        # All tools should have app_name as a required field in their schema
        for tool in tools:
            schema = tool.args_schema.model_fields
            assert "app_name" in schema
            # app_name should be required (no default)
            assert schema["app_name"].is_required()

    def test_tools_have_descriptions(self):
        """Test all tools have descriptions."""
        from atticus.tools.logs import get_log_tools

        tools = get_log_tools()

        for tool in tools:
            assert tool.description is not None
            assert len(tool.description) > 0
