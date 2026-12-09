"""Tests for Python validation layer."""

import pytest

from atticus.tools.code_exec.validator import validate_python

# =========================================================================
# Basic Syntax Tests
# =========================================================================


def test_valid_python():
    assert validate_python("print('hello')").valid
    assert validate_python("x = 1 + 2\nprint(x)").valid
    assert validate_python("import json\ndata = json.loads('{}')").valid


def test_shell_commands_with_special_syntax():
    # Some shell commands happen to be valid Python syntax
    # (e.g., "ls -la" parses as "ls - la" subtraction)
    # These will fail at runtime, not at parse time
    result = validate_python("ls -la")
    assert result.valid  # Valid syntax, fails at runtime

    # Shell commands with syntax Python can't parse are rejected
    result = validate_python("ls | grep foo")  # pipe is invalid
    assert not result.valid

    result = validate_python("echo 'hello' > file.txt")  # redirect is invalid in this context
    assert not result.valid


def test_invalid_sql():
    result = validate_python("SELECT * FROM users")
    assert not result.valid


def test_invalid_javascript():
    result = validate_python("const x = 1; console.log(x);")
    assert not result.valid


def test_empty_code():
    assert not validate_python("").valid
    assert not validate_python("   ").valid


def test_syntax_error():
    result = validate_python("def foo(")
    assert not result.valid
    assert "syntax" in result.error.lower()


# =========================================================================
# Security Tests - Module Blacklist (parametrized)
# =========================================================================


@pytest.mark.parametrize(
    "module,code",
    [
        ("os", "import os"),
        ("subprocess", "import subprocess"),
        ("sys", "import sys"),
        ("shutil", "from shutil import rmtree"),
        ("socket", "import socket"),
        ("requests", "import requests"),
        ("urllib", "import urllib"),
        ("http", "import http.client"),
        ("ftplib", "import ftplib"),
        ("pickle", "import pickle"),
        ("builtins", "import builtins"),
    ],
)
def test_blocks_dangerous_module(module, code):
    """Dangerous modules should be blocked."""
    result = validate_python(code)
    assert not result.valid
    assert "blocked" in result.error.lower() or "not allowed" in result.error.lower()


# =========================================================================
# Security Tests - Dangerous Builtins (parametrized)
# =========================================================================


@pytest.mark.parametrize(
    "builtin,code,keyword",
    [
        ("open", "open('/etc/passwd')", "open"),
        ("exec", "exec('print(1)')", "exec"),
        ("eval", "eval('1+1')", "eval"),
        ("compile", "compile('x=1', '', 'exec')", "compile"),
        ("__import__", "__import__('os')", "__import__"),
        ("getattr", "getattr(obj, 'system')", "getattr"),
        ("setattr", "setattr(obj, 'x', 1)", "setattr"),
        ("delattr", "delattr(obj, 'x')", "delattr"),
        ("globals", "globals()", "globals"),
        ("locals", "locals()", "locals"),
        ("vars", "vars()", "vars"),
        ("breakpoint", "breakpoint()", "breakpoint"),
    ],
)
def test_blocks_dangerous_builtin(builtin, code, keyword):
    """Dangerous builtins should be blocked."""
    result = validate_python(code)
    assert not result.valid
    assert keyword in result.error


def test_blocks_builtin_as_reference():
    """Even passing builtins as arguments should be blocked."""
    result = validate_python("map(open, files)")
    assert not result.valid


# =========================================================================
# Security Tests - Runtime Internals (parametrized)
# =========================================================================


@pytest.mark.parametrize(
    "name,code",
    [
        ("__builtins__", "__builtins__"),
        ("__builtins__ subscript", "__builtins__['open']"),
        ("__builtin__", "__builtin__"),
    ],
)
def test_blocks_builtins_access(name, code):
    """Access to __builtins__ should be blocked."""
    result = validate_python(code)
    assert not result.valid


@pytest.mark.parametrize(
    "attr,code",
    [
        ("__globals__", "func.__globals__"),
        ("__code__", "func.__code__"),
        ("__class__", "obj.__class__"),
        ("__bases__", "cls.__bases__"),
        ("__mro__", "cls.__mro__"),
        ("__subclasses__", "cls.__subclasses__()"),
        ("__dict__", "obj.__dict__"),
    ],
)
def test_blocks_dangerous_dunder_attrs(attr, code):
    """Dangerous dunder attributes should be blocked."""
    result = validate_python(code)
    assert not result.valid
    assert attr in result.error


