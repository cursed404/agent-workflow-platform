# API

Базовый адрес: `http://localhost:8000`

## Служебные ручки

### `GET /health`

Просто проверка, что API жив.

Пример ответа:

```json
{"status":"ok"}
```

### `GET /ready`

Проверка, что API видит Postgres, Redis и Redpanda.

Пример:

```json
{
  "status": "ready",
  "checks": {
    "database": true,
    "broker": true,
    "redis": true
  }
}
```

### `GET /metrics`

Метрики для Prometheus.

## Workflow

### `POST /api/v1/workflows`

Создает новый workflow.

Можно передать `Idempotency-Key`, чтобы один и тот же запрос не создал несколько одинаковых workflow.

Пример:

```bash
curl -X POST http://localhost:8000/api/v1/workflows \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: demo-retry-path" \
  --data @examples/workflow_request_retry.json
```

### `GET /api/v1/workflows/{workflow_id}`

Возвращает все, что связано с workflow:

- исходный запрос
- статус
- шаги
- найденные документы
- вызовы инструментов
- approve
- финальный ответ
- ошибки
- события

### `GET /api/v1/workflows/{workflow_id}/events`

Возвращает только события по workflow.

### `POST /api/v1/workflows/{workflow_id}/approve`

Подтверждает или отклоняет рискованный шаг.

Пример тела:

```json
{
  "approved": true,
  "decided_by": "demo.approver",
  "note": "Подтверждено для демо."
}
```

Если подтвердили:

- approve меняет статус на `approved`
- workflow снова становится `pending`
- публикуется `approval.received`

Если отклонили:

- workflow получает статус `cancelled`
- в журнале остается причина

## Документы

### `POST /api/v1/documents`

Создает или обновляет документ.

```bash
curl -X POST http://localhost:8000/api/v1/documents \
  -H "Content-Type: application/json" \
  --data @examples/document_ingest.json
```

### `GET /api/v1/documents`

Показывает документы, начиная с самых новых.

## Инструменты

### `GET /api/v1/tools`

Показывает список доступных инструментов и говорит, нужен ли для них approve.

## Что обычно лежит в ответе по workflow

Обычно там есть:

- `id`
- `correlation_id`
- `request_text`
- `status`
- `workflow_type`
- `risk_level`
- `steps`
- `retrieved_documents`
- `tool_invocations`
- `approval_requests`
- `answer`
- `errors`
- `events`
