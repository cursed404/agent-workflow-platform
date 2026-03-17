from __future__ import annotations

from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from datetime import UTC, datetime
from typing import Any, ClassVar

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.application.event_service import WorkflowEventService
from app.application.metrics import TOOL_RESULTS
from app.application.retrieval import KnowledgeRetriever
from app.domain.enums import EventType, ToolInvocationStatus
from app.domain.events import ToolInvocationCompletedPayload, ToolInvocationRequestedPayload
from app.domain.exceptions import NonRecoverableToolError, RecoverableToolError
from app.infrastructure.logging import get_logger
from app.infrastructure.models import (
    ApprovalRequestModel,
    DocumentModel,
    PolicyReviewModel,
    TicketModel,
    ToolDefinitionModel,
    ToolInvocationModel,
)
from app.infrastructure.redis import RedisStore
from app.settings import Settings

logger = get_logger(__name__)


def utcnow() -> datetime:
    return datetime.now(UTC)


def summarize_changes(previous_body: str, current_body: str) -> str:
    previous_sentences = {sentence.strip() for sentence in previous_body.split(".") if sentence.strip()}
    current_sentences = [sentence.strip() for sentence in current_body.split(".") if sentence.strip()]
    changes = [sentence for sentence in current_sentences if sentence not in previous_sentences]
    return "; ".join(changes[:3]) or "Существенных изменений по предложениям не найдено."


