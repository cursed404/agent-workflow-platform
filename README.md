# AgentOps Knowledge Workflow Platform

Это учебный backend-проект про AI-агентов. Здесь не просто чат с моделью. Здесь есть нормальный workflow: запрос пришел, система поняла что с ним делать, нашла документы, при необходимости дернула инструменты, поставила рискованное действие на подтверждение и сохранила весь след выполнения.

## Что решает проект

Идея простая: во внутренних сервисах часто нужен не просто ответ модели, а понятный процесс.

Например:

- найти актуальный внутренний документ
- собрать короткий ответ с ссылками на документы
- понять, что политики не хватает
- создать тикет или запрос на ревью только после подтверждения
- сохранить все шаги, ошибки и события

## Почему проект интересный

Он показывает не "умный промпт", а backend вокруг AI-агентов:

- API не крутит workflow внутри запроса
- есть worker и событийная обработка
- есть состояние workflow в базе
- есть повторы, таймауты и понятный журнал выполнения
- есть approval для рискованных действий
- есть метрики и логи

## Что внутри

- FastAPI
- PostgreSQL
- Redis
- Redpanda
- LangGraph
- Prometheus
- Grafana
- pytest, Ruff, mypy
- mock-модель по умолчанию и OpenAI-compatible режим при желании

## Как это работает

1. Пользователь создает workflow через API.
2. API сохраняет его в Postgres и публикует событие.
3. Worker забирает событие и запускает граф шагов.
4. Каждый шаг пишется в базу.
5. Если нужен рискованный инструмент, workflow ставится на паузу.
6. После approve выполнение продолжается.
7. В конце сохраняется ответ с цитатами.

```mermaid
flowchart LR
    User --> API[API]
    API --> PG[(PostgreSQL)]
    API --> Redis[(Redis)]
    API --> RP[Redpanda]
    Worker[Worker] --> RP
    Worker --> PG
    Worker --> Redis
    Worker --> Graph[LangGraph]
    Graph --> Tools[Инструменты]
    API --> Metrics[/metrics/]
    Metrics --> Prom[Prometheus]
    Prom --> Grafana[Grafana]
```

```mermaid
flowchart TD
    Start --> Router
    Router --> Planner
    Planner --> Retriever
    Retriever --> SafeExec[Безопасные инструменты]
    SafeExec --> ApprovalGate
    ApprovalGate -->|Подтверждение не нужно| Verifier
    ApprovalGate -->|Нужно подтверждение| Wait[waiting_for_approval]
    ApprovalGate -->|Подтвердили| RiskyExec[Рискованные инструменты]
    RiskyExec --> Verifier
    Verifier --> Done[Готово]
```

## Быстрый старт

Поднять все сервисы:

```bash
docker compose up --build
```

Загрузить тестовые данные:

```bash
docker compose exec api python -m scripts.seed_data
```

Запустить демо:

```bash
bash scripts/demo_happy_path.sh
bash scripts/demo_approval.sh
bash scripts/demo_retry.sh
```

Основные адреса:

- API: `http://localhost:8000`
- Prometheus: `http://localhost:9090`
- Grafana: `http://localhost:3000`
- Redpanda: `localhost:19092`

## Переменные окружения

Самые важные:

- `APP_ENV` - имя окружения
- `APP_LOG_LEVEL` - уровень логов
- `DATABASE_URL` - Postgres
- `REDIS_URL` - Redis
- `KAFKA_BOOTSTRAP_SERVERS` - адрес Redpanda
- `KAFKA_WORKFLOW_TOPIC` - основной топик
- `KAFKA_DLQ_TOPIC` - топик для неудачных событий
- `KAFKA_CONSUMER_GROUP` - группа worker-а
- `WORKFLOW_RECOVERY_INTERVAL_SECONDS` - как часто worker перепроверяет зависшие workflow
- `WORKFLOW_LOCK_TTL_SECONDS` - время жизни lock-а на workflow
- `TOOL_TIMEOUT_SECONDS` - таймаут на вызов инструмента
- `TOOL_RETRY_ATTEMPTS` - сколько раз ретраить временную ошибку
- `TOOL_RETRY_WAIT_SECONDS` - базовая пауза между ретраями
- `OPENAI_API_KEY` - если хотим реальную совместимую модель
- `OPENAI_BASE_URL` - адрес совместимого API
- `OPENAI_MODEL` - имя модели

Полные значения по умолчанию можно посмотреть в `.env.example` и в `app/settings.py`.

## Режим без внешней модели

По умолчанию проект работает без платного API. Используется `MockChatModel`.

Это дает:

- локальный запуск без внешних ключей
- повторяемое поведение
- нормальные тесты без сети

## Режим с OpenAI-compatible моделью

Если нужен реальный провайдер, задайте переменные:

```bash
OPENAI_API_KEY=...
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-4o-mini
```

И затем перезапустите стек:

```bash
docker compose up --build
```

## Документы

Тестовые документы лежат в `seed/documents.json`.

Добавить документ через API:

```bash
curl -X POST http://localhost:8000/api/v1/documents \
  -H "Content-Type: application/json" \
  --data @examples/document_ingest.json
```

Посмотреть документы:

```bash
curl http://localhost:8000/api/v1/documents
```

## Демо-сценарии

Есть три готовых сценария:

- обычный ответ по базе знаний
- сценарий с подтверждением
- сценарий с повтором после временной ошибки

## Как работает подтверждение

Рискованные действия не выполняются сразу. Если workflow дошел до такого шага, он переходит в `waiting_for_approval`.

Дальше:

- создается запись на подтверждение
- публикуется событие `approval.required`
- пользователь отправляет approve через API
- worker продолжает выполнение

Рискованные инструменты в проекте:

- `ticket_creation`
- `policy_review_request`

## Метрики и логи

Что можно смотреть:

- `GET /metrics`
- Prometheus
- Grafana
- логи API и worker-а в `docker compose logs`

Есть метрики по:

- HTTP-запросам
- статусам workflow
- длительности workflow
- успешным и неуспешным вызовам инструментов
- времени ожидания подтверждения

## Проверки

```bash
python3 -m pytest
python3 -m ruff check .
python3 -m mypy app tests scripts
```

Или через Makefile:

```bash
make test
make lint
make typecheck
```

## Структура проекта

```text
.
├── README.md
├── pyproject.toml
├── Makefile
├── .env.example
├── docker-compose.yml
├── Dockerfile
├── alembic.ini
├── migrations/
├── app/
├── docs/
├── monitoring/
├── scripts/
├── seed/
├── examples/
└── tests/
```

## Ограничения

- Сейчас вместо `pgvector` используется более простой локальный поиск.
- Инструменты замоканы, но оркестрация, состояние и события настоящие.
- Нет отдельной аналитической витрины для событий.

## Остальная документация

- [`docs/architecture.md`](docs/architecture.md)
- [`docs/workflows.md`](docs/workflows.md)
- [`docs/api.md`](docs/api.md)
- [`docs/operations.md`](docs/operations.md)
