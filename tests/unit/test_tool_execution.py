from sqlalchemy import select

from app.infrastructure.models import TicketModel


def test_ticket_creation_retries_once_and_succeeds(runtime):
    workflow = runtime.workflow_service.create_workflow(
        request_text="Создай тикет, если найдется устаревшая статья.",
        submitted_by="unit.test",
        metadata={},
        idempotency_key="unit-ticket",
    )

    result = runtime.tool_service.execute_action(
        workflow_id=workflow.id,
        correlation_id=workflow.correlation_id,
        step_name="risky_executor",
        tool_name="ticket_creation",
        payload={
            "title": "Тикет с повтором",
            "body": "Путь с искусственным повтором.",
            "simulate_transient_failure": True,
        },
    )

    assert result["status"] == "completed"
    with runtime.session_factory() as session:
        tickets = list(session.scalars(select(TicketModel).where(TicketModel.workflow_id == workflow.id)))
    assert len(tickets) == 1
    assert tickets[0].title == "Тикет с повтором"
