"""Python code validation - security layer with AST inspection."""

import ast
from dataclasses import dataclass

# Blocked modules (dangerous for sandbox escape)
BLOCKED_MODULES: frozenset[str] = frozenset(
    {
        # System access
        "os",
        "sys",
        "subprocess",
        "shutil",
        "signal",
        "ctypes",
        "builtins",
        # Network
        "socket",
        "http",
        "urllib",
        "requests",
        "httpx",
        "aiohttp",
        "ftplib",
        "smtplib",
        "xmlrpc",
        # Code loading / introspection
        "importlib",
        "inspect",
        "dis",
        "code",
        "codeop",
        "compileall",
        # Process / threading escape
        "multiprocessing",
        "threading",
        "_thread",
        "concurrent",
        # Dangerous I/O
        "tempfile",
        "pty",
        "fcntl",
        "termios",
        "resource",
        "mmap",
        # Pickle (arbitrary code execution)
        "pickle",
        "shelve",
        "marshal",
    }
)

# Blacklist of dangerous builtins
DANGEROUS_BUILTINS: frozenset[str] = frozenset(
    {
        # Code execution
        "exec",
        "eval",
        "compile",
        "__import__",
        # File/IO access
        "open",
        "input",
        # Introspection (can be used to escape sandbox)
        "globals",
        "locals",
        "vars",
        "getattr",
        "setattr",
        "delattr",
        "hasattr",
        # Debugging
        "breakpoint",
    }
)

# Dangerous names that provide access to runtime internals
DANGEROUS_NAMES: frozenset[str] = frozenset(
    {
        "__builtins__",
        "__builtin__",
        "__loader__",
        "__spec__",
    }
)

# Dangerous dunder attributes that can be used to escape sandbox
DANGEROUS_ATTRS: frozenset[str] = frozenset(
    {
        "__globals__",
        "__code__",
        "__closure__",
        "__self__",
        "__class__",
        "__bases__",
        "__mro__",
        "__subclasses__",
        "__init__",
        "__new__",
        "__call__",
        "__getattribute__",
        "__dict__",
        "__module__",
        "__func__",
        "__wrapped__",
    }
)


@dataclass
class ValidationResult:
    valid: bool
    error: str | None = None


class SecurityVisitor(ast.NodeVisitor):
    """AST visitor that checks for security violations."""

    def __init__(
        self,
        *,
        blocked_modules: frozenset[str] = BLOCKED_MODULES,
        dangerous_builtins: frozenset[str] = DANGEROUS_BUILTINS,
    ):
        self.errors: list[str] = []
        self._blocked_modules = blocked_modules
        self._dangerous_builtins = dangerous_builtins

    def visit_Import(self, node: ast.Import):
        for alias in node.names:
            module = alias.name.split(".")[0]
            if module in self._blocked_modules:
                self.errors.append(f"Import blocked: '{alias.name}'")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom):
        if node.module:
            module = node.module.split(".")[0]
            if module in self._blocked_modules:
                self.errors.append(f"Import blocked: '{node.module}'")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        # Check direct calls like open(), exec()
        if isinstance(node.func, ast.Name):
            if node.func.id in self._dangerous_builtins:
                self.errors.append(f"Dangerous builtin not allowed: '{node.func.id}'")
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name):
        # Check bare references to dangerous builtins (e.g., passing open as argument)
        if node.id in self._dangerous_builtins:
            self.errors.append(f"Reference to dangerous builtin not allowed: '{node.id}'")
        # Block access to __builtins__ and similar
        if node.id in DANGEROUS_NAMES:
            self.errors.append(f"Access to '{node.id}' not allowed")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute):
        # Block dangerous dunder attributes like __globals__, __class__, etc.
        if node.attr in DANGEROUS_ATTRS:
            self.errors.append(f"Access to attribute '{node.attr}' not allowed")
        # Also block __builtins__ as attribute
        if node.attr in DANGEROUS_NAMES:
            self.errors.append(f"Access to '{node.attr}' not allowed")
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript):
        # Block subscript access to dangerous keys like obj["__builtins__"]
        if isinstance(node.slice, ast.Constant):
            key = node.slice.value
            if isinstance(key, str):
                if (
                    key in self._dangerous_builtins
                    or key in DANGEROUS_NAMES
                    or key in DANGEROUS_ATTRS
                ):
                    self.errors.append(f"Subscript access to '{key}' not allowed")
        self.generic_visit(node)


def validate_python(code: str, *, allow_filesystem: bool = False) -> ValidationResult:
    """Validate Python code for syntax and security.

    Checks:
    1. Valid Python syntax
    2. No blocked modules (blacklist)
    3. No dangerous builtins (blacklist)
    4. No access to runtime internals (__builtins__, __globals__, etc.)

    Args:
        code: Python source code to validate.
        allow_filesystem: If True, permits open/os/pathlib (for session_dir mode).

    Returns:
        ValidationResult with valid=True if safe, else error message.
    """
    if not code or not code.strip():
        return ValidationResult(valid=False, error="Empty code")

    # Step 1: Parse syntax
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return ValidationResult(
            valid=False, error=f"Invalid Python syntax at line {e.lineno}: {e.msg}"
        )

    # Step 2: Security check via AST walking
    blocked_modules = BLOCKED_MODULES
    dangerous_builtins = DANGEROUS_BUILTINS
    if allow_filesystem:
        blocked_modules = blocked_modules - {"os", "pathlib", "tempfile", "shutil"}
        dangerous_builtins = dangerous_builtins - {"open"}

    visitor = SecurityVisitor(
        blocked_modules=blocked_modules,
        dangerous_builtins=dangerous_builtins,
    )
    visitor.visit(tree)

    if visitor.errors:
        return ValidationResult(valid=False, error="; ".join(visitor.errors))

    return ValidationResult(valid=True)
