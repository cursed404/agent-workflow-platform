from fastapi import APIRouter, Depends, Response, status
from fastapi.responses import JSONResponse

from app.api.dependencies import get_runtime
from app.application.bootstrap import ApplicationRuntime
from app.application.metrics import render_metrics

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready", response_model=None)
def ready(runtime: ApplicationRuntime = Depends(get_runtime)) -> Response:
    is_ready, details = runtime.readiness()
    if is_ready:
        return JSONResponse(content={"status": "ready", "checks": details})
    return JSONResponse(
        content={"status": "not_ready", "checks": details},
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


@router.get("/metrics")
def metrics() -> Response:
    return render_metrics()
