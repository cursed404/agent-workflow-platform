import json
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.routes import documents, health, tools, workflows
from app.application.document_service import DocumentService
from app.application.event_service import WorkflowEventService
from app.application.graph import WorkflowEngine
from app.application.llm import MockChatModel
from app.application.metrics import MetricsMiddleware
from app.application.retrieval import KnowledgeRetriever
from app.application.tools import ToolService
from app.application.workflow_service import WorkflowService
from app.infrastructure.db import Base
from app.infrastructure.models import WorkflowModel
from app.settings import Settings


class FakeRedisStore:
    def __init__(self) -> None:
        self.values: dict[str, Any] = {}
        self.locks: set[str] = set()
        self.events: dict[str, list[dict[str, Any]]] = {}
        self.retry_counters: dict[str, int] = {}

    def ping(self) -> bool:
        return True

    def get_idempotency(self, idempotency_key: str) -> str | None:
        return self.values.get(f"idempotency:{idempotency_key}")

    def set_idempotency(self, idempotency_key: str, workflow_id: str, ttl_seconds: int = 86400) -> None:
        self.values[f"idempotency:{idempotency_key}"] = workflow_id

    def acquire_workflow_lock(self, workflow_id: str, ttl_seconds: int) -> bool:
        key = f"workflow:lock:{workflow_id}"
        if key in self.locks:
            return False
        self.locks.add(key)
        return True

    def release_workflow_lock(self, workflow_id: str) -> None:
        self.locks.discard(f"workflow:lock:{workflow_id}")

    def append_event(self, workflow_id: str, payload: dict[str, Any], limit: int = 200) -> None:
        existing = self.events.setdefault(workflow_id, [])
        existing.append(payload)
        self.events[workflow_id] = existing[-limit:]

    def get_cached_events(self, workflow_id: str) -> list[dict[str, Any]]:
        return self.events.get(workflow_id, [])

    def increment_retry_marker(self, workflow_id: str, tool_name: str) -> int:
        key = f"{workflow_id}:{tool_name}"
        self.retry_counters[key] = self.retry_counters.get(key, 0) + 1
        return self.retry_counters[key]


class FakeEventBus:
    def __init__(self) -> None:
        self.published: list[dict[str, Any]] = []

    def ping(self) -> bool:
        return True

    def publish(self, event, topic: str | None = None) -> None:
        self.published.append(event.model_dump(mode="json"))

    def publish_dead_letter(self, event) -> None:
        self.published.append(event.model_dump(mode="json"))

    def close(self) -> None:
        return None


def build_test_settings(sqlite_path: str) -> Settings:
    return Settings(
        APP_ENV="test",
        APP_LOG_LEVEL="INFO",
        DATABASE_URL=sqlite_path,
        REDIS_URL="redis://unused",
        KAFKA_BOOTSTRAP_SERVERS="unused:9092",
        KAFKA_WORKFLOW_TOPIC="workflow-events",
        KAFKA_DLQ_TOPIC="workflow-events-dlq",
        KAFKA_CONSUMER_GROUP="agentops-test",
        TOOL_TIMEOUT_SECONDS=2,
        TOOL_RETRY_ATTEMPTS=3,
        TOOL_RETRY_WAIT_SECONDS=1,
        WORKFLOW_LOCK_TTL_SECONDS=10,
        WORKFLOW_RECOVERY_INTERVAL_SECONDS=1,
    )


@pytest.fixture
def runtime(tmp_path):
    db_path = tmp_path / "agentops-test.db"
    sqlite_url = f"sqlite+pysqlite:///{db_path}"
    settings = build_test_settings(sqlite_url)
    engine = create_engine(sqlite_url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    redis_store = FakeRedisStore()
    event_bus = FakeEventBus()
    retriever = KnowledgeRetriever()
    chat_model = MockChatModel()
    event_service = WorkflowEventService(session_factory, event_bus, redis_store)  # type: ignore[arg-type]
    document_service = DocumentService(session_factory, retriever)
    tool_service = ToolService(session_factory, retriever, event_service, redis_store, settings)  # type: ignore[arg-type]
    workflow_service = WorkflowService(session_factory, redis_store, event_service, chat_model)  # type: ignore[arg-type]
    tool_service.sync_catalog()

    seed_documents = json.loads((Path(__file__).resolve().parents[1] / "seed" / "documents.json").read_text())
    created_by_key: dict[str, str] = {}
    for item in seed_documents:
        previous_document_id = None
        previous_document_key = item.get("previous_document_key")
        if previous_document_key is not None:
            previous_document_id = created_by_key[previous_document_key]
        document = document_service.create_document(
            key=item["key"],
            title=item["title"],
            source=item["source"],
            category=item["category"],
            version=item["version"],
            body=item["body"],
            tags=item["tags"],
            attributes=item["attributes"],
            published_at=datetime.fromisoformat(item["published_at"].replace("Z", "+00:00")),
            previous_document_id=previous_document_id,
        )
        created_by_key[item["key"]] = document.id

    class Runtime:
        def __init__(self) -> None:
            self.settings = settings
            self.session_factory = session_factory
            self.redis_store = redis_store
            self.event_bus = event_bus
            self.chat_model = chat_model
            self.retriever = retriever
            self.event_service = event_service
            self.document_service = document_service
            self.tool_service = tool_service
            self.workflow_service = workflow_service

        def readiness(self):
            return True, {"database": True, "broker": True, "redis": True}

    return Runtime()


@pytest.fixture
def workflow_engine(runtime):
    return WorkflowEngine(
        settings=runtime.settings,
        session_factory=runtime.session_factory,
        chat_model=runtime.chat_model,
        retriever=runtime.retriever,
        tool_service=runtime.tool_service,
        event_service=runtime.event_service,
    )


@pytest.fixture
def client(runtime, workflow_engine):
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.runtime = runtime
        app.state.workflow_engine = workflow_engine
        yield

    app = FastAPI(lifespan=lifespan)
    app.add_middleware(MetricsMiddleware)
    app.include_router(health.router)
    app.include_router(workflows.router)
    app.include_router(documents.router)
    app.include_router(tools.router)

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def workflow_lookup(runtime):
    def _lookup(workflow_id: str) -> WorkflowModel:
        workflow = runtime.workflow_service.get_workflow(workflow_id)
        assert workflow is not None
        return workflow

    return _lookup
