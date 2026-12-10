"""adk schema for the assistant's agent sessions

Revision ID: 20251210_017
Revises: 20251125_016
Create Date: 2025-12-10

The shop assistant keeps its conversations in Postgres through Google ADK's
DatabaseSessionService. ADK creates and versions its own tables (sessions,
events, app_states, user_states, adk_internal_metadata) on first use. They
live in their own schema so they don't mix with the shop's tables, and so
Alembic autogenerate, which only compares the public schema, leaves them alone.

"""

from typing import Sequence, Union

from alembic import op

revision: str = "20251210_017"
down_revision: Union[str, Sequence[str], None] = "20251125_016"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS adk")


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS adk CASCADE")
