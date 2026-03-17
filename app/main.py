from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import documents, health, tools, workflows
from app.application.bootstrap import build_runtime
from app.application.graph import WorkflowEngine
from app.application.metrics import MetricsMiddleware


@asynccontextmanager
async def lifespan(app: FastAPI):
    runtime = build_runtime()
    workflow_engine = WorkflowEngine(
        settings=runtime.settings,
        session_factory=runtime.session_factory,
        chat_model=runtime.chat_model,
        retriever=runtime.retriever,
        tool_service=runtime.tool_service,
        event_service=runtime.event_service,
    )
    app.state.runtime = runtime
    app.state.workflow_engine = workflow_engine
    yield
    runtime.event_bus.close()


app = FastAPI(title="AgentOps Knowledge Workflow Platform", lifespan=lifespan)
app.add_middleware(MetricsMiddleware)
app.include_router(health.router)
app.include_router(workflows.router)
app.include_router(documents.router)
app.include_router(tools.router)
