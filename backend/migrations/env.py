"""Migrations run as the database owner (MIGRATION_DATABASE_URL), never as the app's own role."""

import os

from alembic import context
from sqlalchemy import create_engine

from app import models  # noqa: F401  (registers the tables)
from app.db import Base

url = context.config.attributes.get("url") or os.environ.get(
    "MIGRATION_DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54329/behest"
)


def ours(obj, name, type_, reflected, compare_to) -> bool:
    # LangGraph's checkpoint tables are created by a migration but have no model here.
    table = name if type_ == "table" else getattr(getattr(obj, "table", None), "name", "")
    return not (table or "").startswith("checkpoint")


engine = create_engine(url)
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata, include_object=ours)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
