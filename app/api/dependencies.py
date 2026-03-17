from typing import cast

from fastapi import Request

from app.application.bootstrap import ApplicationRuntime
from app.application.graph import WorkflowEngine


def get_runtime(request: Request) -> ApplicationRuntime:
    return cast(ApplicationRuntime, request.app.state.runtime)


def get_workflow_engine(request: Request) -> WorkflowEngine:
    return cast(WorkflowEngine, request.app.state.workflow_engine)
