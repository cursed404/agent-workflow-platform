#!/usr/bin/env bash
set -euo pipefail

API_URL="${API_URL:-http://localhost:8000}"

response="$(curl -sS -X POST "${API_URL}/api/v1/workflows" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: demo-retry-path" \
  --data @examples/workflow_request_retry.json)"

workflow_id="$(printf '%s' "${response}" | python3 -c 'import sys, json; print(json.load(sys.stdin)["id"])')"
echo "workflow_id=${workflow_id}"

for _ in $(seq 1 20); do
  status_value="$(curl -sS "${API_URL}/api/v1/workflows/${workflow_id}" | python3 -c 'import sys, json; print(json.load(sys.stdin)["status"])')"
  echo "status=${status_value}"
  if [ "${status_value}" = "waiting_for_approval" ]; then
    break
  fi
  sleep 2
done

curl -sS -X POST "${API_URL}/api/v1/workflows/${workflow_id}/approve" \
  -H "Content-Type: application/json" \
  --data '{"approved": true, "decided_by": "demo.approver", "note": "Approved retry scenario."}' >/dev/null

for _ in $(seq 1 30); do
  status_value="$(curl -sS "${API_URL}/api/v1/workflows/${workflow_id}" | python3 -c 'import sys, json; print(json.load(sys.stdin)["status"])')"
  echo "status=${status_value}"
  if [ "${status_value}" = "completed" ]; then
    curl -sS "${API_URL}/api/v1/workflows/${workflow_id}"
    echo
    exit 0
  fi
  sleep 2
done

echo "workflow did not complete after retry scenario" >&2
exit 1

