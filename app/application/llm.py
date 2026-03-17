import json
import re
from abc import ABC, abstractmethod
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, Field

from app.domain.enums import RiskLevel, WorkflowType


class Citation(BaseModel):
    document_id: str
    title: str
    version: str
    source: str


class RouteDecision(BaseModel):
    workflow_type: WorkflowType
    risk_level: RiskLevel


class PlannedAction(BaseModel):
    tool_name: str
    payload: dict[str, Any] = Field(default_factory=dict)
    requires_approval: bool = False
    execute_when: str = "always"


class PlanDecision(BaseModel):
    plan_steps: list[str]
    safe_actions: list[PlannedAction]
    risky_actions: list[PlannedAction]


class VerificationDecision(BaseModel):
    answer_text: str
    citations: list[Citation]
    verifier_summary: str


class ChatModel(ABC):
    @abstractmethod
    def route(self, request_text: str) -> RouteDecision:
        raise NotImplementedError

    @abstractmethod
    def plan(self, request_text: str, route_decision: RouteDecision) -> PlanDecision:
        raise NotImplementedError

    @abstractmethod
    def verify(
        self,
        request_text: str,
        workflow_type: WorkflowType,
        retrieved_documents: list[dict[str, Any]],
        tool_results: list[dict[str, Any]],
        analysis: dict[str, Any],
    ) -> VerificationDecision:
        raise NotImplementedError


class MockChatModel(ChatModel):
    def route(self, request_text: str) -> RouteDecision:
        normalized = request_text.lower()
        if any(keyword in normalized for keyword in ["review", "compliance", "провер", "комплаенс", "ревью"]):
            return RouteDecision(workflow_type=WorkflowType.POLICY_REVIEW, risk_level=RiskLevel.HIGH)
        if any(keyword in normalized for keyword in ["ticket", "outdated", "тикет", "устарел", "устарев"]):
            return RouteDecision(
                workflow_type=WorkflowType.KNOWLEDGE_WITH_TICKET,
                risk_level=RiskLevel.MEDIUM,
            )
        return RouteDecision(
            workflow_type=WorkflowType.KNOWLEDGE_SUMMARY,
            risk_level=RiskLevel.LOW,
        )

    def plan(self, request_text: str, route_decision: RouteDecision) -> PlanDecision:
        normalized = request_text.lower()
        safe_actions: list[PlannedAction] = []
        risky_actions: list[PlannedAction] = []

        plan_steps = [
            "Определить тип запроса и выбрать путь выполнения.",
            "Найти подходящие внутренние документы в базе знаний.",
            "Проверить актуальную версию статьи или политики, если это нужно по запросу.",
            "Выполнить внутренние действия, если для них выполнены условия.",
            "Проверить итоговый ответ и убедиться, что он опирается на документы.",
        ]

        if any(
            keyword in normalized
            for keyword in [
                "latest",
                "policy",
                "article",
                "document",
                "knowledge",
                "актуал",
                "политик",
                "стат",
                "документ",
                "баз",
            ]
        ):
            safe_actions.append(
                PlannedAction(
                    tool_name="knowledge_article_lookup",
                    payload={"query": request_text},
                    requires_approval=False,
                )
            )

        if "ticket" in normalized or "тикет" in normalized:
            risky_actions.append(
                PlannedAction(
                    tool_name="ticket_creation",
                    payload={"reason": "Найдена устаревшая внутренняя статья.", "request_text": request_text},
                    requires_approval=True,
                    execute_when="outdated_document",
                )
            )

        if any(keyword in normalized for keyword in ["review", "compliance", "провер", "комплаенс", "ревью"]):
            risky_actions.append(
                PlannedAction(
                    tool_name="policy_review_request",
                    payload={
                        "reason": "По этому запросу не нашлось уверенной внутренней политики.",
                        "request_text": request_text,
                    },
                    requires_approval=True,
                    execute_when="policy_missing",
                )
            )

        return PlanDecision(plan_steps=plan_steps, safe_actions=safe_actions, risky_actions=risky_actions)

    def verify(
        self,
        request_text: str,
        workflow_type: WorkflowType,
        retrieved_documents: list[dict[str, Any]],
        tool_results: list[dict[str, Any]],
        analysis: dict[str, Any],
    ) -> VerificationDecision:
        citations = [
            Citation(
                document_id=document["document_id"],
                title=document["title"],
                version=document["version"],
                source=document["source"],
            )
            for document in retrieved_documents[:3]
        ]
        summary_lines: list[str] = []
        if retrieved_documents:
            primary = retrieved_documents[0]
            summary_lines.append(
                f"Главное подтверждение сейчас дает документ {primary['title']} ({primary['version']})."
            )
        if analysis.get("changes_summary"):
            summary_lines.append(f"Изменения по версии: {analysis['changes_summary']}")
        if analysis.get("outdated_document"):
            summary_lines.append("Связанная статья поддержки выглядит устаревшей относительно актуальной политики.")
        if analysis.get("policy_missing"):
            summary_lines.append("Во внутренней базе не нашлось уверенной политики по этому запросу.")

        executed_actions = [
            result["tool_name"]
            for result in tool_results
            if result.get("status") == "completed" and result["tool_name"] != "knowledge_article_lookup"
        ]
        if executed_actions:
            summary_lines.append(f"Выполненные действия: {', '.join(executed_actions)}.")

        if workflow_type == WorkflowType.KNOWLEDGE_WITH_TICKET and analysis.get("outdated_document"):
            answer = (
                "Актуальная SLA-политика найдена и сравнена с прошлой версией. "
                "Статья для поддержки устарела относительно текущей политики, и нужное дальнейшее действие подготовлено."
            )
        elif workflow_type == WorkflowType.POLICY_REVIEW and analysis.get("policy_missing"):
            answer = (
                "Я не нашел внутреннюю политику, которая уверенно отвечает на этот запрос. "
                "Поэтому был создан запрос на проверку политики, потому что база знаний по этой теме выглядит неполной."
            )
        else:
            answer = (
                "Я нашел подходящие внутренние документы и собрал короткий ответ на их основе."
            )

        return VerificationDecision(
            answer_text=f"{answer}\n\nЗапрос: {request_text}\n\nПодтверждения:\n- " + "\n- ".join(summary_lines),
            citations=citations,
            verifier_summary="Ответ проверен по найденным документам и результатам вызова инструментов.",
        )