class ToolAdapter(ABC):
    name: str
    description: str
    requires_approval: bool = False
    input_schema: ClassVar[dict[str, str]]

    @abstractmethod
    def execute(self, workflow_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


class KnowledgeArticleLookupTool(ToolAdapter):
    name = "knowledge_article_lookup"
    description = "Находит актуальную версию статьи или политики и сравнивает ее с прошлой редакцией."
    requires_approval = False
    input_schema: ClassVar[dict[str, str]] = {"query": "string"}

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        retriever: KnowledgeRetriever,
    ) -> None:
        self.session_factory = session_factory
        self.retriever = retriever

    def execute(self, workflow_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        query = str(payload.get("query", "")).strip()
        if not query:
            raise NonRecoverableToolError("knowledge_article_lookup requires a query.")

        with self.session_factory() as session:
            latest = self.retriever.find_latest_by_title(session=session, query=query)
            if latest is None:
                raise NonRecoverableToolError("No authoritative document matched the request.")

            previous = session.get(DocumentModel, latest.previous_document_id) if latest.previous_document_id else None
            documents = list(session.scalars(select(DocumentModel)))
            outdated_related = []
            for document in documents:
                # Если связанный документ старее политики, считаем его устаревшим и показываем это наружу.
                linked_policy_key = document.attributes.get("linked_policy_key")
                if linked_policy_key == latest.key and document.version != latest.version:
                    outdated_related.append(
                        {
                            "document_id": document.id,
                            "title": document.title,
                            "version": document.version,
                        }
                    )

            return {
                "latest_document": {
                    "document_id": latest.id,
                    "key": latest.key,
                    "title": latest.title,
                    "version": latest.version,
                    "source": latest.source,
                },
                "previous_document": (
                    {
                        "document_id": previous.id,
                        "key": previous.key,
                        "title": previous.title,
                        "version": previous.version,
                        "source": previous.source,
                    }
                    if previous is not None
                    else None
                ),
                "changes_summary": summarize_changes(previous.body, latest.body) if previous is not None else None,
                "outdated_related_documents": outdated_related,
            }


class TicketCreationTool(ToolAdapter):
    name = "ticket_creation"
    description = "Создает черновик тикета в локальной системе тикетов."
    requires_approval = True
    input_schema: ClassVar[dict[str, str]] = {
        "title": "string",
        "body": "string",
        "simulate_transient_failure": "boolean",
    }

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        redis_store: RedisStore,
    ) -> None:
        self.session_factory = session_factory
        self.redis_store = redis_store

    def execute(self, workflow_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("simulate_transient_failure"):
            # Для демо первая попытка может специально упасть, чтобы было видно повтор.
            attempt_number = self.redis_store.increment_retry_marker(workflow_id=workflow_id, tool_name=self.name)
            if attempt_number == 1:
                raise RecoverableToolError("Synthetic transient ticketing outage.")

        title = str(payload.get("title") or "Проверить устаревшую статью")
        body = str(payload.get("body") or payload.get("reason") or "Создано из workflow.")
        with self.session_factory() as session:
            ticket = TicketModel(workflow_id=workflow_id, title=title, body=body, status="draft")
            session.add(ticket)
            session.commit()
            session.refresh(ticket)
            return {"ticket_id": ticket.id, "status": ticket.status, "title": ticket.title}


class PolicyReviewRequestTool(ToolAdapter):
    name = "policy_review_request"
    description = "Создает тестовый запрос на проверку политики, если нужного покрытия не хватает."
    requires_approval = True
    input_schema: ClassVar[dict[str, str]] = {"title": "string", "reason": "string"}

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self.session_factory = session_factory

    def execute(self, workflow_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        title = str(payload.get("title") or "Проверка по отсутствующей политике")
        reason = str(payload.get("reason") or "Workflow запросил проверку политики.")
        with self.session_factory() as session:
            review = PolicyReviewModel(workflow_id=workflow_id, title=title, reason=reason, status="submitted")
            session.add(review)
            session.commit()
            session.refresh(review)
            return {"review_id": review.id, "status": review.status, "title": review.title}


class ToolService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        retriever: KnowledgeRetriever,
        event_service: WorkflowEventService,
        redis_store: RedisStore,
        settings: Settings,
    ) -> None:
        self.session_factory = session_factory
        self.retriever = retriever
        self.event_service = event_service
        self.redis_store = redis_store
        self.settings = settings
        self.executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tool-executor")
        self.adapters: dict[str, ToolAdapter] = {
            "knowledge_article_lookup": KnowledgeArticleLookupTool(session_factory, retriever),
            "ticket_creation": TicketCreationTool(session_factory, redis_store),
            "policy_review_request": PolicyReviewRequestTool(session_factory),
        }

    def sync_catalog(self) -> None:
        with self.session_factory() as session:
            for adapter in self.adapters.values():
                existing = session.get(ToolDefinitionModel, adapter.name)
                if existing is None:
                    session.add(
                        ToolDefinitionModel(
                            name=adapter.name,
                            description=adapter.description,
                            requires_approval=adapter.requires_approval,
                            enabled=True,
                            input_schema=adapter.input_schema,
                        )
                    )
                else:
                    existing.description = adapter.description
                    existing.requires_approval = adapter.requires_approval
                    existing.enabled = True
                    existing.input_schema = adapter.input_schema
            session.commit()

    def list_tools(self) -> list[ToolDefinitionModel]:
        with self.session_factory() as session:
            return list(session.scalars(select(ToolDefinitionModel).order_by(ToolDefinitionModel.name)))

    def execute_action(
        self,
        workflow_id: str,
        correlation_id: str,
        step_name: str,
        tool_name: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        adapter = self.adapters[tool_name]
        invocation = self._create_invocation(
            workflow_id=workflow_id,
            tool_name=tool_name,
            step_name=step_name,
            payload=payload,
            requires_approval=adapter.requires_approval,
        )
        self.event_service.publish(
            workflow_id=workflow_id,
            correlation_id=correlation_id,
            event_type=EventType.TOOL_INVOCATION_REQUESTED,
            payload=ToolInvocationRequestedPayload(
                invocation_id=invocation.id,
                tool_name=tool_name,
                status=ToolInvocationStatus.REQUESTED,
                payload=payload,
            ).model_dump(mode="json"),
        )

        try:
            result = self._run_with_retry(adapter=adapter, workflow_id=workflow_id, payload=payload)
        except NonRecoverableToolError as exc:
            self._mark_invocation_failed(invocation_id=invocation.id, error_message=exc.message)
            TOOL_RESULTS.labels(tool_name=tool_name, status="failed").inc()
            raise
        except RecoverableToolError as exc:
            self._mark_invocation_failed(invocation_id=invocation.id, error_message=exc.message)
            TOOL_RESULTS.labels(tool_name=tool_name, status="failed").inc()
            raise

        self._mark_invocation_completed(invocation_id=invocation.id, response_payload=result)
        self.event_service.publish(
            workflow_id=workflow_id,
            correlation_id=correlation_id,
            event_type=EventType.TOOL_INVOCATION_COMPLETED,
            payload=ToolInvocationCompletedPayload(
                invocation_id=invocation.id,
                tool_name=tool_name,
                status=ToolInvocationStatus.COMPLETED,
                result=result,
            ).model_dump(mode="json"),
        )
        TOOL_RESULTS.labels(tool_name=tool_name, status="completed").inc()
        return {
            "invocation_id": invocation.id,
            "tool_name": tool_name,
            "status": ToolInvocationStatus.COMPLETED.value,
            "result": result,
        }

    def _create_invocation(
        self,
        workflow_id: str,
        tool_name: str,
        step_name: str,
        payload: dict[str, Any],
        requires_approval: bool,
    ) -> ToolInvocationModel:
        with self.session_factory() as session:
            attempt = (
                session.scalar(
                    select(func.count(ToolInvocationModel.id)).where(
                        ToolInvocationModel.workflow_id == workflow_id,
                        ToolInvocationModel.tool_name == tool_name,
                    )
                )
                or 0
            ) + 1
            invocation = ToolInvocationModel(
                workflow_id=workflow_id,
                tool_name=tool_name,
                step_name=step_name,
                status=ToolInvocationStatus.RUNNING.value,
                requires_approval=requires_approval,
                attempt=attempt,
                request_payload=payload,
            )
            session.add(invocation)
            session.commit()
            session.refresh(invocation)
            return invocation

    def _mark_invocation_completed(self, invocation_id: str, response_payload: dict[str, Any]) -> None:
        with self.session_factory() as session:
            invocation = session.get(ToolInvocationModel, invocation_id)
            if invocation is None:
                return
            invocation.status = ToolInvocationStatus.COMPLETED.value
            invocation.response_payload = response_payload
            invocation.completed_at = utcnow()
            session.commit()

    def _mark_invocation_failed(self, invocation_id: str, error_message: str) -> None:
        with self.session_factory() as session:
            invocation = session.get(ToolInvocationModel, invocation_id)
            if invocation is None:
                return
            invocation.status = ToolInvocationStatus.FAILED.value
            invocation.error_message = error_message
            invocation.completed_at = utcnow()
            session.commit()

    def _run_with_retry(self, adapter: ToolAdapter, workflow_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        @retry(
            reraise=True,
            stop=stop_after_attempt(self.settings.tool_retry_attempts),
            wait=wait_exponential(multiplier=self.settings.tool_retry_wait_seconds, min=1, max=4),
            retry=retry_if_exception_type(RecoverableToolError),
        )
        def _execute() -> dict[str, Any]:
            # Инструменты синхронные, поэтому запускаем их в потоке и режем по таймауту.
            future = self.executor.submit(adapter.execute, workflow_id, payload)
            try:
                return future.result(timeout=self.settings.tool_timeout_seconds)
            except FutureTimeoutError as exc:
                future.cancel()
                raise RecoverableToolError("Tool execution timed out.") from exc

        return _execute()

    def pending_approval(self, workflow_id: str) -> ApprovalRequestModel | None:
        with self.session_factory() as session:
            return session.scalar(
                select(ApprovalRequestModel)
                .where(
                    ApprovalRequestModel.workflow_id == workflow_id,
                    ApprovalRequestModel.status == "pending",
                )
                .order_by(ApprovalRequestModel.requested_at.desc())
            )
