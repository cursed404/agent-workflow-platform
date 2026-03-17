from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from app.application.document_service import DocumentService
from app.application.event_service import WorkflowEventService
from app.application.llm import ChatModel, MockChatModel, OpenAICompatibleChatModel
from app.application.retrieval import KnowledgeRetriever
from app.application.tools import ToolService
from app.application.workflow_service import WorkflowService
from app.infrastructure.broker import KafkaEventBus
from app.infrastructure.db import create_db_engine, create_session_factory, ping_database
from app.infrastructure.logging import configure_logging
from app.infrastructure.redis import RedisStore
from app.settings import Settings, get_settings


@dataclass(slots=True)
class ApplicationRuntime:
    settings: Settings
    session_factory: sessionmaker[Session]
    redis_store: RedisStore
    event_bus: KafkaEventBus
    chat_model: ChatModel
    retriever: KnowledgeRetriever
    event_service: WorkflowEventService
    document_service: DocumentService
    tool_service: ToolService
    workflow_service: WorkflowService

    def readiness(self) -> tuple[bool, dict[str, bool]]:
        db_ok = False
        broker_ok = False
        redis_ok = False
        try:
            ping_database(self.session_factory)
            db_ok = True
        except Exception:
            db_ok = False
        try:
            broker_ok = self.event_bus.ping()
        except Exception:
            broker_ok = False
        try:
            redis_ok = self.redis_store.ping()
        except Exception:
            redis_ok = False
        details = {"database": db_ok, "broker": broker_ok, "redis": redis_ok}
        return all(details.values()), details


def build_chat_model(settings: Settings) -> ChatModel:
    if settings.uses_real_model and settings.openai_api_key:
        return OpenAICompatibleChatModel(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            model=settings.openai_model,
        )
    return MockChatModel()


def build_runtime(settings: Settings | None = None) -> ApplicationRuntime:
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.app_log_level)
    engine = create_db_engine(resolved_settings.database_url)
    session_factory = create_session_factory(engine)
    redis_store = RedisStore.from_url(resolved_settings.redis_url)
    event_bus = KafkaEventBus(
        bootstrap_servers=resolved_settings.kafka_bootstrap_servers,
        workflow_topic=resolved_settings.kafka_workflow_topic,
        dlq_topic=resolved_settings.kafka_dlq_topic,
    )
    retriever = KnowledgeRetriever()
    chat_model = build_chat_model(resolved_settings)
    event_service = WorkflowEventService(session_factory, event_bus, redis_store)
    document_service = DocumentService(session_factory, retriever)
    tool_service = ToolService(session_factory, retriever, event_service, redis_store, resolved_settings)
    workflow_service = WorkflowService(session_factory, redis_store, event_service, chat_model)
    runtime = ApplicationRuntime(
        settings=resolved_settings,
        session_factory=session_factory,
        redis_store=redis_store,
        event_bus=event_bus,
        chat_model=chat_model,
        retriever=retriever,
        event_service=event_service,
        document_service=document_service,
        tool_service=tool_service,
        workflow_service=workflow_service,
    )
    tool_service.sync_catalog()
    return runtime
