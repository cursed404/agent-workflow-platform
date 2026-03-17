from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.domain.enums import EventType
from app.domain.events import EventEnvelope
from app.infrastructure.broker import KafkaEventBus
from app.infrastructure.logging import get_logger
from app.infrastructure.models import WorkflowEventModel
from app.infrastructure.redis import RedisStore

logger = get_logger(__name__)


class WorkflowEventService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        event_bus: KafkaEventBus,
        redis_store: RedisStore,
    ) -> None:
        self.session_factory = session_factory
        self.event_bus = event_bus
        self.redis_store = redis_store

    def publish(
        self,
        workflow_id: str,
        correlation_id: str,
        event_type: EventType,
        payload: dict[str, Any],
    ) -> EventEnvelope:
        envelope = EventEnvelope(
            event_type=event_type,
            workflow_id=workflow_id,
            correlation_id=correlation_id,
            payload=payload,
        )
        with self.session_factory() as session:
            session.add(
                WorkflowEventModel(
                    workflow_id=workflow_id,
                    event_id=envelope.event_id,
                    event_type=envelope.event_type.value,
                    correlation_id=correlation_id,
                    payload=envelope.payload,
                    created_at=envelope.occurred_at,
                )
            )
            session.commit()
        self.redis_store.append_event(workflow_id=workflow_id, payload=envelope.model_dump(mode="json"))
        try:
            self.event_bus.publish(envelope)
        except Exception as exc:
            logger.warning(
                "event_publish_failed",
                workflow_id=workflow_id,
                event_type=event_type.value,
                error=str(exc),
            )
        return envelope

    def publish_dead_letter(
        self,
        workflow_id: str,
        correlation_id: str,
        payload: dict[str, Any],
    ) -> None:
        envelope = EventEnvelope(
            event_type=EventType.WORKFLOW_FAILED,
            workflow_id=workflow_id,
            correlation_id=correlation_id,
            payload=payload,
        )
        try:
            self.event_bus.publish_dead_letter(envelope)
        except Exception as exc:
            logger.warning("dead_letter_publish_failed", workflow_id=workflow_id, error=str(exc))