@pytest.mark.parametrize(
    "key,code",
    [
        ("open", "d['open']"),
        ("exec", "d['exec']"),
        ("__builtins__", "d['__builtins__']"),
        ("__globals__", "d['__globals__']"),
    ],
)
def test_blocks_dangerous_subscript_access(key, code):
    """Subscript access to dangerous keys should be blocked."""
    result = validate_python(code)
    assert not result.valid
    assert key in result.error


# =========================================================================
# Security Tests - Allowed Modules (parametrized)
# =========================================================================


@pytest.mark.parametrize(
    "module,code",
    [
        ("json", "import json"),
        ("json usage", "import json; json.dumps({'a': 1})"),
        ("datetime", "from datetime import datetime"),
        ("datetime usage", "import datetime; datetime.datetime.now()"),
        ("statistics", "import statistics"),
        ("statistics usage", "import statistics; statistics.mean([1,2,3])"),
        ("math", "import math"),
        ("math usage", "import math; math.sqrt(4)"),
        ("collections", "from collections import Counter"),
        ("itertools", "import itertools"),
        ("functools", "from functools import reduce"),
        ("re", "import re"),
        ("re usage", "import re; re.match(r'\\d+', '123')"),
        ("decimal", "from decimal import Decimal"),
        ("fractions", "from fractions import Fraction"),
    ],
)
def test_allows_safe_module(module, code):
    """Safe modules should be allowed."""
    assert validate_python(code).valid


# =========================================================================
# Security Tests - Edge Cases
# =========================================================================


def test_pure_calculation_no_imports():
    """Pure calculations without imports should always work."""
    assert validate_python("x = 1 + 2 * 3").valid
    assert validate_python("data = [1, 2, 3]; sum(data)").valid
    assert validate_python("result = {'a': 1, 'b': 2}").valid


def test_multiple_errors():
    """Multiple violations should all be reported."""
    result = validate_python("import os\nimport subprocess\nopen('x')")
    assert not result.valid
    # Should contain multiple error messages
    assert "os" in result.error
    assert "subprocess" in result.error
    assert "open" in result.error


def test_safe_dunder_attrs():
    """Safe dunder methods should be allowed."""
    assert validate_python("len(x)").valid
    assert validate_python("str(x)").valid
    assert validate_python("repr(x)").valid
    assert validate_python("x.__len__").valid  # __len__ is not in dangerous list


# =========================================================================
# Blacklist Behavior - Modules NOT in blocked list should be allowed
# =========================================================================


@pytest.mark.parametrize(
    "module,code",
    [
        ("textwrap", "import textwrap"),
        ("string", "import string"),
        ("copy", "import copy"),
        ("enum", "from enum import Enum"),
        ("dataclasses", "from dataclasses import dataclass"),
        ("typing", "from typing import List, Dict"),
        ("abc", "from abc import ABC"),
        ("hashlib", "import hashlib"),
        ("base64", "import base64"),
        ("uuid", "import uuid"),
        ("pprint", "import pprint"),
        ("operator", "import operator"),
        ("difflib", "import difflib"),
        ("csv", "import csv"),
        ("io", "import io"),
        ("struct", "import struct"),
        ("pathlib", "from pathlib import PurePath"),
    ],
)
def test_allows_non_blocked_module(module, code):
    """Modules not in the blocked list should be allowed."""
    assert validate_python(code).valid


# =========================================================================
# Filesystem Mode (allow_filesystem=True)
# =========================================================================


@pytest.mark.parametrize(
    "code",
    [
        "import os; os.listdir('.')",
        "from pathlib import Path; Path('.').iterdir()",
        "open('data.json')",
        "import shutil",
        "import tempfile",
    ],
)
def test_filesystem_mode_allows_fs_access(code):
    """Filesystem mode should permit open/os/pathlib/shutil/tempfile."""
    assert validate_python(code, allow_filesystem=True).valid


@pytest.mark.parametrize(
    "code",
    [
        "import os",
        "open('file.txt')",
    ],
)
def test_base_mode_blocks_fs_access(code):
    """Base mode should block open/os."""
    result = validate_python(code, allow_filesystem=False)
    assert not result.valid


@pytest.mark.parametrize(
    "code",
    [
        "import subprocess",
        "import socket",
        "import pickle",
        "exec('x=1')",
    ],
)
def test_filesystem_mode_still_blocks_dangerous(code):
    """Filesystem mode should still block network/shell/exec."""
    result = validate_python(code, allow_filesystem=True)
    assert not result.valid
