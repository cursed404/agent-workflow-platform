import json
from collections.abc import Iterator

from kafka import KafkaConsumer, KafkaProducer

from app.domain.events import EventEnvelope


class KafkaEventBus:
    def __init__(self, bootstrap_servers: str, workflow_topic: str, dlq_topic: str) -> None:
        self.bootstrap_servers = bootstrap_servers
        self.workflow_topic = workflow_topic
        self.dlq_topic = dlq_topic
        self._producer: KafkaProducer | None = None

    def _build_producer(self) -> KafkaProducer:
        return KafkaProducer(
            bootstrap_servers=self.bootstrap_servers,
            value_serializer=lambda value: json.dumps(value).encode("utf-8"),
            request_timeout_ms=5000,
            retries=3,
        )

    @property
    def producer(self) -> KafkaProducer:
        if self._producer is None:
            self._producer = self._build_producer()
        return self._producer

    def ping(self) -> bool:
        return bool(self.producer.bootstrap_connected())

    def publish(self, event: EventEnvelope, topic: str | None = None) -> None:
        target_topic = topic or self.workflow_topic
        payload = event.model_dump(mode="json")
        future = self.producer.send(target_topic, payload)
        future.get(timeout=5)
        self.producer.flush(timeout=5)

    def publish_dead_letter(self, event: EventEnvelope) -> None:
        self.publish(event=event, topic=self.dlq_topic)

    def build_consumer(self, group_id: str) -> KafkaConsumer:
        return KafkaConsumer(
            self.workflow_topic,
            bootstrap_servers=self.bootstrap_servers,
            group_id=group_id,
            enable_auto_commit=True,
            auto_offset_reset="earliest",
            value_deserializer=lambda value: json.loads(value.decode("utf-8")),
            consumer_timeout_ms=1000,
        )

    def close(self) -> None:
        if self._producer is not None:
            self._producer.close()
            self._producer = None


def iter_consumer_messages(consumer: KafkaConsumer) -> Iterator[dict[str, object]]:
    for message in consumer:
        if isinstance(message.value, dict):
            yield message.value

