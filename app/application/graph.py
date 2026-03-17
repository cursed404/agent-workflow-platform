from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, TypedDict, cast

from langgraph.graph import END, START, StateGraph
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.application.event_service import WorkflowEventService
from app.application.llm import ChatModel, PlanDecision, VerificationDecision
from app.application.metrics import WORKFLOW_LATENCY, WORKFLOW_TRANSITIONS
from app.application.retrieval import KnowledgeRetriever
from app.application.tools import ToolService
from app.domain.enums import ApprovalStatus, EventType, StepStatus, WorkflowStatus, WorkflowType
from app.domain.events import (
    ApprovalRequiredPayload,
    PlanPayload,
    RetrievalCompletedPayload,
    RetrievalDocumentPayload,
    WorkflowCompletedPayload,
    WorkflowFailedPayload,
    WorkflowLifecyclePayload,
)
from app.domain.exceptions import VerificationError, WorkflowError
from app.infrastructure.logging import get_logger
from app.infrastructure.models import (
    ApprovalRequestModel,
    RetrievedDocumentModel,
    WorkflowAnswerModel,
    WorkflowErrorModel,
    WorkflowModel,
    WorkflowStepModel,
)
from app.settings import Settings

logger = get_logger(__name__)


def utcnow() -> datetime:
    return datetime.now(UTC)


def normalize_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def duration_seconds(started_at: datetime | None, completed_at: datetime | None) -> float:
    normalized_completed = normalize_datetime(completed_at)
    normalized_started = normalize_datetime(started_at)
    if normalized_completed is None or normalized_started is None:
        return 0.0
    return (normalized_completed - normalized_started).total_seconds()


class WorkflowState(TypedDict, total=False):
    workflow_id: str
    correlation_id: str
    request_text: str
    request_metadata: dict[str, Any]
    workflow_type: str
    risk_level: str
    plan_steps: list[str]
    safe_actions: list[dict[str, Any]]
    risky_actions: list[dict[str, Any]]
    eligible_risky_actions: list[dict[str, Any]]
    retrieved_documents: list[dict[str, Any]]
    tool_results: list[dict[str, Any]]
    analysis: dict[str, Any]
    awaiting_approval: bool
    approved: bool
    cancelled: bool
    final_answer: str
    citations: list[dict[str, Any]]
    verifier_summary: str


