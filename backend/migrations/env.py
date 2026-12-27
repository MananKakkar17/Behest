"""Migrations run as the database owner (MIGRATION_DATABASE_URL), never as the app's own role."""

import os

from alembic import context
from sqlalchemy import create_engine

from app import models  # noqa: F401  (registers the tables)
from app.db import Base

url = context.config.attributes.get("url") or os.environ.get(
    "MIGRATION_DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:54329/behest"
)

engine = create_engine(url)
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
