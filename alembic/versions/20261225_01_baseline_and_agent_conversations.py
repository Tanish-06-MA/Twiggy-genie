"""Safely baseline the current schema and add agent conversation tables.

Revision ID: 20261225_01
Revises:
Create Date: 2026-12-25
"""

import re

from alembic import op
from sqlalchemy import CheckConstraint, UniqueConstraint, inspect, text

from backend.app.database import Base
from backend.app import models  # noqa: F401 - registers all baseline tables


revision = "20261225_01"
down_revision = None
branch_labels = None
depends_on = None


# Freeze the table set represented by this baseline. Future schema changes must
# use a new explicit revision and must not be added to this list.
BASELINE_TABLE_NAMES = frozenset(
    {
        "restaurants",
        "dishes",
        "users",
        "carts",
        "cart_items",
        "order_confirmations",
        "orders",
        "order_items",
        "agent_conversations",
        "agent_turns",
        "agent_messages",
    }
)


class BaselineSchemaError(RuntimeError):
    """Raised when existing application tables do not match model metadata."""


def _type_signature(sql_type, dialect) -> str:
    """Use the active dialect's DDL spelling to compare reflected SQL types.

    This accounts for dialect variants such as SQLAlchemy Uuid becoming
    CHAR(32) on SQLite and UUID on PostgreSQL.
    """
    signature = re.sub(r"\s+", " ", sql_type.compile(dialect=dialect)).strip().upper()
    # PostgreSQL's unqualified FLOAT is its float8 type, also reflected as
    # DOUBLE PRECISION. Keep explicit FLOAT(p) spellings intact so precision
    # differences continue to fail schema validation.
    if dialect.name == "postgresql" and signature == "FLOAT":
        return "DOUBLE PRECISION"
    return signature


def _sql_signature(expression: str) -> str:
    """Normalize reflected SQL expressions without depending on object names."""
    normalized = expression.lower()
    normalized = re.sub(
        r"::\s*(?:character varying|varchar|text|integer|bigint|smallint|numeric)(?:\s*\[\])?",
        "",
        normalized,
    )
    # PostgreSQL may reflect `x IN (...)` as `x = ANY (ARRAY[...])`.
    normalized = re.sub(r"=\s*any\s*\(\s*\(?\s*array\s*\[", " in (", normalized)
    return re.sub(r"[\s\"`\[\]()]+", "", normalized)


def _dialect_option(options, dialect_name: str, option_name: str):
    """Read SQLAlchemy metadata's nested options or Inspector's flat options."""
    nested = options.get(dialect_name)
    if nested is not None:
        return nested.get(option_name)
    return options.get(f"{dialect_name}_{option_name}", options.get(option_name))


def _normalized_deferrability(options, dialect_name: str):
    # SQLite reflection does not expose these properties. Compare them only on
    # dialects whose Inspector provides them (PostgreSQL in this project).
    if dialect_name != "postgresql":
        return (None, None)
    deferrable = options.get("deferrable")
    deferrable = True if deferrable is True else None
    initially = options.get("initially")
    initially = str(initially).upper() if initially and deferrable else None
    return deferrable, initially


def _unique_constraint_signature(columns, options, dialect_name: str):
    nulls_not_distinct = bool(
        _dialect_option(options, "postgresql", "nulls_not_distinct")
    ) if dialect_name == "postgresql" else False
    deferrable, initially = _normalized_deferrability(options, dialect_name)
    return (tuple(columns or ()), nulls_not_distinct, deferrable, initially)


def _index_options_signature(options, dialect_name: str):
    if dialect_name != "postgresql":
        return (None, False, (), False, None)
    where = _dialect_option(options, "postgresql", "where")
    ops = _dialect_option(options, "postgresql", "ops") or {}
    invalid = bool(_dialect_option(options, "postgresql", "invalid"))
    using = _dialect_option(options, "postgresql", "using")
    return (
        _sql_signature(str(where)) if where is not None else None,
        bool(_dialect_option(options, "postgresql", "nulls_not_distinct")),
        tuple(sorted((str(key), str(value)) for key, value in ops.items())),
        invalid,
        str(using).lower() if using is not None else None,
    )


def _index_signature(columns, unique: bool, options, dialect_name: str):
    return (tuple(columns or ()), bool(unique), *_index_options_signature(options, dialect_name))


def _foreign_key_signature(
    columns,
    referred_schema,
    referred_table,
    referred_columns,
    options,
    default_schema,
    dialect_name: str,
):
    ondelete = (options or {}).get("ondelete")
    onupdate = (options or {}).get("onupdate")
    deferrable, initially = _normalized_deferrability(options or {}, dialect_name)
    match = (options or {}).get("match") if dialect_name == "postgresql" else None
    return (
        tuple(columns or ()),
        None if referred_schema == default_schema else referred_schema,
        referred_table,
        tuple(referred_columns or ()),
        ondelete.upper() if ondelete else None,
        onupdate.upper() if onupdate else None,
        deferrable,
        initially,
        str(match).upper() if match else None,
    )


