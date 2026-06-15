from dataclasses import dataclass


@dataclass(frozen=True)
class Column:
    """Описание колонки из information_schema.columns."""
    name: str
    data_type: str
    char_max_len: int | None
    num_precision: int | None
    num_scale: int | None
    is_nullable: str          # 'YES' / 'NO'
    default: str | None

    @property
    def is_serial(self) -> bool:
        # SERIAL разворачивается в DEFAULT nextval('..._seq'::regclass)
        return self.default is not None and 'nextval(' in self.default


@dataclass(frozen=True)
class Constraint:
    """UNIQUE / FOREIGN KEY ограничение. definition — готовый кусок DDL."""
    name: str
    definition: str
    ref_table: str | None = None 


@dataclass(frozen=True)
class Index:
    """Индекс, не обслуживающий ограничение (обычный CREATE INDEX)."""
    name: str
    definition: str
