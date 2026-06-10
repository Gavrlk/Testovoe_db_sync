import psycopg2
from psycopg2 import sql


class DatabaseSyncer:
    """
    Синхронизирует боевую БД (target) по образцу тестовой БД (source).
    Данные боевой БД при конфликтах сохраняются (приоритет за боевой).

    Параметры:
        interactive  — спрашивать ли подтверждение на удаление лишних
                       таблиц/колонок (по умолчанию True). При False ответ
                       берётся из drop_extras, что позволяет запускать скрипт
                       без TTY (cron/CI/Docker).
        drop_extras  — что отвечать на запросы удаления в неинтерактивном
                       режиме (по умолчанию False — ничего не удаляем).
    """

    def __init__(self, source_config: dict, target_config: dict,
                 interactive: bool = True, drop_extras: bool = False):
        self.source_conn = psycopg2.connect(**source_config)
        self.target_conn = psycopg2.connect(**target_config)
        self.interactive = interactive
        self.drop_extras = drop_extras

    def _confirm(self, prompt: str) -> bool:
        """Запрос подтверждения. В неинтерактивном режиме — значение drop_extras."""
        if not self.interactive:
            return self.drop_extras
        try:
            return input(prompt).strip().lower() == 'y'
        except EOFError:
            return False

    def _get_tables(self, conn) -> list:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
                ORDER BY table_name
            """)
            return [row[0] for row in cur.fetchall()]

    def _get_columns(self, conn, table_name: str) -> list:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT column_name, data_type, character_maximum_length,
                       numeric_precision, numeric_scale, is_nullable, column_default
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = %s
                ORDER BY ordinal_position
            """, (table_name,))
            return cur.fetchall()

    def _get_primary_keys(self, conn, table_name: str) -> list:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT kcu.column_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu
                    ON tc.constraint_name = kcu.constraint_name
                WHERE tc.constraint_type = 'PRIMARY KEY'
                    AND tc.table_name = %s
                    AND tc.table_schema = 'public'
                ORDER BY kcu.ordinal_position
            """, (table_name,))
            return [row[0] for row in cur.fetchall()]

    def _table_has_rows(self, conn, table_name: str) -> bool:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("SELECT EXISTS (SELECT 1 FROM {})").format(
                sql.Identifier(table_name)))
            return cur.fetchone()[0]

    def _table_has_nulls(self, conn, table_name: str, col_name: str) -> bool:
        with conn.cursor() as cur:
            cur.execute(sql.SQL(
                "SELECT EXISTS (SELECT 1 FROM {} WHERE {} IS NULL)"
            ).format(sql.Identifier(table_name), sql.Identifier(col_name)))
            return cur.fetchone()[0]

    @staticmethod
    def _is_serial(col_default) -> bool:
        """SERIAL разворачивается в DEFAULT nextval('..._seq'::regclass)."""
        return col_default is not None and 'nextval(' in str(col_default)

    def _build_type_sql(self, data_type, char_max_len, num_precision, num_scale):
        if data_type == 'character varying':
            return (sql.SQL("VARCHAR({})".format(char_max_len))
                    if char_max_len else sql.SQL("VARCHAR"))
        if data_type == 'character':
            return (sql.SQL("CHAR({})".format(char_max_len))
                    if char_max_len else sql.SQL("CHAR"))
        if data_type == 'numeric' and num_precision:
            return sql.SQL("NUMERIC({},{})".format(num_precision, num_scale or 0))
        return sql.SQL(data_type.upper())

    def _build_col_def(self, col: tuple):
        """Возвращает определение колонки как psycopg2.sql.Composable."""
        (col_name, data_type, char_max_len, num_precision,
         num_scale, is_nullable, col_default) = col
        if self._is_serial(col_default):
            serial_types = {
                'integer': 'SERIAL',
                'bigint': 'BIGSERIAL',
                'smallint': 'SMALLSERIAL',
            }
            type_sql = sql.SQL(serial_types.get(data_type, 'SERIAL'))
            return sql.SQL("{} {}").format(sql.Identifier(col_name), type_sql)

        type_sql = self._build_type_sql(data_type, char_max_len,
                                        num_precision, num_scale)
        definition = sql.SQL("{} {}").format(sql.Identifier(col_name), type_sql)
        if is_nullable == 'NO':
            definition = sql.SQL("{} NOT NULL").format(definition)
        if col_default is not None:
            definition = sql.SQL("{} DEFAULT {}").format(
                definition, sql.SQL(col_default))
        return definition

    def _reset_sequences(self, table_name: str, cols: list):
        """
        Выставляет последовательности SERIAL-колонок на MAX(значение), чтобы
        после вставки строк с явными id первый же nextval() не давал дубликат.
        """
        try:
            with self.target_conn.cursor() as cur:
                for col in cols:
                    cur.execute("SELECT pg_get_serial_sequence(%s, %s)",
                                (table_name, col))
                    row = cur.fetchone()
                    seq = row[0] if row else None
                    if not seq:
                        continue
                    cur.execute(sql.SQL(
                        "SELECT setval(%s, COALESCE((SELECT MAX({c}) FROM {t}), 1), "
                        "(SELECT MAX({c}) FROM {t}) IS NOT NULL)"
                    ).format(c=sql.Identifier(col),
                             t=sql.Identifier(table_name)), (seq,))
            self.target_conn.commit()
        except Exception as e:
            self.target_conn.rollback()
            print(f"[!] Не удалось обновить последовательности '{table_name}': {e}")

    def _create_table(self, table_name: str):
        source_cols = self._get_columns(self.source_conn, table_name)
        source_pks = self._get_primary_keys(self.source_conn, table_name)

        col_defs = [self._build_col_def(col) for col in source_cols]
        if source_pks:
            col_defs.append(sql.SQL("PRIMARY KEY ({})").format(
                sql.SQL(", ").join(sql.Identifier(pk) for pk in source_pks)))

        create_sql = sql.SQL("CREATE TABLE IF NOT EXISTS {} ({})").format(
            sql.Identifier(table_name),
            sql.SQL(", ").join(col_defs))

        try:
            with self.target_conn.cursor() as cur:
                cur.execute(create_sql)
            self.target_conn.commit()
            print(f"[+] Создана таблица: {table_name}")
        except Exception as e:
            self.target_conn.rollback()
            print(f"[!] Не удалось создать таблицу '{table_name}': {e}")

    def _add_column(self, cur, table_name: str, col: tuple,
                    target_has_rows: bool) -> bool:
        col_name, is_nullable, col_default = col[0], col[5], col[6]

        if (is_nullable == 'NO' and col_default is None
                and not self._is_serial(col_default) and target_has_rows):
            nullable_col = (col[0], col[1], col[2], col[3], col[4], 'YES', col[6])
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN {}").format(
                sql.Identifier(table_name), self._build_col_def(nullable_col)))
            print(f"[+] Таблица '{table_name}': добавлена колонка '{col_name}' "
                  f"(NOT NULL не применён — в таблице есть строки без значения)")
            return True

        cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN {}").format(
            sql.Identifier(table_name), self._build_col_def(col)))
        print(f"[+] Таблица '{table_name}': добавлена колонка '{col_name}'")
        return True

    def _alter_column(self, cur, table_name: str,
                      src_col: tuple, tgt_col: tuple) -> bool:
        col_name = src_col[0]
        changed = False

        if self._is_serial(src_col[6]) or self._is_serial(tgt_col[6]):
            return False

        src_type = self._build_type_sql(src_col[1], src_col[2], src_col[3], src_col[4])
        tgt_type = self._build_type_sql(tgt_col[1], tgt_col[2], tgt_col[3], tgt_col[4])
        if src_type.as_string(self.target_conn) != tgt_type.as_string(self.target_conn):
            cur.execute(sql.SQL(
                "ALTER TABLE {t} ALTER COLUMN {c} TYPE {ty} USING {c}::{ty}"
            ).format(t=sql.Identifier(table_name), c=sql.Identifier(col_name),
                     ty=src_type))
            print(f"[~] Таблица '{table_name}': тип колонки '{col_name}' приведён к образцу")
            changed = True

        if src_col[5] != tgt_col[5]:
            if src_col[5] == 'NO':
                if self._table_has_nulls(self.target_conn, table_name, col_name):
                    print(f"[!] Таблица '{table_name}': не могу выставить NOT NULL "
                          f"для '{col_name}' — есть NULL-значения")
                else:
                    cur.execute(sql.SQL(
                        "ALTER TABLE {} ALTER COLUMN {} SET NOT NULL"
                    ).format(sql.Identifier(table_name), sql.Identifier(col_name)))
                    changed = True
            else:
                cur.execute(sql.SQL(
                    "ALTER TABLE {} ALTER COLUMN {} DROP NOT NULL"
                ).format(sql.Identifier(table_name), sql.Identifier(col_name)))
                changed = True

        if src_col[6] != tgt_col[6]:
            if src_col[6] is None:
                cur.execute(sql.SQL(
                    "ALTER TABLE {} ALTER COLUMN {} DROP DEFAULT"
                ).format(sql.Identifier(table_name), sql.Identifier(col_name)))
            else:
                cur.execute(sql.SQL(
                    "ALTER TABLE {} ALTER COLUMN {} SET DEFAULT {}"
                ).format(sql.Identifier(table_name), sql.Identifier(col_name),
                         sql.SQL(src_col[6])))
            changed = True

        return changed

    def _sync_columns(self, table_name: str):
        source_cols = {col[0]: col for col in self._get_columns(self.source_conn, table_name)}
        target_cols = {col[0]: col for col in self._get_columns(self.target_conn, table_name)}

        target_has_rows = self._table_has_rows(self.target_conn, table_name)
        changed = False

        try:
            with self.target_conn.cursor() as cur:
                for col_name, col in source_cols.items():
                    if col_name not in target_cols:
                        changed |= self._add_column(cur, table_name, col, target_has_rows)

                for col_name in source_cols.keys() & target_cols.keys():
                    changed |= self._alter_column(
                        cur, table_name, source_cols[col_name], target_cols[col_name])

                extra_cols = set(target_cols) - set(source_cols)
                if extra_cols:
                    print(f"\n[!] В таблице '{table_name}' есть колонки, "
                          f"которых нет в образце: {extra_cols}")
                    if self._confirm("Удалить их? (y/n): "):
                        for col in extra_cols:
                            cur.execute(sql.SQL("ALTER TABLE {} DROP COLUMN {}").format(
                                sql.Identifier(table_name), sql.Identifier(col)))
                            print(f"[-] Таблица '{table_name}': удалена колонка '{col}'")
                            changed = True

            if changed:
                self.target_conn.commit()
        except Exception as e:
            self.target_conn.rollback()
            print(f"[!] Ошибка при синхронизации структуры таблицы '{table_name}': {e}")

    def _filter_new_rows(self, table_name: str, cols: list, rows: list) -> list:
        """Для таблиц без PK — оставить только строки, которых ещё нет в боевой."""
        cols_sql = sql.SQL(", ").join(sql.Identifier(c) for c in cols)
        with self.target_conn.cursor() as cur:
            cur.execute(sql.SQL("SELECT {} FROM {}").format(
                cols_sql, sql.Identifier(table_name)))
            existing = set(cur.fetchall())
        return [row for row in rows if tuple(row) not in existing]

    def _sync_data(self, table_name: str):
        source_cols = [col[0] for col in self._get_columns(self.source_conn, table_name)]
        source_pks = self._get_primary_keys(self.source_conn, table_name)

        if not source_cols:
            return

        cols_sql = sql.SQL(", ").join(sql.Identifier(c) for c in source_cols)

        with self.source_conn.cursor() as cur:
            cur.execute(sql.SQL("SELECT {} FROM {}").format(
                cols_sql, sql.Identifier(table_name)))
            rows = cur.fetchall()

        if not rows:
            self._reset_sequences(table_name, source_cols)
            return

        placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in source_cols)

        try:
            with self.target_conn.cursor() as cur:
                if source_pks:
                    insert_sql = sql.SQL(
                        "INSERT INTO {} ({}) VALUES ({}) ON CONFLICT ({}) DO NOTHING"
                    ).format(
                        sql.Identifier(table_name), cols_sql, placeholders,
                        sql.SQL(", ").join(sql.Identifier(pk) for pk in source_pks))
                    cur.executemany(insert_sql, rows)
                    count, verb = len(rows), "обработано"
                else:

                    rows = self._filter_new_rows(table_name, source_cols, rows)
                    insert_sql = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                        sql.Identifier(table_name), cols_sql, placeholders)
                    if rows:
                        cur.executemany(insert_sql, rows)
                    count, verb = len(rows), "добавлено"

            self.target_conn.commit()
            print(f"[+] Таблица '{table_name}': {verb} {count} записей")
            self._reset_sequences(table_name, source_cols)
        except Exception as e:
            self.target_conn.rollback()
            print(f"[!] Ошибка при синхронизации данных таблицы '{table_name}': {e}")

    def sync(self):
        print("=" * 50)
        print("Начало синхронизации БД")
        print("=" * 50)

        source_tables = self._get_tables(self.source_conn)
        target_tables = self._get_tables(self.target_conn)

        tables_to_add = sorted(set(source_tables) - set(target_tables))
        tables_extra = sorted(set(target_tables) - set(source_tables))
        tables_common = sorted(set(source_tables) & set(target_tables))

        if tables_extra:
            print(f"\n[!] В боевой БД найдены таблицы, которых нет в образце:")
            for t in tables_extra:
                print(f"    - {t}")
            if self._confirm("\nУдалить их из боевой БД? (y/n): "):
                try:
                    with self.target_conn.cursor() as cur:
                        for t in tables_extra:
                            cur.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE").format(
                                sql.Identifier(t)))
                            print(f"[-] Удалена таблица: {t}")
                    self.target_conn.commit()
                except Exception as e:
                    self.target_conn.rollback()
                    print(f"[!] Ошибка при удалении лишних таблиц: {e}")
            else:
                print("Таблицы оставлены без изменений.")

        print()

        if tables_to_add:
            print("--- Создание новых таблиц ---")
            for table in tables_to_add:
                self._create_table(table)

        if tables_common:
            print("\n--- Синхронизация структуры таблиц ---")
            for table in tables_common:
                self._sync_columns(table)

        print("\n--- Синхронизация данных ---")
        for table in source_tables:
            self._sync_data(table)

        print("\n" + "=" * 50)
        print("Синхронизация завершена")
        print("=" * 50)

    def close(self):
        self.source_conn.close()
        self.target_conn.close()
