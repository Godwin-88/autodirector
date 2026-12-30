"""Baby news: shows, cast, trending topics, episodes, shots and tracked links."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON, Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text,
    UniqueConstraint, Uuid,
)
from sqlalchemy.orm import relationship

from core.database import Base


def _now():
    return datetime.now(timezone.utc)


def _id():
    return Column(Uuid, primary_key=True, default=uuid.uuid4)


class NewsShow(Base):
    __tablename__ = "news_shows"

    id = _id()
    name = Column(String(120), nullable=False)
    country = Column(String(2), nullable=False, default="KE")
    premise = Column(Text, nullable=False, default="")
    location = Column(Text, nullable=False, default="")
    language = Column(String(80), nullable=False, default="English")
    style_prompt = Column(Text, nullable=False, default="")
    running_gags = Column(Text, nullable=False, default="")
    music_key = Column(Text, nullable=True)
    # Where tracked links and the landing page send people
    destination_url = Column(Text, nullable=False, default="")
    created_at = Column(DateTime(timezone=True), default=_now)

    characters = relationship(
        "NewsCharacter", back_populates="show", cascade="all, delete-orphan",
        order_by="NewsCharacter.created_at",
    )
    episodes = relationship(
        "NewsEpisode", back_populates="show", cascade="all, delete-orphan",
    )


class NewsCharacter(Base):
    __tablename__ = "news_characters"
    __table_args__ = (UniqueConstraint("show_id", "name"),)

    id = _id()
    show_id = Column(Uuid, ForeignKey("news_shows.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(80), nullable=False)          # e.g. "Baby Boss"
    based_on = Column(String(120), nullable=False, default="")  # real politician; empty = fictional
    aliases = Column(JSON, nullable=False, default=list)        # names used in headlines
    camp = Column(String(80), nullable=False, default="")       # used for fairness tracking
    personality = Column(Text, nullable=False, default="")
    voice = Column(String(80), nullable=False, default="en-KE-ChilembaNeural")
    rate = Column(Integer, nullable=False, default=0)           # percent
    pitch = Column(Integer, nullable=False, default=40)         # Hz
    image_key = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now)

    show = relationship("NewsShow", back_populates="characters")


class NewsTopic(Base):
    __tablename__ = "news_topics"

    id = _id()
    country = Column(String(2), nullable=False, index=True)
    title = Column(Text, nullable=False)
    keywords = Column(JSON, nullable=False, default=list)
    # [{title, source, url, published_at}]
    articles = Column(JSON, nullable=False, default=list)
    # Platforms where the topic is trending, e.g. ["google", "x"]
    trending_on = Column(JSON, nullable=False, default=list)
    source_count = Column(Integer, nullable=False, default=0)
    score = Column(Float, nullable=False, default=0.0)
    # Set when the topic breaks the content rules (deaths, violence, ...)
    blocked_reason = Column(String(200), nullable=True)
    fetched_at = Column(DateTime(timezone=True), default=_now, index=True)


class NewsEpisode(Base):
    __tablename__ = "news_episodes"

    id = _id()
    show_id = Column(Uuid, ForeignKey("news_shows.id", ondelete="CASCADE"), nullable=False)
    topic_id = Column(Uuid, ForeignKey("news_topics.id", ondelete="SET NULL"), nullable=True)
    topic = Column(Text, nullable=False)
    facts = Column(Text, nullable=False, default="")
    sources = Column(JSON, nullable=False, default=list)
    target_secs = Column(Integer, nullable=False, default=75)
    # writing | review | rendering | done | failed
    status = Column(String(20), nullable=False, default="writing")
    title = Column(Text, nullable=False, default="")
    post_text = Column(Text, nullable=False, default="")
    hashtags = Column(JSON, nullable=False, default=list)
    # Rule problems found in the script: [{severity, message}]
    issues = Column(JSON, nullable=False, default=list)
    # Camps that are the butt of a joke: {camp: joke_count}
    teased = Column(JSON, nullable=False, default=dict)
    provider = Column(String(20), nullable=True)        # preview | wan
    preview_key = Column(Text, nullable=True)
    final_key = Column(Text, nullable=True)
    duration_secs = Column(Float, nullable=True)
    error = Column(Text, nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)

    show = relationship("NewsShow", back_populates="episodes")
    shots = relationship(
        "NewsShot", back_populates="episode", cascade="all, delete-orphan",
        order_by="NewsShot.position",
    )
    links = relationship(
        "NewsLink", back_populates="episode", cascade="all, delete-orphan",
        order_by="NewsLink.platform",
    )


class NewsShot(Base):
    __tablename__ = "news_shots"

    id = _id()
    episode_id = Column(Uuid, ForeignKey("news_episodes.id", ondelete="CASCADE"), nullable=False)
    position = Column(Integer, nullable=False)
    speaker = Column(String(80), nullable=False)
    line = Column(Text, nullable=False)
    action = Column(Text, nullable=False, default="")
    camera = Column(String(120), nullable=False, default="medium close-up")
    # Finished clip per provider, so unchanged shots are never paid for twice
    preview_key = Column(Text, nullable=True)
    wan_key = Column(Text, nullable=True)
    error = Column(Text, nullable=True)

    episode = relationship("NewsEpisode", back_populates="shots")


class NewsLink(Base):
    """One tracked link per episode and platform."""
    __tablename__ = "news_links"
    __table_args__ = (UniqueConstraint("episode_id", "platform"),)

    id = _id()
    episode_id = Column(Uuid, ForeignKey("news_episodes.id", ondelete="CASCADE"), nullable=False)
    platform = Column(String(20), nullable=False)
    code = Column(String(16), nullable=False, unique=True)
    clicks = Column(Integer, nullable=False, default=0)
    signups = Column(Integer, nullable=False, default=0)
    views = Column(Integer, nullable=False, default=0)  # entered by hand

    episode = relationship("NewsEpisode", back_populates="links")


class NewsLead(Base):
    """Email sign-up from the landing page, stored only with consent."""
    __tablename__ = "news_leads"
    __table_args__ = (UniqueConstraint("show_id", "email"),)

    id = _id()
    show_id = Column(Uuid, ForeignKey("news_shows.id", ondelete="CASCADE"), nullable=False)
    email = Column(String(254), nullable=False)
    source_code = Column(String(16), nullable=True)
    consent = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), default=_now)