class OpenAICompatibleChatModel(ChatModel):
    def __init__(self, api_key: str, base_url: str, model: str) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.client = httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=20.0,
        )

    def route(self, request_text: str) -> RouteDecision:
        prompt = (
            "Определи тип workflow. Ответь JSON-объектом с ключами workflow_type и risk_level. "
            "workflow_type должен быть одним из knowledge_summary, knowledge_with_ticket, policy_review. "
            "risk_level должен быть одним из low, medium, high.\n\n"
            f"Запрос: {request_text}"
        )
        return self._call_model(prompt, RouteDecision)

    def plan(self, request_text: str, route_decision: RouteDecision) -> PlanDecision:
        prompt = (
            "Построй план для этого workflow. Ответь JSON-объектом с ключами plan_steps, safe_actions, risky_actions. "
            "В каждом действии должны быть tool_name, payload, requires_approval, execute_when. "
            "Разрешенные инструменты: knowledge_article_lookup, ticket_creation, policy_review_request.\n\n"
            f"Тип workflow: {route_decision.workflow_type.value}\n"
            f"Запрос: {request_text}"
        )
        return self._call_model(prompt, PlanDecision)

    def verify(
        self,
        request_text: str,
        workflow_type: WorkflowType,
        retrieved_documents: list[dict[str, Any]],
        tool_results: list[dict[str, Any]],
        analysis: dict[str, Any],
    ) -> VerificationDecision:
        prompt = (
            "Подготовь финальный ответ с опорой на документы. Ответь JSON-объектом с ключами "
            "answer_text, citations, verifier_summary. В каждой citation должны быть document_id, title, version, source.\n\n"
            f"Тип workflow: {workflow_type.value}\n"
            f"Запрос: {request_text}\n"
            f"Найденные документы: {json.dumps(retrieved_documents, ensure_ascii=False)}\n"
            f"Результаты инструментов: {json.dumps(tool_results, ensure_ascii=False)}\n"
            f"Анализ: {json.dumps(analysis, ensure_ascii=False)}"
        )
        return self._call_model(prompt, VerificationDecision)

    def _call_model(self, prompt: str, response_model: type["ResponseModelT"]) -> "ResponseModelT":
        response = self.client.post(
            "/chat/completions",
            json={
                "model": self.model,
                "messages": [
                    {"role": "system", "content": "Return JSON only."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0,
            },
        )
        response.raise_for_status()
        message = response.json()["choices"][0]["message"]["content"]
        payload = _extract_json(message)
        return response_model.model_validate(payload)


def _extract_json(raw_text: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", raw_text, re.DOTALL)
    if not match:
        raise ValueError("Model response did not contain JSON.")
    return json.loads(match.group(0))


ResponseModelT = TypeVar("ResponseModelT", bound=BaseModel)
