from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

from app.domain.enums import ApprovalStatus, EventType, ToolInvocationStatus, WorkflowStatus


def utcnow() -> datetime:
    return datetime.now(UTC)


class EventEnvelope(BaseModel):
    event_id: str = Field(default_factory=lambda: str(uuid4()))
    event_type: EventType
    workflow_id: str
    correlation_id: str
    occurred_at: datetime = Field(default_factory=utcnow)
    payload: dict[str, Any]


class WorkflowLifecyclePayload(BaseModel):
    status: WorkflowStatus
    workflow_type: str | None = None
    request_text: str | None = None


class PlanPayload(BaseModel):
    workflow_type: str
    plan_steps: list[str]
    safe_actions: list[str]
    risky_actions: list[str]


class RetrievalDocumentPayload(BaseModel):
    document_id: str
    title: str
    version: str
    score: float
    excerpt: str


class RetrievalCompletedPayload(BaseModel):
    documents: list[RetrievalDocumentPayload]


class ToolInvocationRequestedPayload(BaseModel):
    invocation_id: str
    tool_name: str
    status: ToolInvocationStatus
    payload: dict[str, Any]


class ToolInvocationCompletedPayload(BaseModel):
    invocation_id: str
    tool_name: str
    status: ToolInvocationStatus
    result: dict[str, Any]


class ApprovalRequiredPayload(BaseModel):
    approval_request_id: str
    tool_name: str
    status: ApprovalStatus
    reason: str
    payload: dict[str, Any]


class ApprovalReceivedPayload(BaseModel):
    approval_request_id: str
    tool_name: str
    status: ApprovalStatus
    decided_by: str
    note: str | None = None


class WorkflowCompletedPayload(BaseModel):
    status: WorkflowStatus
    answer_preview: str
    citations: list[dict[str, Any]]


class WorkflowFailedPayload(BaseModel):
    status: WorkflowStatus
    classification: str
    error_message: str

