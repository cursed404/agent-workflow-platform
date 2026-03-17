# Как устроен workflow

## Общая идея

Workflow разбит на простые шаги. Это удобно по двум причинам:

- проще понимать, что вообще делает система
- проще потом смотреть в базе, где именно все остановилось

## Какие есть роли

### Router

Смотрит на запрос и решает, какой это сценарий.

Например:

- просто ответ по базе знаний
- проверка политики
- сценарий, где потом может понадобиться тикет

### Planner

После router-а строит план.

Тут появляется список шагов и список инструментов, которые, скорее всего, понадобятся.

### Retriever

Ищет документы по запросу. Заодно сохраняет, что именно нашлось, чтобы потом можно было показать citations и понять, на чем вообще был основан ответ.

### Safe executor

Запускает безопасные инструменты. То есть те, для которых не нужно ручное подтверждение.

В этом проекте это `knowledge_article_lookup`.

### Approval gate

Это развилка. Если рискованного действия не нужно, идем дальше. Если нужно, ставим workflow на паузу и ждем approve.

### Risky executor

Запускает рискованные инструменты, но только после approve.

Здесь это:

- `ticket_creation`
- `policy_review_request`

### Verifier

Собирает финальный ответ и проверяет, что там есть нормальные ссылки на документы.

## Схема

```mermaid
flowchart TD
    Start --> Router
    Router --> Planner
    Planner --> Retriever
    Retriever --> SafeExec[Безопасные инструменты]
    SafeExec --> ApprovalGate
    ApprovalGate -->|Не нужен approve| Verifier
    ApprovalGate -->|Нужен approve| Wait[waiting_for_approval]
    ApprovalGate -->|Approve получен| RiskyExec[Рискованные инструменты]
    RiskyExec --> Verifier
    Verifier --> End
```

## Как это выглядит по шагам

```mermaid
sequenceDiagram
    participant User
    participant API
    participant DB
    participant Broker as Redpanda
    participant Worker
    participant Tools

    User->>API: POST /api/v1/workflows
    API->>DB: сохранить workflow
    API->>Broker: publish workflow.created
    Broker->>Worker: workflow.created
    Worker->>DB: сохранить шаги router/planner/retriever
    Worker->>Tools: запустить безопасный инструмент
    alt нужен рискованный шаг
        Worker->>DB: создать approval request
        Worker->>Broker: publish approval.required
        User->>API: POST /approve
        API->>Broker: publish approval.received
        Broker->>Worker: approval.received
        Worker->>Tools: запустить рискованный инструмент
    end
    Worker->>DB: сохранить финальный ответ
```

## Какие события публикуются

Основные события такие:

- `workflow.created`
- `workflow.started`
- `workflow.planned`
- `retrieval.completed`
- `tool.invocation.requested`
- `tool.invocation.completed`
- `approval.required`
- `approval.received`
- `workflow.completed`
- `workflow.failed`

Формат событий описан в `app/domain/events.py`.
