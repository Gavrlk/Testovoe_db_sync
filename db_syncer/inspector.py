from psycopg2 import sql

from .models import Column, Constraint, Index


class SchemaInspector:
    """Чтение структуры одной БД: таблицы, колонки, ключи, ограничения, индексы."""

    def __init__(self, conn):
        self.conn = conn

    def tables(self) -> list[str]:
        with self.conn.cursor() as cur:
            cur.execute("""
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
                ORDER BY table_name
            """)
            return [row[0] for row in cur.fetchall()]

    def columns(self, table: str) -> list[Column]:
        with self.conn.cursor() as cur:
            cur.execute("""
                SELECT column_name, data_type, character_maximum_length,
                       numeric_precision, numeric_scale, is_nullable, column_default
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = %s
                ORDER BY ordinal_position
            """, (table,))
            return [Column(*row) for row in cur.fetchall()]

    def primary_keys(self, table: str) -> list[str]:
        with self.conn.cursor() as cur:
            cur.execute("""
                SELECT kcu.column_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu
                    ON tc.constraint_name = kcu.constraint_name
                WHERE tc.constraint_type = 'PRIMARY KEY'
                    AND tc.table_name = %s
                    AND tc.table_schema = 'public'
                ORDER BY kcu.ordinal_position
            """, (table,))
            return [row[0] for row in cur.fetchall()]

    def unique_constraints(self, table: str) -> list[Constraint]:
        with self.conn.cursor() as cur:
            cur.execute("""
                SELECT con.conname, pg_get_constraintdef(con.oid)
                FROM pg_constraint con
                JOIN pg_class rel ON rel.oid = con.conrelid
                JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
                WHERE nsp.nspname = 'public'
                    AND rel.relname = %s
                    AND con.contype = 'u'
                ORDER BY con.conname
            """, (table,))
            return [Constraint(name, definition) for name, definition in cur.fetchall()]

    def foreign_keys(self, table: str) -> list[Constraint]:
        with self.conn.cursor() as cur:
            cur.execute("""
                SELECT con.conname,
                       pg_get_constraintdef(con.oid),
                       ref.relname
                FROM pg_constraint con
                JOIN pg_class rel ON rel.oid = con.conrelid
                JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
                JOIN pg_class ref ON ref.oid = con.confrelid
                WHERE nsp.nspname = 'public'
                    AND rel.relname = %s
                    AND con.contype = 'f'
                ORDER BY con.conname
            """, (table,))
            return [Constraint(name, definition, ref_table)
                    for name, definition, ref_table in cur.fetchall()]

    def indexes(self, table: str) -> list[Index]:
        """Только самостоятельные индексы — без тех, что стоят за PK/UNIQUE/FK."""
        with self.conn.cursor() as cur:
            cur.execute("""
                SELECT idx.relname, pg_get_indexdef(idx.oid)
                FROM pg_index ix
                JOIN pg_class idx ON idx.oid = ix.indexrelid
                JOIN pg_class tbl ON tbl.oid = ix.indrelid
                JOIN pg_namespace nsp ON nsp.oid = tbl.relnamespace
                WHERE nsp.nspname = 'public'
                    AND tbl.relname = %s
                    AND ix.indisprimary = false
                    AND NOT EXISTS (
                        SELECT 1 FROM pg_constraint con WHERE con.conindid = idx.oid
                    )
                ORDER BY idx.relname
            """, (table,))
            return [Index(name, definition) for name, definition in cur.fetchall()]

    def table_has_rows(self, table: str) -> bool:
        with self.conn.cursor() as cur:
            cur.execute(sql.SQL("SELECT EXISTS (SELECT 1 FROM {})").format(
                sql.Identifier(table)))
            return cur.fetchone()[0]

    def column_has_nulls(self, table: str, column: str) -> bool:
        with self.conn.cursor() as cur:
            cur.execute(sql.SQL(
                "SELECT EXISTS (SELECT 1 FROM {} WHERE {} IS NULL)"
            ).format(sql.Identifier(table), sql.Identifier(column)))
            return cur.fetchone()[0]
