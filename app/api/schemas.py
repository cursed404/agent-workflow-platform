from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class WorkflowCreateRequest(BaseModel):
    request_text: str
    submitted_by: str = "demo.user"
    metadata: dict[str, Any] = Field(default_factory=dict)


class WorkflowApproveRequest(BaseModel):
    approved: bool
    decided_by: str
    note: str | None = None


class DocumentCreateRequest(BaseModel):
    key: str
    title: str
    source: str
    category: str
    version: str
    body: str
    tags: list[str] = Field(default_factory=list)
    attributes: dict[str, str] = Field(default_factory=dict)
    published_at: datetime
    previous_document_id: str | None = None


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    key: str
    title: str
    source: str
    category: str
    version: str
    body: str
    tags: list[str]
    attributes: dict[str, str]
    published_at: datetime
    previous_document_id: str | None
    created_at: datetime


class ToolResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    description: str
    requires_approval: bool
    enabled: bool
    input_schema: dict[str, str]
    created_at: datetime


class WorkflowStepResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    status: str
    attempt: int
    input_payload: dict[str, Any]
    output_payload: dict[str, Any]
    started_at: datetime
    completed_at: datetime | None


class RetrievedDocumentResponse(BaseModel):
    id: str
    document_id: str
    title: str
    key: str
    version: str
    source: str
    score: float
    excerpt: str
    created_at: datetime


class ToolInvocationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    tool_name: str
    step_name: str
    status: str
    requires_approval: bool
    attempt: int
    request_payload: dict[str, Any]
    response_payload: dict[str, Any]
    error_message: str | None
    started_at: datetime
    completed_at: datetime | None


class ApprovalRequestResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    tool_name: str
    status: str
    reason: str
    requested_payload: dict[str, Any]
    decision_note: str | None
    decided_by: str | None
    requested_at: datetime
    decided_at: datetime | None


class WorkflowAnswerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    answer_text: str
    citations: list[dict[str, Any]]
    verifier_summary: str
    created_at: datetime


class WorkflowErrorResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    classification: str
    error_type: str
    retryable: bool
    message: str
    details: dict[str, Any]
    occurred_at: datetime


class WorkflowEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_id: str
    event_type: str
    correlation_id: str
    payload: dict[str, Any]
    created_at: datetime


class WorkflowDetailResponse(BaseModel):
    id: str
    correlation_id: str
    request_text: str
    submitted_by: str
    workflow_type: str | None
    status: str
    risk_level: str
    request_metadata: dict[str, Any]
    final_answer_text: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    steps: list[WorkflowStepResponse]
    retrieved_documents: list[RetrievedDocumentResponse]
    tool_invocations: list[ToolInvocationResponse]
    approval_requests: list[ApprovalRequestResponse]
    answer: WorkflowAnswerResponse | None
    errors: list[WorkflowErrorResponse]
    events: list[WorkflowEventResponse]
