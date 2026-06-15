from psycopg2 import sql

from .models import Column

_SERIAL_BY_TYPE = {
    'integer': 'SERIAL',
    'bigint': 'BIGSERIAL',
    'smallint': 'SMALLSERIAL',
}


def type_sql(col: Column) -> sql.Composable:
    """SQL-тип колонки с учётом длины/точности."""
    if col.data_type == 'character varying':
        return (sql.SQL("VARCHAR({})".format(col.char_max_len))
                if col.char_max_len else sql.SQL("VARCHAR"))
    if col.data_type == 'character':
        return (sql.SQL("CHAR({})".format(col.char_max_len))
                if col.char_max_len else sql.SQL("CHAR"))
    if col.data_type == 'numeric' and col.num_precision:
        return sql.SQL("NUMERIC({},{})".format(col.num_precision, col.num_scale or 0))
    return sql.SQL(col.data_type.upper())


def column_def(col: Column) -> sql.Composable:
    """Определение колонки для CREATE TABLE / ADD COLUMN."""
    if col.is_serial:
        serial = sql.SQL(_SERIAL_BY_TYPE.get(col.data_type, 'SERIAL'))
        return sql.SQL("{} {}").format(sql.Identifier(col.name), serial)

    definition = sql.SQL("{} {}").format(sql.Identifier(col.name), type_sql(col))
    if col.is_nullable == 'NO':
        definition = sql.SQL("{} NOT NULL").format(definition)
    if col.default is not None:
        definition = sql.SQL("{} DEFAULT {}").format(definition, sql.SQL(col.default))
    return definition
