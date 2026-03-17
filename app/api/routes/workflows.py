from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.api.dependencies import get_runtime
from app.api.schemas import (
    ApprovalRequestResponse,
    RetrievedDocumentResponse,
    ToolInvocationResponse,
    WorkflowAnswerResponse,
    WorkflowApproveRequest,
    WorkflowCreateRequest,
    WorkflowDetailResponse,
    WorkflowErrorResponse,
    WorkflowEventResponse,
    WorkflowStepResponse,
)
from app.application.bootstrap import ApplicationRuntime
from app.infrastructure.models import WorkflowModel

router = APIRouter(prefix="/api/v1/workflows", tags=["workflows"])


def to_workflow_detail(workflow: WorkflowModel) -> WorkflowDetailResponse:
    retrieved_documents = [
        RetrievedDocumentResponse(
            id=record.id,
            document_id=record.document_id,
            title=record.document.title if record.document is not None else "",
            key=record.document.key if record.document is not None else "",
            version=record.document.version if record.document is not None else "",
            source=record.document.source if record.document is not None else "",
            score=record.score,
            excerpt=record.excerpt,
            created_at=record.created_at,
        )
        for record in sorted(workflow.retrieved_documents, key=lambda item: item.created_at)
    ]
    return WorkflowDetailResponse(
        id=workflow.id,
        correlation_id=workflow.correlation_id,
        request_text=workflow.request_text,
        submitted_by=workflow.submitted_by,
        workflow_type=workflow.workflow_type,
        status=workflow.status,
        risk_level=workflow.risk_level,
        request_metadata=workflow.request_metadata,
        final_answer_text=workflow.final_answer_text,
        error_message=workflow.error_message,
        created_at=workflow.created_at,
        updated_at=workflow.updated_at,
        started_at=workflow.started_at,
        completed_at=workflow.completed_at,
        steps=[
            WorkflowStepResponse.model_validate(step)
            for step in sorted(workflow.steps, key=lambda item: item.started_at)
        ],
        retrieved_documents=retrieved_documents,
        tool_invocations=[
            ToolInvocationResponse.model_validate(invocation)
            for invocation in sorted(workflow.tool_invocations, key=lambda item: item.started_at)
        ],
        approval_requests=[
            ApprovalRequestResponse.model_validate(approval)
            for approval in sorted(workflow.approval_requests, key=lambda item: item.requested_at)
        ],
        answer=WorkflowAnswerResponse.model_validate(workflow.answer) if workflow.answer else None,
        errors=[
            WorkflowErrorResponse.model_validate(error)
            for error in sorted(workflow.errors, key=lambda item: item.occurred_at)
        ],
        events=[
            WorkflowEventResponse.model_validate(event)
            for event in sorted(workflow.events, key=lambda item: item.id)
        ],
    )


@router.post("", response_model=WorkflowDetailResponse, status_code=status.HTTP_202_ACCEPTED)
def create_workflow(
    payload: WorkflowCreateRequest,
    runtime: ApplicationRuntime = Depends(get_runtime),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> WorkflowDetailResponse:
    workflow = runtime.workflow_service.create_workflow(
        request_text=payload.request_text,
        submitted_by=payload.submitted_by,
        metadata=payload.metadata,
        idempotency_key=idempotency_key,
    )
    return to_workflow_detail(workflow)


@router.get("/{workflow_id}", response_model=WorkflowDetailResponse)
def get_workflow(
    workflow_id: str,
    runtime: ApplicationRuntime = Depends(get_runtime),
) -> WorkflowDetailResponse:
    workflow = runtime.workflow_service.get_workflow(workflow_id)
    if workflow is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow not found.")
    return to_workflow_detail(workflow)


@router.get("/{workflow_id}/events", response_model=list[WorkflowEventResponse])
def get_workflow_events(
    workflow_id: str,
    runtime: ApplicationRuntime = Depends(get_runtime),
) -> list[WorkflowEventResponse]:
    try:
        events = runtime.workflow_service.list_workflow_events(workflow_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return [WorkflowEventResponse.model_validate(event) for event in events]


@router.post("/{workflow_id}/approve", response_model=WorkflowDetailResponse)
def approve_workflow(
    workflow_id: str,
    payload: WorkflowApproveRequest,
    runtime: ApplicationRuntime = Depends(get_runtime),
) -> WorkflowDetailResponse:
    try:
        workflow = runtime.workflow_service.approve_workflow(
            workflow_id=workflow_id,
            approved=payload.approved,
            decided_by=payload.decided_by,
            note=payload.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return to_workflow_detail(workflow)
