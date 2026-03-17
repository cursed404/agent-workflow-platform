from time import perf_counter

from fastapi import Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.middleware.base import BaseHTTPMiddleware

REQUEST_COUNT = Counter(
    "agentops_http_requests_total",
    "HTTP requests",
    ["method", "path", "status_code"],
)
REQUEST_LATENCY = Histogram(
    "agentops_http_request_duration_seconds",
    "HTTP request latency",
    ["method", "path"],
)
WORKFLOW_LATENCY = Histogram(
    "agentops_workflow_duration_seconds",
    "Workflow duration",
    ["status", "workflow_type"],
)
TOOL_RESULTS = Counter(
    "agentops_tool_invocations_total",
    "Tool invocation count",
    ["tool_name", "status"],
)
APPROVAL_WAIT = Histogram(
    "agentops_approval_wait_seconds",
    "Approval wait duration",
    ["tool_name"],
)
WORKFLOW_TRANSITIONS = Counter(
    "agentops_workflow_transitions_total",
    "Workflow state transitions",
    ["status"],
)


class MetricsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path
        method = request.method
        started_at = perf_counter()
        response = await call_next(request)
        duration = perf_counter() - started_at
        REQUEST_COUNT.labels(method=method, path=path, status_code=response.status_code).inc()
        REQUEST_LATENCY.labels(method=method, path=path).observe(duration)
        return response


def render_metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
