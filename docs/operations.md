# Эксплуатация

## Как запустить

```bash
docker compose up --build
docker compose exec api python -m scripts.seed_data
```

Этого хватает, чтобы локально поднять проект и загрузить тестовые документы.

## Как все сбросить

```bash
bash scripts/reset_local_state.sh
```

Скрипт удаляет контейнеры и volume базы.

## Где смотреть

Метрики:

- `http://localhost:8000/metrics`
- `http://localhost:9090`
- `http://localhost:3000`

Grafana по умолчанию:

- логин `admin`
- пароль `admin`

Логи:

```bash
docker compose logs -f api
docker compose logs -f worker
```

## Как перезалить данные

Если поменяли `seed/documents.json`, просто запустите:

```bash
docker compose exec api python -m scripts.seed_data
```

## Если что-то пошло не так

### Workflow не двигается

Проверьте:

- жив ли worker
- что показывает `GET /ready`
- поднят ли Redpanda

Worker еще сам периодически подбирает pending workflow, так что даже если событие потерялось, run может продолжиться.

### Workflow завис в `waiting_for_approval`

Это нормально. Значит система ждет подтверждение.

Пример:

```bash
curl -X POST http://localhost:8000/api/v1/workflows/<workflow_id>/approve \
  -H "Content-Type: application/json" \
  --data '{"approved": true, "decided_by": "ops.user", "note": "Подтверждено"}'
```

### Не заливаются seed-данные

Обычно помогает перезапуск стека, потому что API сам применяет миграции на старте.

### В Grafana пусто

Проверьте:

- что `GET /metrics` вообще отвечает
- что Prometheus видит `api:8000`
- что datasource в Grafana поднялся
