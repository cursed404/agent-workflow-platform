import time

from app.application.bootstrap import build_runtime
from app.application.graph import WorkflowEngine
from app.domain.enums import EventType
from app.domain.events import EventEnvelope
from app.infrastructure.broker import iter_consumer_messages
from app.infrastructure.logging import get_logger

logger = get_logger(__name__)


def main() -> None:
    runtime = build_runtime()
    engine = WorkflowEngine(
        settings=runtime.settings,
        session_factory=runtime.session_factory,
        chat_model=runtime.chat_model,
        retriever=runtime.retriever,
        tool_service=runtime.tool_service,
        event_service=runtime.event_service,
    )

    while True:
        try:
            consumer = runtime.event_bus.build_consumer(group_id=runtime.settings.kafka_consumer_group)
            while True:
                saw_message = False
                for payload in iter_consumer_messages(consumer):
                    saw_message = True
                    envelope = EventEnvelope.model_validate(payload)
                    if envelope.event_type not in {
                        EventType.WORKFLOW_CREATED,
                        EventType.APPROVAL_RECEIVED,
                    }:
                        continue
                    logger.info(
                        "workflow_event_consumed",
                        workflow_id=envelope.workflow_id,
                        event_type=envelope.event_type.value,
                    )
                    engine.process_workflow(envelope.workflow_id)

                if not saw_message:
                    # Это страховка на случай, если событие потерялось или воркер перезапустился.
                    for workflow in runtime.workflow_service.list_pending_workflows(limit=10):
                        engine.process_workflow(workflow.id)
                    time.sleep(runtime.settings.workflow_recovery_interval_seconds)
        except Exception as exc:
            logger.warning("worker_loop_failed", error=str(exc))
            time.sleep(3)


if __name__ == "__main__":
    main()
