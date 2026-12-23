"""The migrated schema must be complete before destructive fixture cleanup."""
import pytest
from sqlalchemy import Column, Integer, MetaData, Table, create_engine


def test_missing_migrated_table_fails_instead_of_create_all():
    from tests.conftest import _check_migration_schema
    engine = create_engine("sqlite:///:memory:")
    metadata = MetaData()
    Table("present", metadata, Column("id", Integer))
    Table("forgotten_by_migration", metadata, Column("id", Integer))
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE present (id INTEGER)")
    class Base:
        pass
    Base.metadata = metadata
    with pytest.raises(RuntimeError, match="forgotten_by_migration"):
        _check_migration_schema(engine, Base)
    assert "forgotten_by_migration" not in __import__("sqlalchemy").inspect(engine).get_table_names()


def test_missing_migrated_column_fails():
    from tests.conftest import _check_migration_schema
    engine = create_engine("sqlite:///:memory:")
    metadata = MetaData()
    Table("present", metadata, Column("id", Integer), Column("unmigrated", Integer))
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE present (id INTEGER)")
    class Base:
        pass
    Base.metadata = metadata
    with pytest.raises(RuntimeError, match="unmigrated"):
        _check_migration_schema(engine, Base)
