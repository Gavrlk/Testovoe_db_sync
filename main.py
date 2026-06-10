from db_syncer import DatabaseSyncer

# Конфиги подключения к БД
source_config = {
    "host": "localhost",
    "port": 5433,          # тестовая БД (образец)
    "dbname": "test_db",
    "user": "postgres",
    "password": "postgres"
}

target_config = {
    "host": "localhost",
    "port": 5434,          # боевая БД
    "dbname": "prod_db",
    "user": "postgres",
    "password": "postgres"
}

syncer = DatabaseSyncer(source_config, target_config)
try:
    syncer.sync()
finally:
    syncer.close()
