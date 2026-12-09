"""Tests for code_exec MCP tool."""

import pytest
from atticus.tools.code_exec.server import code_exec


def test_basic_execution():
    result = code_exec("print('hello')")
    assert result.strip() == "hello"


def test_math_operations():
    code = """
data = [[1, 100], [2, 200], [3, 150]]
total = sum(v for _, v in data)
avg = total / len(data)
print(f"Total: {total}, Avg: {avg:.1f}")
"""
    result = code_exec(code)
    assert "Total: 450" in result
    assert "Avg: 150.0" in result


def test_datetime_conversion():
    code = """
import datetime
ts = 1773106500000
dt = datetime.datetime.fromtimestamp(ts / 1000)
print(dt.isoformat())
"""
    result = code_exec(code)
    assert "2026" in result


def test_statistics_module():
    code = """
import statistics
data = [100, 200, 150, 300, 250]
print(f"mean={statistics.mean(data):.1f}")
print(f"median={statistics.median(data):.1f}")
"""
    result = code_exec(code)
    assert "mean=200.0" in result
    assert "median=200.0" in result


def test_error_handling():
    result = code_exec("raise ValueError('test error')")
    assert "[stderr]" in result or "ValueError" in result


@pytest.mark.slow
def test_timeout():
    # Use infinite loop to test timeout (time module is blocked for security)
    result = code_exec("while True: pass")
    assert "timed out" in result.lower()


def test_no_output():
    result = code_exec("x = 1 + 1")
    assert result == "<no output>"


def test_shell_commands_fail_at_runtime():
    # "ls -la" is valid Python syntax (ls - la subtraction)
    # but fails at runtime with NameError
    result = code_exec("ls -la")
    assert "NameError" in result or "[stderr]" in result

def test_rejects_shell_pipe():
    # Shell pipes are invalid Python syntax
    result = code_exec("ls | grep foo")
    assert "[rejected]" in result
    assert "Not valid Python" in result


def test_rejects_sql():
    result = code_exec("SELECT * FROM users WHERE id = 1")
    assert "[rejected]" in result
