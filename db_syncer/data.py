from psycopg2 import sql
from psycopg2.extras import execute_values

from .inspector import SchemaInspector

PAGE_SIZE = 1000 #jndtxfn pf
STAGE_TABLE = "_db_syncer_stage"


class DataSynchronizer:
    """Переносит строки образца в боевую БД, не трогая существующие данные."""

    def __init__(self, source_conn, target_conn,
                 source: SchemaInspector, target: SchemaInspector):
        self.source_conn = source_conn
        self.target_conn = target_conn
        self.source = source
        self.target = target

    def order_tables(self, tables: list[str]) -> list[str]:
        """Сортировка по зависимостям FK: родительские таблицы раньше дочерних."""
        tset = set(tables)
        deps = {
            t: {fk.ref_table for fk in self.source.foreign_keys(t)
                if fk.ref_table in tset and fk.ref_table != t}
            for t in tables
        }
        ordered: list[str] = []
        state: dict[str, str] = {}

        def visit(t: str):
            if state.get(t) in ('active', 'done'):
                return
            state[t] = 'active'
            for dep in sorted(deps[t]):
                visit(dep)
            state[t] = 'done'
            ordered.append(t)

        for t in sorted(tables):
            visit(t)
        return ordered

    def sync_table(self, cur, table: str):
        cols = [c.name for c in self.source.columns(table)]
        if not cols:
            return

        pks = self.source.primary_keys(table)
        if pks:
            count = self._sync_with_pk(cur, table, cols, pks)
            print(f"[+] Таблица '{table}': обработано {count} записей")
        else:
            count = self._sync_without_pk(cur, table, cols)
            print(f"[+] Таблица '{table}': добавлено {count} записей")

        self._reset_sequences(cur, table, cols)

    def _sync_with_pk(self, cur, table, cols, pks) -> int:
        cols_sql = sql.SQL(", ").join(sql.Identifier(c) for c in cols)
        insert = sql.SQL(
            "INSERT INTO {} ({}) VALUES %s ON CONFLICT ({}) DO NOTHING"
        ).format(
            sql.Identifier(table), cols_sql,
            sql.SQL(", ").join(sql.Identifier(pk) for pk in pks)
        ).as_string(self.target_conn)

        total = 0
        for batch in self._read_source(table, cols_sql):
            execute_values(cur, insert, batch, page_size=PAGE_SIZE)
            total += len(batch)
        return total

    def _sync_without_pk(self, cur, table, cols) -> int:
        """Без PK сравниваем строки на стороне БД: temp-таблица + EXCEPT.

        Так боевая таблица не выгружается в память целиком, а сравнение идёт
        по типам столбцов БД (без расхождений Decimal/float и т.п.).
        """
        cols_sql = sql.SQL(", ").join(sql.Identifier(c) for c in cols)
        stage = sql.Identifier(STAGE_TABLE)

        cur.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(stage))
        cur.execute(sql.SQL("CREATE TEMP TABLE {} (LIKE {})").format(
            stage, sql.Identifier(table)))

        stage_insert = sql.SQL("INSERT INTO {} ({}) VALUES %s").format(
            stage, cols_sql).as_string(self.target_conn)
        for batch in self._read_source(table, cols_sql):
            execute_values(cur, stage_insert, batch, page_size=PAGE_SIZE)

        cur.execute(sql.SQL(
            "INSERT INTO {t} ({c}) "
            "SELECT {c} FROM {s} EXCEPT SELECT {c} FROM {t}"
        ).format(t=sql.Identifier(table), c=cols_sql, s=stage))
        inserted = cur.rowcount

        cur.execute(sql.SQL("DROP TABLE {}").format(stage))
        return inserted

    def _read_source(self, table, cols_sql):
        """Потоковое чтение образца порциями через серверный курсор."""
        select = sql.SQL("SELECT {} FROM {}").format(
            cols_sql, sql.Identifier(table)).as_string(self.source_conn)
        with self.source_conn.cursor(name="db_syncer_src") as src:
            src.itersize = PAGE_SIZE
            src.execute(select)
            while True:
                batch = src.fetchmany(PAGE_SIZE)
                if not batch:
                    break
                yield batch

    def _reset_sequences(self, cur, table, cols):
        """Сдвигает SERIAL-последовательности на MAX(id), чтобы nextval не дал дубликат."""
        for col in cols:
            cur.execute("SELECT pg_get_serial_sequence(%s, %s)", (table, col))
            row = cur.fetchone()
            seq = row[0] if row else None
            if not seq:
                continue
            cur.execute(sql.SQL(
                "SELECT setval(%s, COALESCE((SELECT MAX({c}) FROM {t}), 1), "
                "(SELECT MAX({c}) FROM {t}) IS NOT NULL)"
            ).format(c=sql.Identifier(col), t=sql.Identifier(table)), (seq,))
