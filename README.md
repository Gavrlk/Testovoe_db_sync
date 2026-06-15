
## Структура проекта

```
db_syncer/
    inspector.py   — чтение структуры БД
    ddl.py         — построение DDL для колонок
    schema.py      — синхронизация таблиц, колонок, ограничений, индексов
    data.py        — синхронизация данных
    syncer.py      — оркестрация в рамках одной транзакции
main.py            — пример запуска
```

## Запуск

```bash
docker compose up -d
pip install -r requirements.txt
python main.py
```

## Параметры

```python
DatabaseSyncer(source_config, target_config, interactive=True, drop_extras=False)
```

- `interactive` — спрашивать подтверждение на удаление лишних объектов
  (по умолчанию `True`).
- `drop_extras` — ответ на запросы удаления в неинтерактивном режиме
  (по умолчанию `False` — ничего не удаляем).