def _postgres_constraint_options(bind, table_name: str) -> dict[tuple[str, str], dict]:
    """Read PostgreSQL UQ/PK timing options omitted by this SQLAlchemy Inspector.

    The installed PostgreSQL Inspector exposes NULLS NOT DISTINCT but its PK
    and unique-constraint reflection currently omits deferrability. Read those
    fields from pg_constraint so existing schemas can be compared faithfully.
    """
    if bind.dialect.name != "postgresql":
        return {}
    version = bind.dialect.server_version_info or (0,)
    nulls_expr = "i.indnullsnotdistinct" if version >= (15,) else "FALSE"
    query = text(
        "SELECT c.conname, c.contype, c.condeferrable, c.condeferred, "
        f"{nulls_expr} AS nulls_not_distinct "
        "FROM pg_catalog.pg_constraint AS c "
        "LEFT JOIN pg_catalog.pg_index AS i ON i.indexrelid = c.conindid "
        "WHERE c.conrelid = pg_catalog.to_regclass(:table_name) "
        "AND c.contype IN ('p', 'u')"
    )
    details = {}
    for row in bind.execute(query, {"table_name": table_name}).mappings():
        details[(row["contype"], row["conname"])] = {
            "deferrable": bool(row["condeferrable"]),
            "initially": (
                "DEFERRED" if row["condeferred"] else "IMMEDIATE"
            ) if row["condeferrable"] else None,
            "postgresql_nulls_not_distinct": bool(row["nulls_not_distinct"]),
        }
    return details


