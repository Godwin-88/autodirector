"""Add baby news tables

Revision ID: 8e3f4a5b6c7d
Revises: 7d2e3f4a5b6c
Create Date: 2026-12-30 13:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "8e3f4a5b6c7d"
down_revision = "7d2e3f4a5b6c"
branch_labels = None
depends_on = None


def _id():
    return sa.Column("id", sa.Uuid(), primary_key=True)


def _fk(name, target, ondelete="CASCADE", nullable=False):
    return sa.Column(name, sa.Uuid(), sa.ForeignKey(target, ondelete=ondelete), nullable=nullable)


def _time(name, nullable=True):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "news_shows",
        _id(),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("country", sa.String(2), nullable=False),
        sa.Column("premise", sa.Text(), nullable=False),
        sa.Column("location", sa.Text(), nullable=False),
        sa.Column("language", sa.String(80), nullable=False),
        sa.Column("style_prompt", sa.Text(), nullable=False),
        sa.Column("running_gags", sa.Text(), nullable=False),
        sa.Column("music_key", sa.Text()),
        sa.Column("destination_url", sa.Text(), nullable=False),
        _time("created_at"),
    )
    op.create_table(
        "news_characters",
        _id(),
        _fk("show_id", "news_shows.id"),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("based_on", sa.String(120), nullable=False),
        sa.Column("aliases", sa.JSON(), nullable=False),
        sa.Column("camp", sa.String(80), nullable=False),
        sa.Column("personality", sa.Text(), nullable=False),
        sa.Column("voice", sa.String(80), nullable=False),
        sa.Column("rate", sa.Integer(), nullable=False),
        sa.Column("pitch", sa.Integer(), nullable=False),
        sa.Column("image_key", sa.Text()),
        _time("created_at"),
        sa.UniqueConstraint("show_id", "name"),
    )
    op.create_table(
        "news_topics",
        _id(),
        sa.Column("country", sa.String(2), nullable=False, index=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("keywords", sa.JSON(), nullable=False),
        sa.Column("articles", sa.JSON(), nullable=False),
        sa.Column("trending_on", sa.JSON(), nullable=False),
        sa.Column("source_count", sa.Integer(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("blocked_reason", sa.String(200)),
        sa.Column("fetched_at", sa.DateTime(timezone=True), index=True),
    )
    op.create_table(
        "news_episodes",
        _id(),
        _fk("show_id", "news_shows.id"),
        _fk("topic_id", "news_topics.id", ondelete="SET NULL", nullable=True),
        sa.Column("topic", sa.Text(), nullable=False),
        sa.Column("facts", sa.Text(), nullable=False),
        sa.Column("sources", sa.JSON(), nullable=False),
        sa.Column("target_secs", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("post_text", sa.Text(), nullable=False),
        sa.Column("hashtags", sa.JSON(), nullable=False),
        sa.Column("issues", sa.JSON(), nullable=False),
        sa.Column("teased", sa.JSON(), nullable=False),
        sa.Column("provider", sa.String(20)),
        sa.Column("preview_key", sa.Text()),
        sa.Column("final_key", sa.Text()),
        sa.Column("duration_secs", sa.Float()),
        sa.Column("error", sa.Text()),
        _time("approved_at"),
        _time("created_at"),
        _time("updated_at"),
    )
    op.create_table(
        "news_shots",
        _id(),
        _fk("episode_id", "news_episodes.id"),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("speaker", sa.String(80), nullable=False),
        sa.Column("line", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("camera", sa.String(120), nullable=False),
        sa.Column("preview_key", sa.Text()),
        sa.Column("wan_key", sa.Text()),
        sa.Column("error", sa.Text()),
    )
    op.create_table(
        "news_links",
        _id(),
        _fk("episode_id", "news_episodes.id"),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("code", sa.String(16), nullable=False, unique=True),
        sa.Column("clicks", sa.Integer(), nullable=False),
        sa.Column("signups", sa.Integer(), nullable=False),
        sa.Column("views", sa.Integer(), nullable=False),
        sa.UniqueConstraint("episode_id", "platform"),
    )
    op.create_table(
        "news_leads",
        _id(),
        _fk("show_id", "news_shows.id"),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("source_code", sa.String(16)),
        sa.Column("consent", sa.Boolean(), nullable=False),
        _time("created_at"),
        sa.UniqueConstraint("show_id", "email"),
    )


def downgrade() -> None:
    for table in ("news_leads", "news_links", "news_shots", "news_episodes",
                  "news_topics", "news_characters", "news_shows"):
        op.drop_table(table)
