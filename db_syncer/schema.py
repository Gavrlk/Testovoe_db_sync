from dataclasses import replace

from psycopg2 import sql

from . import ddl
from .inspector import SchemaInspector


class SchemaSynchronizer:
    """Приводит структуру таблиц боевой БД к образцу: колонки, ограничения, индексы."""

    def __init__(self, source: SchemaInspector, target: SchemaInspector,
                 target_conn, confirm):
        self.source = source
        self.target = target
        self.target_conn = target_conn
        self.confirm = confirm

    def create_table(self, cur, table: str):
        """Создаёт таблицу с колонками и первичным ключом. FK добавляются позже."""
        cols = self.source.columns(table)
        pks = self.source.primary_keys(table)

        col_defs = [ddl.column_def(col) for col in cols]
        if pks:
            col_defs.append(sql.SQL("PRIMARY KEY ({})").format(
                sql.SQL(", ").join(sql.Identifier(pk) for pk in pks)))

        cur.execute(sql.SQL("CREATE TABLE IF NOT EXISTS {} ({})").format(
            sql.Identifier(table), sql.SQL(", ").join(col_defs)))
        print(f"[+] Создана таблица: {table}")

    def sync_columns(self, cur, table: str):
        source_cols = {c.name: c for c in self.source.columns(table)}
        target_cols = {c.name: c for c in self.target.columns(table)}
        target_has_rows = self.target.table_has_rows(table)

        for name, col in source_cols.items():
            if name not in target_cols:
                self._add_column(cur, table, col, target_has_rows)

        for name in source_cols.keys() & target_cols.keys():
            self._alter_column(cur, table, source_cols[name], target_cols[name])

        extra = set(target_cols) - set(source_cols)
        if extra:
            print(f"\n[!] В таблице '{table}' есть колонки, которых нет в образце: {extra}")
            if self.confirm("Удалить их? (y/n): "):
                for name in extra:
                    cur.execute(sql.SQL("ALTER TABLE {} DROP COLUMN {}").format(
                        sql.Identifier(table), sql.Identifier(name)))
                    print(f"[-] Таблица '{table}': удалена колонка '{name}'")

    def _add_column(self, cur, table, col, target_has_rows):
        # NOT NULL без DEFAULT на непустой таблице упадёт — добавляем как nullable
        if (col.is_nullable == 'NO' and col.default is None
                and not col.is_serial and target_has_rows):
            cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN {}").format(
                sql.Identifier(table), ddl.column_def(replace(col, is_nullable='YES'))))
            print(f"[+] Таблица '{table}': добавлена колонка '{col.name}' "
                  f"(NOT NULL не применён — в таблице есть строки без значения)")
            return

        cur.execute(sql.SQL("ALTER TABLE {} ADD COLUMN {}").format(
            sql.Identifier(table), ddl.column_def(col)))
        print(f"[+] Таблица '{table}': добавлена колонка '{col.name}'")

    def _alter_column(self, cur, table, src, tgt):
        if src.is_serial or tgt.is_serial:
            return

        src_type = ddl.type_sql(src)
        tgt_type = ddl.type_sql(tgt)
        if src_type.as_string(self.target_conn) != tgt_type.as_string(self.target_conn):
            cur.execute(sql.SQL(
                "ALTER TABLE {t} ALTER COLUMN {c} TYPE {ty} USING {c}::{ty}"
            ).format(t=sql.Identifier(table), c=sql.Identifier(src.name), ty=src_type))
            print(f"[~] Таблица '{table}': тип колонки '{src.name}' приведён к образцу")

        if src.is_nullable != tgt.is_nullable:
            if src.is_nullable == 'NO':
                if self.target.column_has_nulls(table, src.name):
                    print(f"[!] Таблица '{table}': не могу выставить NOT NULL "
                          f"для '{src.name}' — есть NULL-значения")
                else:
                    cur.execute(sql.SQL(
                        "ALTER TABLE {} ALTER COLUMN {} SET NOT NULL"
                    ).format(sql.Identifier(table), sql.Identifier(src.name)))
            else:
                cur.execute(sql.SQL(
                    "ALTER TABLE {} ALTER COLUMN {} DROP NOT NULL"
                ).format(sql.Identifier(table), sql.Identifier(src.name)))

        if src.default != tgt.default:
            if src.default is None:
                cur.execute(sql.SQL(
                    "ALTER TABLE {} ALTER COLUMN {} DROP DEFAULT"
                ).format(sql.Identifier(table), sql.Identifier(src.name)))
            else:
                cur.execute(sql.SQL(
                    "ALTER TABLE {} ALTER COLUMN {} SET DEFAULT {}"
                ).format(sql.Identifier(table), sql.Identifier(src.name),
                         sql.SQL(src.default)))

    def sync_constraints(self, cur, table: str):
        """Переносит UNIQUE- и FOREIGN KEY-ограничения образца."""
        self._sync_objects(
            cur, table,
            self.source.unique_constraints(table),
            self.target.unique_constraints(table),
            add=self._add_constraint, drop=self._drop_constraint, kind="ограничение")
        self._sync_objects(
            cur, table,
            self.source.foreign_keys(table),
            self.target.foreign_keys(table),
            add=self._add_constraint, drop=self._drop_constraint, kind="внешний ключ")

    def sync_indexes(self, cur, table: str):
        self._sync_objects(
            cur, table,
            self.source.indexes(table),
            self.target.indexes(table),
            add=self._add_index, drop=self._drop_index, kind="индекс")

    def _sync_objects(self, cur, table, source_objs, target_objs, add, drop, kind):
        src_by_def = {o.definition: o for o in source_objs}
        tgt_by_def = {o.definition: o for o in target_objs}

        for definition, obj in src_by_def.items():
            if definition not in tgt_by_def:
                add(cur, table, obj)

        extra = [o for d, o in tgt_by_def.items() if d not in src_by_def]
        if extra:
            names = {o.name for o in extra}
            print(f"\n[!] В таблице '{table}' есть {kind} вне образца: {names}")
            if self.confirm("Удалить? (y/n): "):
                for obj in extra:
                    drop(cur, table, obj)

    def _add_constraint(self, cur, table, obj):
        cur.execute(sql.SQL("ALTER TABLE {} ADD CONSTRAINT {} {}").format(
            sql.Identifier(table), sql.Identifier(obj.name), sql.SQL(obj.definition)))
        print(f"[+] Таблица '{table}': добавлено ограничение '{obj.name}'")

    def _drop_constraint(self, cur, table, obj):
        cur.execute(sql.SQL("ALTER TABLE {} DROP CONSTRAINT {}").format(
            sql.Identifier(table), sql.Identifier(obj.name)))
        print(f"[-] Таблица '{table}': удалено ограничение '{obj.name}'")

    def _add_index(self, cur, table, obj):
        cur.execute(sql.SQL(obj.definition))
        print(f"[+] Таблица '{table}': создан индекс '{obj.name}'")

    def _drop_index(self, cur, table, obj):
        cur.execute(sql.SQL("DROP INDEX {}").format(sql.Identifier(obj.name)))
        print(f"[-] Таблица '{table}': удалён индекс '{obj.name}'")