def _validate_existing_table(
    table, inspector, dialect, postgres_constraint_options=None
) -> list[str]:
    """Return structural mismatches for one existing table, ignoring names."""
    table_name = table.name
    issues: list[str] = []
    actual_columns = {column["name"]: column for column in inspector.get_columns(table_name)}

    for column in table.columns:
        actual = actual_columns.get(column.name)
        if actual is None:
            issues.append(f"missing column {column.name!r}")
            continue
        expected_type = _type_signature(column.type, dialect)
        actual_type = _type_signature(actual["type"], dialect)
        if expected_type != actual_type:
            issues.append(
                f"column {column.name!r} has type {actual_type}, expected {expected_type}"
            )
        if bool(actual["nullable"]) != bool(column.nullable):
            issues.append(
                f"column {column.name!r} nullable={actual['nullable']}, expected {column.nullable}"
            )

    expected_pk = tuple(column.name for column in table.primary_key.columns)
    pk_info = inspector.get_pk_constraint(table_name) or {}
    actual_pk = tuple(pk_info.get("constrained_columns") or ())
    if actual_pk != expected_pk:
        issues.append(f"primary key is {actual_pk or 'missing'}, expected {expected_pk}")
    expected_pk_timing = _normalized_deferrability(
        {
            "deferrable": table.primary_key.deferrable,
            "initially": table.primary_key.initially,
        },
        dialect.name,
    )
    actual_pk_options = dict(pk_info.get("dialect_options") or {})
    actual_pk_options.update(postgres_constraint_options.get(("p", pk_info.get("name")), {}))
    actual_pk_timing = _normalized_deferrability(actual_pk_options, dialect.name)
    if actual_pk_timing != expected_pk_timing:
        issues.append(
            f"primary key deferrability is {actual_pk_timing}, expected {expected_pk_timing}"
        )

    expected_fks = {
        _foreign_key_signature(
            [element.parent.name for element in constraint.elements],
            constraint.elements[0].column.table.schema,
            constraint.elements[0].column.table.name,
            [element.column.name for element in constraint.elements],
            {
                "ondelete": constraint.ondelete,
                "onupdate": constraint.onupdate,
                "deferrable": constraint.deferrable,
                "initially": constraint.initially,
                "match": constraint.match,
            },
            inspector.default_schema_name,
            dialect.name,
        )
        for constraint in table.foreign_key_constraints
    }
    actual_fks = {
        _foreign_key_signature(
            fk.get("constrained_columns"),
            fk.get("referred_schema"),
            fk.get("referred_table"),
            fk.get("referred_columns"),
            fk.get("options"),
            inspector.default_schema_name,
            dialect.name,
        )
        for fk in inspector.get_foreign_keys(table_name)
    }
    for missing_fk in sorted(expected_fks - actual_fks, key=repr):
        issues.append(f"missing foreign key {missing_fk}")
    for unexpected_fk in sorted(actual_fks - expected_fks, key=repr):
        issues.append(f"unexpected foreign key {unexpected_fk}")

    postgres_constraint_options = postgres_constraint_options or {}
    expected_uniques = set()
    for constraint in table.constraints:
        if not isinstance(constraint, UniqueConstraint):
            continue
        options = dict(constraint.dialect_options)
        options.update(
            deferrable=constraint.deferrable,
            initially=constraint.initially,
        )
        expected_uniques.add(
            _unique_constraint_signature(
                [column.name for column in constraint.columns], options, dialect.name
            )
        )

    actual_uniques = set()
    for item in inspector.get_unique_constraints(table_name):
        options = dict(item.get("dialect_options") or {})
        options.update(
            postgres_constraint_options.get(("u", item.get("name")), {})
        )
        actual_uniques.add(
            _unique_constraint_signature(
                item.get("column_names"), options, dialect.name
            )
        )
    actual_indexes = inspector.get_indexes(table_name)
    actual_uniques.update(
        _unique_constraint_signature(
            index.get("column_names"),
            index.get("dialect_options") or {},
            dialect.name,
        )
        for index in actual_indexes
        if index.get("unique") and not index.get("duplicates_constraint")
    )
    expected_uniques.update(
        _unique_constraint_signature(
            [expression.name for expression in index.expressions],
            index.dialect_options,
            dialect.name,
        )
        for index in table.indexes
        if index.unique and all(getattr(expression, "name", None) for expression in index.expressions)
    )
    for missing_unique in sorted(expected_uniques - actual_uniques):
        issues.append(f"missing unique constraint or index on {missing_unique}")
    for unexpected_unique in sorted(actual_uniques - expected_uniques):
        issues.append(f"unexpected unique constraint or index on {unexpected_unique}")

    expected_indexes = {
        _index_signature(
            [expression.name for expression in index.expressions],
            bool(index.unique),
            index.dialect_options,
            dialect.name,
        )
        for index in table.indexes
        if all(getattr(expression, "name", None) for expression in index.expressions)
    }
    actual_index_signatures = {
        _index_signature(
            index.get("column_names"),
            bool(index.get("unique")),
            index.get("dialect_options") or {},
            dialect.name,
        )
        for index in actual_indexes
        if not index.get("duplicates_constraint")
    }
    for missing_index in sorted(expected_indexes - actual_index_signatures, key=repr):
        issues.append(f"missing index on {missing_index[0]} (unique={missing_index[1]})")
    for unexpected_index in sorted(actual_index_signatures - expected_indexes, key=repr):
        issues.append(f"unexpected index on {unexpected_index[0]} (unique={unexpected_index[1]})")

    expected_checks = {
        _sql_signature(str(constraint.sqltext))
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    actual_checks = {
        _sql_signature(check.get("sqltext", ""))
        for check in inspector.get_check_constraints(table_name)
    }
    for missing_check in sorted(expected_checks - actual_checks):
        issues.append(f"missing check constraint {missing_check!r}")
    for unexpected_check in sorted(actual_checks - expected_checks):
        issues.append(f"unexpected check constraint {unexpected_check!r}")

    return issues


def _validate_existing_schema(bind, tables) -> None:
    inspector = inspect(bind)
    existing_names = set(inspector.get_table_names())
    issues = []
    for table in tables:
        if table.name not in existing_names:
            continue
        pg_options = _postgres_constraint_options(bind, table.name)
        for detail in _validate_existing_table(
            table, inspector, bind.dialect, pg_options
        ):
            issues.append(f"- {table.name}: {detail}")

    if issues:
        details = "\n".join(issues)
        raise BaselineSchemaError(
            "Existing application schema does not match SQLAlchemy metadata. "
            "No application tables were created. Repair or back up and reconcile "
            "the listed schema differences, then rerun `alembic upgrade head`.\n"
            f"{details}"
        )

    # PostgreSQL exclusion constraints are not returned by Inspector's generic
    # constraint APIs. The project metadata defines none, so reject any on a
    # baseline table rather than letting a restrictive dialect-specific rule pass.
    if bind.dialect.name == "postgresql":
        for table in tables:
            if table.name not in existing_names:
                continue
            exclusions = bind.execute(
                text(
                    "SELECT pg_get_constraintdef(c.oid) "
                    "FROM pg_constraint AS c "
                    "WHERE c.contype = 'x' AND c.conrelid = to_regclass(:table_name)"
                ),
                {"table_name": table.name},
            ).scalars()
            for definition in exclusions:
                raise BaselineSchemaError(
                    f"Existing application schema does not match SQLAlchemy metadata. "
                    f"No application tables were created. Table {table.name!r} has "
                    f"unexpected exclusion constraint {definition!r}. Remove or reconcile "
                    "it manually, then rerun `alembic upgrade head`."
                )


def upgrade() -> None:
    bind = op.get_bind()
    tables = [
        table
        for table in Base.metadata.sorted_tables
        if table.name in BASELINE_TABLE_NAMES
    ]
    # Validate every existing baseline table before creating anything. create_all
    # alone skips existing tables without checking their shape and would let
    # Alembic stamp a partial schema as complete.
    _validate_existing_schema(bind, tables)

    # Existing tables now match metadata and are left untouched. Missing tables
    # are created in FK dependency order; no existing data is rewritten.
    Base.metadata.create_all(bind=bind, tables=tables, checkfirst=True)


def downgrade() -> None:
    # The baseline can be applied to a database with existing commerce data, so
    # it is intentionally irreversible. Never drop baseline or agent tables here.
    pass
