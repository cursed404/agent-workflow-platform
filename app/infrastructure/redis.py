import json
from datetime import timedelta
from typing import Any, cast

from redis import Redis


class RedisStore:
    def __init__(self, client: Redis) -> None:
        self.client = client

    @classmethod
    def from_url(cls, redis_url: str) -> "RedisStore":
        return cls(Redis.from_url(redis_url, decode_responses=True))

    def ping(self) -> bool:
        return bool(self.client.ping())

    def get_idempotency(self, idempotency_key: str) -> str | None:
        value = self.client.get(f"idempotency:{idempotency_key}")
        return cast(str | None, value)

    def set_idempotency(self, idempotency_key: str, workflow_id: str, ttl_seconds: int = 86400) -> None:
        self.client.set(
            f"idempotency:{idempotency_key}",
            workflow_id,
            ex=timedelta(seconds=ttl_seconds),
        )

    def acquire_workflow_lock(self, workflow_id: str, ttl_seconds: int) -> bool:
        return bool(self.client.set(f"workflow:lock:{workflow_id}", "1", nx=True, ex=ttl_seconds))

    def release_workflow_lock(self, workflow_id: str) -> None:
        self.client.delete(f"workflow:lock:{workflow_id}")

    def append_event(self, workflow_id: str, payload: dict[str, object], limit: int = 200) -> None:
        key = f"workflow:events:{workflow_id}"
        self.client.rpush(key, json.dumps(payload))
        self.client.ltrim(key, -limit, -1)

    def get_cached_events(self, workflow_id: str) -> list[dict[str, object]]:
        key = f"workflow:events:{workflow_id}"
        items = cast(list[str], self.client.lrange(key, 0, -1))
        return [cast(dict[str, object], json.loads(item)) for item in items]

    def increment_retry_marker(self, workflow_id: str, tool_name: str) -> int:
        key = f"workflow:retry-sim:{workflow_id}:{tool_name}"
        value = self.client.incr(key)
        return int(cast(Any, value))
