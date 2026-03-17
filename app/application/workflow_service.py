from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.application.event_service import WorkflowEventService
from app.application.llm import ChatModel
from app.application.metrics import APPROVAL_WAIT, WORKFLOW_TRANSITIONS
from app.domain.enums import ApprovalStatus, EventType, WorkflowStatus
from app.domain.events import ApprovalReceivedPayload, WorkflowLifecyclePayload
from app.infrastructure.models import (
    ApprovalRequestModel,
    RetrievedDocumentModel,
    WorkflowAnswerModel,
    WorkflowEventModel,
    WorkflowModel,
)
from app.infrastructure.redis import RedisStore


def utcnow() -> datetime:
    return datetime.now(UTC)


def normalize_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def duration_seconds(started_at: datetime | None, completed_at: datetime | None) -> float:
    normalized_started = normalize_datetime(started_at)
    normalized_completed = normalize_datetime(completed_at)
    if normalized_started is None or normalized_completed is None:
        return 0.0
    return (normalized_completed - normalized_started).total_seconds()


class WorkflowService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        redis_store: RedisStore,
        event_service: WorkflowEventService,
        chat_model: ChatModel,
    ) -> None:
        self.session_factory = session_factory
        self.redis_store = redis_store
        self.event_service = event_service
        self.chat_model = chat_model

    def create_workflow(
        self,
        request_text: str,
        submitted_by: str,
        metadata: dict[str, object],
        idempotency_key: str | None,
    ) -> WorkflowModel:
        if idempotency_key:
            # Если workflow с таким ключом уже создавали, просто возвращаем его, а не создаем новый.
            cached_workflow_id = self.redis_store.get_idempotency(idempotency_key)
            if cached_workflow_id:
                existing = self.get_workflow(cached_workflow_id)
                if existing is not None:
                    return existing

        route = self.chat_model.route(request_text)
        workflow = WorkflowModel(
            correlation_id=str(uuid4()),
            idempotency_key=idempotency_key,
            request_text=request_text,
            submitted_by=submitted_by,
            workflow_type=route.workflow_type.value,
            status=WorkflowStatus.PENDING.value,
            risk_level=route.risk_level.value,
            request_metadata=metadata,
        )
        with self.session_factory() as session:
            session.add(workflow)
            session.commit()
            session.refresh(workflow)

        if idempotency_key:
            self.redis_store.set_idempotency(idempotency_key=idempotency_key, workflow_id=workflow.id)

        WORKFLOW_TRANSITIONS.labels(status=WorkflowStatus.PENDING.value).inc()
        self.event_service.publish(
            workflow_id=workflow.id,
            correlation_id=workflow.correlation_id,
            event_type=EventType.WORKFLOW_CREATED,
            payload=WorkflowLifecyclePayload(
                status=WorkflowStatus.PENDING,
                workflow_type=workflow.workflow_type,
                request_text=request_text,
            ).model_dump(mode="json"),
        )
        return self.get_workflow_or_raise(workflow.id)

    def get_workflow(self, workflow_id: str) -> WorkflowModel | None:
        with self.session_factory() as session:
            return session.scalar(
                select(WorkflowModel)
                .where(WorkflowModel.id == workflow_id)
                .options(
                    selectinload(WorkflowModel.steps),
                    selectinload(WorkflowModel.retrieved_documents).selectinload(
                        RetrievedDocumentModel.document
                    ),
                    selectinload(WorkflowModel.tool_invocations),
                    selectinload(WorkflowModel.approval_requests),
                    selectinload(WorkflowModel.answer),
                    selectinload(WorkflowModel.errors),
                    selectinload(WorkflowModel.events),
                )
            )

    def get_workflow_or_raise(self, workflow_id: str) -> WorkflowModel:
        workflow = self.get_workflow(workflow_id)
        if workflow is None:
            raise ValueError(f"Workflow {workflow_id} was not found.")
        return workflow

    def list_workflow_events(self, workflow_id: str) -> list[WorkflowEventModel]:
        with self.session_factory() as session:
            workflow = session.scalar(select(WorkflowModel).where(WorkflowModel.id == workflow_id))
            if workflow is None:
                raise ValueError(f"Workflow {workflow_id} was not found.")
            return list(
                session.scalars(
                    select(WorkflowEventModel)
                    .where(WorkflowEventModel.workflow_id == workflow_id)
                    .order_by(WorkflowEventModel.id.asc())
                )
            )

    def approve_workflow(
        self,
        workflow_id: str,
        approved: bool,
        decided_by: str,
        note: str | None,
    ) -> WorkflowModel:
        with self.session_factory() as session:
            workflow = session.get(WorkflowModel, workflow_id)
            if workflow is None:
                raise ValueError(f"Workflow {workflow_id} was not found.")

            approval_request = session.scalar(
                select(ApprovalRequestModel)
                .where(
                    ApprovalRequestModel.workflow_id == workflow_id,
                    ApprovalRequestModel.status == ApprovalStatus.PENDING.value,
                )
                .order_by(ApprovalRequestModel.requested_at.desc())
            )
            if approval_request is None:
                raise ValueError("No pending approval request was found.")

            approval_request.status = (
                ApprovalStatus.APPROVED.value if approved else ApprovalStatus.REJECTED.value
            )
            approval_request.decided_by = decided_by
            approval_request.decision_note = note
            approval_request.decided_at = utcnow()

            wait_seconds = duration_seconds(
                approval_request.requested_at,
                approval_request.decided_at,
            )
            APPROVAL_WAIT.labels(tool_name=approval_request.tool_name).observe(wait_seconds)

            workflow.status = WorkflowStatus.PENDING.value if approved else WorkflowStatus.CANCELLED.value
            workflow.updated_at = utcnow()
            workflow.completed_at = utcnow() if not approved else None
            session.commit()

            status = ApprovalStatus.APPROVED if approved else ApprovalStatus.REJECTED
            self.event_service.publish(
                workflow_id=workflow.id,
                correlation_id=workflow.correlation_id,
                event_type=EventType.APPROVAL_RECEIVED,
                payload=ApprovalReceivedPayload(
                    approval_request_id=approval_request.id,
                    tool_name=approval_request.tool_name,
                    status=status,
                    decided_by=decided_by,
                    note=note,
                ).model_dump(mode="json"),
            )

            if not approved:
                workflow.error_message = "Approval request was rejected."
                self.event_service.publish(
                    workflow_id=workflow.id,
                    correlation_id=workflow.correlation_id,
                    event_type=EventType.WORKFLOW_FAILED,
                    payload={
                        "status": WorkflowStatus.CANCELLED.value,
                        "classification": "approval",
                        "error_message": "Approval request was rejected.",
                    },
                )
                WORKFLOW_TRANSITIONS.labels(status=WorkflowStatus.CANCELLED.value).inc()

            return self.get_workflow_or_raise(workflow_id)

    def list_pending_workflows(self, limit: int = 20) -> list[WorkflowModel]:
        with self.session_factory() as session:
            return list(
                session.scalars(
                    select(WorkflowModel)
                    .where(WorkflowModel.status.in_([WorkflowStatus.PENDING.value, WorkflowStatus.RUNNING.value]))
                    .order_by(WorkflowModel.created_at.asc())
                    .limit(limit)
                )
            )

    def save_answer(
        self,
        workflow_id: str,
        answer_text: str,
        citations: list[dict[str, str]],
        verifier_summary: str,
    ) -> None:
        with self.session_factory() as session:
            workflow = session.get(WorkflowModel, workflow_id)
            if workflow is None:
                raise ValueError(f"Workflow {workflow_id} was not found.")
            existing_answer = session.scalar(
                select(WorkflowAnswerModel).where(WorkflowAnswerModel.workflow_id == workflow_id)
            )
            if existing_answer is None:
                session.add(
                    WorkflowAnswerModel(
                        workflow_id=workflow_id,
                        answer_text=answer_text,
                        citations=citations,
                        verifier_summary=verifier_summary,
                    )
                )
            else:
                existing_answer.answer_text = answer_text
                existing_answer.citations = citations
                existing_answer.verifier_summary = verifier_summary
            workflow.final_answer_text = answer_text
            workflow.updated_at = utcnow()
            session.commit()