class WorkflowEngine:
    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        chat_model: ChatModel,
        retriever: KnowledgeRetriever,
        tool_service: ToolService,
        event_service: WorkflowEventService,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.chat_model = chat_model
        self.retriever = retriever
        self.tool_service = tool_service
        self.event_service = event_service
        self.graph = self._build_graph().compile()

    def process_workflow(self, workflow_id: str) -> None:
        # Один и тот же workflow могут одновременно поднять и событие, и фоновая проверка, поэтому здесь нужна блокировка.
        if not self.tool_service.redis_store.acquire_workflow_lock(
            workflow_id=workflow_id,
            ttl_seconds=self.settings.workflow_lock_ttl_seconds,
        ):
            logger.info("workflow_locked", workflow_id=workflow_id)
            return

        try:
            workflow = self._load_workflow(workflow_id)
            if workflow is None:
                return
            if workflow.status in {
                WorkflowStatus.COMPLETED.value,
                WorkflowStatus.FAILED.value,
                WorkflowStatus.CANCELLED.value,
            }:
                return

            self._mark_running(workflow_id=workflow.id, correlation_id=workflow.correlation_id)
            state: WorkflowState = {
                "workflow_id": workflow.id,
                "correlation_id": workflow.correlation_id,
                "request_text": workflow.request_text,
                "request_metadata": workflow.request_metadata,
                "workflow_type": workflow.workflow_type or "",
                "risk_level": workflow.risk_level,
                "tool_results": [],
                "analysis": {},
            }
            result = cast(WorkflowState, self.graph.invoke(cast(Any, state)))

            if result.get("cancelled"):
                self._mark_cancelled(workflow_id=workflow.id)
                return
            if result.get("awaiting_approval"):
                return

            final_answer = result.get("final_answer")
            citations = result.get("citations", [])
            verifier_summary = result.get("verifier_summary", "")
            if not final_answer or not citations:
                raise VerificationError("Workflow finished without a grounded answer and citations.")

            self._mark_completed(
                workflow_id=workflow.id,
                correlation_id=workflow.correlation_id,
                workflow_type=result.get("workflow_type") or workflow.workflow_type or "unknown",
                final_answer=final_answer,
                citations=citations,
                verifier_summary=verifier_summary,
            )
        except WorkflowError as exc:
            workflow = self._load_workflow(workflow_id)
            correlation_id = workflow.correlation_id if workflow is not None else workflow_id
            self._mark_failed(
                workflow_id=workflow_id,
                correlation_id=correlation_id,
                classification=exc.classification.value,
                error_type=type(exc).__name__,
                message=exc.message,
                retryable=exc.classification.value == "recoverable",
            )
            self.event_service.publish_dead_letter(
                workflow_id=workflow_id,
                correlation_id=correlation_id,
                payload={"error_type": type(exc).__name__, "message": exc.message},
            )
            raise
        except Exception as exc:
            workflow = self._load_workflow(workflow_id)
            correlation_id = workflow.correlation_id if workflow is not None else workflow_id
            self._mark_failed(
                workflow_id=workflow_id,
                correlation_id=correlation_id,
                classification="non_recoverable",
                error_type=type(exc).__name__,
                message=str(exc),
                retryable=False,
            )
            self.event_service.publish_dead_letter(
                workflow_id=workflow_id,
                correlation_id=correlation_id,
                payload={"error_type": type(exc).__name__, "message": str(exc)},
            )
            raise
        finally:
            self.tool_service.redis_store.release_workflow_lock(workflow_id)

    def _build_graph(self) -> StateGraph:
        graph = StateGraph(WorkflowState)
        graph.add_node("router", self._router_node)
        graph.add_node("planner", self._planner_node)
        graph.add_node("retriever", self._retriever_node)
        graph.add_node("safe_executor", self._safe_executor_node)
        graph.add_node("approval_gate", self._approval_gate_node)
        graph.add_node("risky_executor", self._risky_executor_node)
        graph.add_node("verifier", self._verifier_node)
        graph.add_edge(START, "router")
        graph.add_edge("router", "planner")
        graph.add_edge("planner", "retriever")
        graph.add_edge("retriever", "safe_executor")
        graph.add_edge("safe_executor", "approval_gate")
        graph.add_conditional_edges(
            "approval_gate",
            self._approval_decision,
            {
                "awaiting_approval": END,
                "approved": "risky_executor",
                "skip": "verifier",
                "cancelled": END,
            },
        )
        graph.add_edge("risky_executor", "verifier")
        graph.add_edge("verifier", END)
        return graph

    def _approval_decision(self, state: WorkflowState) -> str:
        if state.get("cancelled"):
            return "cancelled"
        if state.get("awaiting_approval"):
            return "awaiting_approval"
        if state.get("approved") and state.get("eligible_risky_actions"):
            return "approved"
        return "skip"

    def _router_node(self, state: WorkflowState) -> WorkflowState:
        def operation() -> WorkflowState:
            decision = self.chat_model.route(state["request_text"])
            with self.session_factory() as session:
                workflow = session.get(WorkflowModel, state["workflow_id"])
                if workflow is not None:
                    workflow.workflow_type = decision.workflow_type.value
                    workflow.risk_level = decision.risk_level.value
                    workflow.updated_at = utcnow()
                    session.commit()
            return {
                "workflow_type": decision.workflow_type.value,
                "risk_level": decision.risk_level.value,
            }

        return self._tracked_step(
            workflow_id=state["workflow_id"],
            step_name="router",
            input_payload={"request_text": state["request_text"]},
            operation=operation,
        )

    def _planner_node(self, state: WorkflowState) -> WorkflowState:
        def operation() -> WorkflowState:
            route = self.chat_model.route(state["request_text"])
            plan: PlanDecision = self.chat_model.plan(state["request_text"], route)
            self.event_service.publish(
                workflow_id=state["workflow_id"],
                correlation_id=state["correlation_id"],
                event_type=EventType.WORKFLOW_PLANNED,
                payload=PlanPayload(
                    workflow_type=route.workflow_type.value,
                    plan_steps=plan.plan_steps,
                    safe_actions=[action.tool_name for action in plan.safe_actions],
                    risky_actions=[action.tool_name for action in plan.risky_actions],
                ).model_dump(mode="json"),
            )
            return {
                "plan_steps": plan.plan_steps,
                "safe_actions": [action.model_dump(mode="json") for action in plan.safe_actions],
                "risky_actions": [action.model_dump(mode="json") for action in plan.risky_actions],
                "workflow_type": route.workflow_type.value,
            }

        return self._tracked_step(
            workflow_id=state["workflow_id"],
            step_name="planner",
            input_payload={"workflow_type": state.get("workflow_type", "")},
            operation=operation,
        )

    def _retriever_node(self, state: WorkflowState) -> WorkflowState:
        def operation() -> WorkflowState:
            with self.session_factory() as session:
                hits = self.retriever.search(session=session, query=state["request_text"], limit=5)
                session.execute(
                    delete(RetrievedDocumentModel).where(
                        RetrievedDocumentModel.workflow_id == state["workflow_id"]
                    )
                )
                retrieved_payload: list[dict[str, Any]] = []
                for hit in hits:
                    session.add(
                        RetrievedDocumentModel(
                            workflow_id=state["workflow_id"],
                            document_id=hit.document.id,
                            score=hit.score,
                            excerpt=hit.excerpt,
                        )
                    )
                    retrieved_payload.append(
                        {
                            "document_id": hit.document.id,
                            "key": hit.document.key,
                            "title": hit.document.title,
                            "version": hit.document.version,
                            "source": hit.document.source,
                            "score": round(hit.score, 4),
                            "keyword_overlap": hit.keyword_overlap,
                            "excerpt": hit.excerpt,
                        }
                    )
                session.commit()

            # Слабые совпадения не считаем хорошим результатом, иначе сценарий с отсутствующей политикой не сработает.
            strong_matches = [
                document
                for document in retrieved_payload
                if document["score"] >= 0.35 and document["keyword_overlap"] >= 2
            ]
            analysis = dict(state.get("analysis", {}))
            analysis["policy_missing"] = len(strong_matches) == 0
            self.event_service.publish(
                workflow_id=state["workflow_id"],
                correlation_id=state["correlation_id"],
                event_type=EventType.RETRIEVAL_COMPLETED,
                payload=RetrievalCompletedPayload(
                    documents=[
                        RetrievalDocumentPayload(
                            document_id=document["document_id"],
                            title=document["title"],
                            version=document["version"],
                            score=document["score"],
                            excerpt=document["excerpt"],
                        )
                        for document in retrieved_payload
                    ]
                ).model_dump(mode="json"),
            )
            return {"retrieved_documents": retrieved_payload, "analysis": analysis}

        return self._tracked_step(
            workflow_id=state["workflow_id"],
            step_name="retriever",
            input_payload={"query": state["request_text"]},
            operation=operation,
        )

    def _safe_executor_node(self, state: WorkflowState) -> WorkflowState:
        def operation() -> WorkflowState:
            safe_actions = state.get("safe_actions", [])
            if not safe_actions:
                return {
                    "tool_results": state.get("tool_results", []),
                    "analysis": dict(state.get("analysis", {})),
                }

            tool_results = list(state.get("tool_results", []))
            analysis = dict(state.get("analysis", {}))
            for action in safe_actions:
                payload = dict(action["payload"])
                payload.update(state.get("request_metadata", {}))
                result = self.tool_service.execute_action(
                    workflow_id=state["workflow_id"],
                    correlation_id=state["correlation_id"],
                    step_name="safe_executor",
                    tool_name=action["tool_name"],
                    payload=payload,
                )
                tool_results.append(result)
                latest_document = result["result"].get("latest_document")
                if latest_document is not None:
                    analysis["latest_document_id"] = latest_document["document_id"]
                changes_summary = result["result"].get("changes_summary")
                if changes_summary:
                    analysis["changes_summary"] = changes_summary
                outdated_related = result["result"].get("outdated_related_documents", [])
                analysis["outdated_document"] = bool(outdated_related)
                analysis["outdated_related_documents"] = outdated_related
            return {"tool_results": tool_results, "analysis": analysis}

        return self._tracked_step(
            workflow_id=state["workflow_id"],
            step_name="safe_executor",
            input_payload={"safe_actions": state.get("safe_actions", [])},
            operation=operation,
        )

    def _approval_gate_node(self, state: WorkflowState) -> WorkflowState:
        def operation() -> WorkflowState:
            analysis = dict(state.get("analysis", {}))
            eligible_actions = [
                action for action in state.get("risky_actions", []) if self._condition_matches(action, analysis)
            ]
            if not eligible_actions:
                return {"eligible_risky_actions": [], "approved": False, "awaiting_approval": False}

            with self.session_factory() as session:
                approval_request = session.scalar(
                    select(ApprovalRequestModel)
                    .where(ApprovalRequestModel.workflow_id == state["workflow_id"])
                    .order_by(ApprovalRequestModel.requested_at.desc())
                )
                workflow = session.get(WorkflowModel, state["workflow_id"])
                if workflow is None:
                    raise ValueError(f"Workflow {state['workflow_id']} was not found.")

                action = eligible_actions[0]
                # Не создаем подтверждение повторно, если workflow уже был на паузе.
                if approval_request is None:
                    approval_request = ApprovalRequestModel(
                        workflow_id=state["workflow_id"],
                        tool_name=action["tool_name"],
                        reason=f"Для {action['tool_name']} нужно ручное подтверждение.",
                        requested_payload=action["payload"],
                    )
                    workflow.status = WorkflowStatus.WAITING_FOR_APPROVAL.value
                    workflow.updated_at = utcnow()
                    session.add(approval_request)
                    session.commit()
                    self.event_service.publish(
                        workflow_id=state["workflow_id"],
                        correlation_id=state["correlation_id"],
                        event_type=EventType.APPROVAL_REQUIRED,
                        payload=ApprovalRequiredPayload(
                            approval_request_id=approval_request.id,
                            tool_name=approval_request.tool_name,
                            status=ApprovalStatus.PENDING,
                            reason=approval_request.reason,
                            payload=approval_request.requested_payload,
                        ).model_dump(mode="json"),
                    )
                    WORKFLOW_TRANSITIONS.labels(status=WorkflowStatus.WAITING_FOR_APPROVAL.value).inc()
                    return {"eligible_risky_actions": eligible_actions, "awaiting_approval": True}

                if approval_request.status == ApprovalStatus.PENDING.value:
                    return {"eligible_risky_actions": eligible_actions, "awaiting_approval": True}
                if approval_request.status == ApprovalStatus.REJECTED.value:
                    return {"eligible_risky_actions": eligible_actions, "cancelled": True}
                return {"eligible_risky_actions": eligible_actions, "approved": True}

        return self._tracked_step(
            workflow_id=state["workflow_id"],
            step_name="approval_gate",
            input_payload={"risky_actions": state.get("risky_actions", [])},
            operation=operation,
        )

    def _risky_executor_node(self, state: WorkflowState) -> WorkflowState:
        def operation() -> WorkflowState:
            tool_results = list(state.get("tool_results", []))
            analysis = dict(state.get("analysis", {}))
            for action in state.get("eligible_risky_actions", []):
                payload = dict(action["payload"])
                payload.update(state.get("request_metadata", {}))
                if action["tool_name"] == "ticket_creation":
                    payload.setdefault("title", "Проверить устаревшую SLA-статью")
                    payload.setdefault(
                        "body",
                        "Черновик создан, потому что статья поддержки старее актуальной версии политики.",
                    )
                if action["tool_name"] == "policy_review_request":
                    payload.setdefault("title", "Не хватает внутренней политики по теме")
                    payload.setdefault(
                        "reason",
                        "Во время поиска не нашлось подходящей внутренней политики.",
                    )
                result = self.tool_service.execute_action(
                    workflow_id=state["workflow_id"],
                    correlation_id=state["correlation_id"],
                    step_name="risky_executor",
                    tool_name=action["tool_name"],
                    payload=payload,
                )
                tool_results.append(result)
                analysis["last_risky_action"] = action["tool_name"]
            return {"tool_results": tool_results, "analysis": analysis}

        return self._tracked_step(
            workflow_id=state["workflow_id"],
            step_name="risky_executor",
            input_payload={"eligible_risky_actions": state.get("eligible_risky_actions", [])},
            operation=operation,
        )

    def _verifier_node(self, state: WorkflowState) -> WorkflowState:
        def operation() -> WorkflowState:
            verification: VerificationDecision = self.chat_model.verify(
                request_text=state["request_text"],
                workflow_type=WorkflowType(
                    state.get("workflow_type", WorkflowType.KNOWLEDGE_SUMMARY.value)
                ),
                retrieved_documents=state.get("retrieved_documents", []),
                tool_results=state.get("tool_results", []),
                analysis=state.get("analysis", {}),
            )
            if not verification.citations:
                raise VerificationError("Verifier did not produce citations.")
            return {
                "final_answer": verification.answer_text,
                "citations": [citation.model_dump(mode="json") for citation in verification.citations],
                "verifier_summary": verification.verifier_summary,
            }

        return self._tracked_step(
            workflow_id=state["workflow_id"],
            step_name="verifier",
            input_payload={"tool_results": state.get("tool_results", [])},
            operation=operation,
        )

    def _tracked_step(
        self,
        workflow_id: str,
        step_name: str,
        input_payload: dict[str, Any],
        operation,
    ) -> WorkflowState:
        # Каждый шаг пишем отдельно, чтобы потом было видно, где именно все сломалось
        step_id = self._create_step(workflow_id=workflow_id, step_name=step_name, input_payload=input_payload)
        try:
            result = operation()
        except Exception as exc:
            self._finish_step(step_id=step_id, status=StepStatus.FAILED.value, output_payload={"error": str(exc)})
            raise
        self._finish_step(step_id=step_id, status=StepStatus.COMPLETED.value, output_payload=result)
        return result

    def _create_step(self, workflow_id: str, step_name: str, input_payload: dict[str, Any]) -> str:
        with self.session_factory() as session:
            attempt = (
                session.scalar(
                    select(func.count(WorkflowStepModel.id)).where(
                        WorkflowStepModel.workflow_id == workflow_id,
                        WorkflowStepModel.name == step_name,
                    )
                )
                or 0
            ) + 1
            step = WorkflowStepModel(
                workflow_id=workflow_id,
                name=step_name,
                attempt=attempt,
                input_payload=input_payload,
            )
            session.add(step)
            session.commit()
            session.refresh(step)
            return step.id

    def _finish_step(self, step_id: str, status: str, output_payload: dict[str, Any]) -> None:
        with self.session_factory() as session:
            step = session.get(WorkflowStepModel, step_id)
            if step is None:
                return
            step.status = status
            step.output_payload = output_payload
            step.completed_at = utcnow()
            session.commit()

    def _load_workflow(self, workflow_id: str) -> WorkflowModel | None:
        with self.session_factory() as session:
            return session.get(WorkflowModel, workflow_id)

    def _mark_running(self, workflow_id: str, correlation_id: str) -> None:
        with self.session_factory() as session:
            workflow = session.get(WorkflowModel, workflow_id)
            if workflow is None:
                return
            if workflow.started_at is None:
                workflow.started_at = utcnow()
            workflow.status = WorkflowStatus.RUNNING.value
            workflow.updated_at = utcnow()
            session.commit()
        WORKFLOW_TRANSITIONS.labels(status=WorkflowStatus.RUNNING.value).inc()
        self.event_service.publish(
            workflow_id=workflow_id,
            correlation_id=correlation_id,
            event_type=EventType.WORKFLOW_STARTED,
            payload=WorkflowLifecyclePayload(status=WorkflowStatus.RUNNING).model_dump(mode="json"),
        )

    def _mark_completed(
        self,
        workflow_id: str,
        correlation_id: str,
        workflow_type: str,
        final_answer: str,
        citations: list[dict[str, Any]],
        verifier_summary: str,
    ) -> None:
        with self.session_factory() as session:
            workflow = session.get(WorkflowModel, workflow_id)
            if workflow is None:
                return
            workflow.status = WorkflowStatus.COMPLETED.value
            workflow.updated_at = utcnow()
            workflow.completed_at = utcnow()
            workflow.final_answer_text = final_answer
            # Короткий итог держим прямо в workflow, а подробный ответ с цитатами храним отдельно
            answer = session.scalar(
                select(WorkflowAnswerModel).where(WorkflowAnswerModel.workflow_id == workflow_id)
            )
            if answer is None:
                session.add(
                    WorkflowAnswerModel(
                        workflow_id=workflow_id,
                        answer_text=final_answer,
                        citations=citations,
                        verifier_summary=verifier_summary,
                    )
                )
            else:
                answer.answer_text = final_answer
                answer.citations = citations
                answer.verifier_summary = verifier_summary
            session.commit()
            duration = duration_seconds(workflow.started_at or workflow.created_at, workflow.completed_at)
        WORKFLOW_TRANSITIONS.labels(status=WorkflowStatus.COMPLETED.value).inc()
        WORKFLOW_LATENCY.labels(
            status=WorkflowStatus.COMPLETED.value,
            workflow_type=workflow_type,
        ).observe(duration)
        self.event_service.publish(
            workflow_id=workflow_id,
            correlation_id=correlation_id,
            event_type=EventType.WORKFLOW_COMPLETED,
            payload=WorkflowCompletedPayload(
                status=WorkflowStatus.COMPLETED,
                answer_preview=final_answer[:200],
                citations=citations,
            ).model_dump(mode="json"),
        )

    def _mark_failed(
        self,
        workflow_id: str,
        correlation_id: str,
        classification: str,
        error_type: str,
        message: str,
        retryable: bool,
    ) -> None:
        with self.session_factory() as session:
            workflow = session.get(WorkflowModel, workflow_id)
            if workflow is None:
                return
            workflow.status = WorkflowStatus.FAILED.value
            workflow.error_message = message
            workflow.updated_at = utcnow()
            workflow.completed_at = utcnow()
            session.add(
                WorkflowErrorModel(
                    workflow_id=workflow_id,
                    classification=classification,
                    error_type=error_type,
                    retryable=retryable,
                    message=message,
                    details={},
                )
            )
            session.commit()
            duration = duration_seconds(workflow.started_at or workflow.created_at, workflow.completed_at)
            workflow_type = workflow.workflow_type or "unknown"
        WORKFLOW_TRANSITIONS.labels(status=WorkflowStatus.FAILED.value).inc()
        WORKFLOW_LATENCY.labels(status=WorkflowStatus.FAILED.value, workflow_type=workflow_type).observe(duration)
        self.event_service.publish(
            workflow_id=workflow_id,
            correlation_id=correlation_id,
            event_type=EventType.WORKFLOW_FAILED,
            payload=WorkflowFailedPayload(
                status=WorkflowStatus.FAILED,
                classification=classification,
                error_message=message,
            ).model_dump(mode="json"),
        )

    def _mark_cancelled(self, workflow_id: str) -> None:
        with self.session_factory() as session:
            workflow = session.get(WorkflowModel, workflow_id)
            if workflow is None:
                return
            workflow.status = WorkflowStatus.CANCELLED.value
            workflow.updated_at = utcnow()
            workflow.completed_at = utcnow()
            session.commit()
        WORKFLOW_TRANSITIONS.labels(status=WorkflowStatus.CANCELLED.value).inc()

    def _condition_matches(self, action: dict[str, Any], analysis: dict[str, Any]) -> bool:
        condition = action.get("execute_when", "always")
        if condition == "always":
            return True
        if condition == "outdated_document":
            return bool(analysis.get("outdated_document"))
        if condition == "policy_missing":
            return bool(analysis.get("policy_missing"))
        return False
