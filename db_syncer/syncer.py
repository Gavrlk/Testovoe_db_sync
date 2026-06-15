import psycopg2
from psycopg2 import sql

from .data import DataSynchronizer
from .inspector import SchemaInspector
from .schema import SchemaSynchronizer

_LINE = "=" * 50


class DatabaseSyncer:

    def __init__(self, source_config: dict, target_config: dict,
                 interactive: bool = True, drop_extras: bool = False):
        self.source_conn = psycopg2.connect(**source_config)
        self.target_conn = psycopg2.connect(**target_config)
        self.interactive = interactive
        self.drop_extras = drop_extras

        self.source = SchemaInspector(self.source_conn)
        self.target = SchemaInspector(self.target_conn)
        self.schema = SchemaSynchronizer(
            self.source, self.target, self.target_conn, self._confirm)
        self.data = DataSynchronizer(
            self.source_conn, self.target_conn, self.source, self.target)

    def _confirm(self, prompt: str) -> bool:
        """Запрос подтверждения. В неинтерактивном режиме — значение drop_extras."""
        if not self.interactive:
            return self.drop_extras
        try:
            return input(prompt).strip().lower() == 'y'
        except EOFError:
            return False

    def sync(self):
        print(_LINE)
        print("Начало синхронизации БД")
        print(_LINE)

        try:
            with self.target_conn.cursor() as cur:
                self._sync_schema(cur)
                self._sync_data(cur)
            self.target_conn.commit()
        except Exception as e:
            self.target_conn.rollback()
            print(f"\n[!] Синхронизация прервана, изменения откачены: {e}")
            raise

        print("\n" + _LINE)
        print("Синхронизация завершена")
        print(_LINE)

    def _sync_schema(self, cur):
        source_tables = self.source.tables()
        target_tables = self.target.tables()

        to_add = sorted(set(source_tables) - set(target_tables))
        extra = sorted(set(target_tables) - set(source_tables))
        common = sorted(set(source_tables) & set(target_tables))

        if extra:
            print("\n[!] В боевой БД найдены таблицы, которых нет в образце:")
            for t in extra:
                print(f"    - {t}")
            if self._confirm("\nУдалить их из боевой БД? (y/n): "):
                for t in extra:
                    cur.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(
                        sql.Identifier(t)))
                    print(f"[-] Удалена таблица: {t}")
            else:
                print("Таблицы оставлены без изменений.")

        if to_add:
            print("\n--- Создание новых таблиц ---")
            for t in to_add:
                self.schema.create_table(cur, t)

        if common:
            print("\n--- Синхронизация структуры таблиц ---")
            for t in common:
                self.schema.sync_columns(cur, t)

        # Ограничения и индексы — после того как все таблицы образца существуют,
        # иначе FK не на что будет ссылаться.
        print("\n--- Синхронизация ограничений и индексов ---")
        for t in source_tables:
            self.schema.sync_constraints(cur, t)
            self.schema.sync_indexes(cur, t)

    def _sync_data(self, cur):
        print("\n--- Синхронизация данных ---")
        for t in self.data.order_tables(self.source.tables()):
            self.data.sync_table(cur, t)

    def close(self):
        self.source_conn.close()
        self.target_conn.close()
