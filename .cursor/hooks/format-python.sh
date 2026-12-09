#!/bin/bash
# Cursor file_edited hook: run ruff format + check --fix on Python files.

input=$(cat)
file_path=$(echo "$input" | python3 -c "import json,sys; print(json.load(sys.stdin).get('file_path',''))" 2>/dev/null)

# Only process .py files
if [[ "$file_path" != *.py ]]; then
  echo '{}'
  exit 0
fi

# Run ruff format and check --fix
uv run ruff format "$file_path" 2>/dev/null
uv run ruff check --fix "$file_path" 2>/dev/null

echo '{}'
