#!/bin/bash
# Cursor stop hook: run `make import-check` after agent finishes.
# If verification fails, auto-submit a followup so the agent fixes it.

input=$(cat)
status=$(echo "$input" | python3 -c "import json,sys; print(json.load(sys.stdin).get('status',''))" 2>/dev/null)

if [ "$status" != "completed" ]; then
  echo '{}'
  exit 0
fi

output=$(make import-check 2>&1)
exit_code=$?

if [ $exit_code -eq 0 ]; then
  echo '{}'
  exit 0
fi

echo "$output" | tail -40 | python3 -c "
import json, sys
lines = sys.stdin.read()
msg = 'make import-check failed (exit %d). Fix the errors:\n\n%s' % ($exit_code, lines)
print(json.dumps({'followup_message': msg}))
"
