from datetime import datetime
from sqlalchemy import (
    String, Integer, Float, Text, Boolean, DateTime, ForeignKey, JSON,
    Enum as SAEnum, create_engine, UniqueConstraint
)
from sqlalchemy.orm import (
    DeclarativeBase, Mapped, mapped_column, relationship, Session, sessionmaker
)
import enum

from shadow.config import settings


class Base(DeclarativeBase):
    pass


class CreatorStatus(str, enum.Enum):
    DISCOVERED = "discovered"
    AUDITED = "audited"
    VELOCITY_CHECKED = "velocity_checked"
    BLUEPRINT_GENERATED = "blueprint_generated"
    DM_QUEUED = "dm_queued"
    DM_SENT = "dm_sent"
    DM_OPENED = "dm_opened"
    LINK_CLICKED = "link_clicked"
    CONVERTED = "converted"
    SKIPPED = "skipped"
    FAILED = "failed"


class Creator(Base):
    """A discovered ICP target."""
    __tablename__ = "creators"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instagram_handle: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    display_name: Mapped[str | None] = mapped_column(String(255))
    bio: Mapped[str | None] = mapped_column(Text)
    follower_count: Mapped[int] = mapped_column(Integer, default=0)
    following_count: Mapped[int] = mapped_column(Integer, default=0)
    post_count: Mapped[int] = mapped_column(Integer, default=0)
    avg_likes: Mapped[float] = mapped_column(Float, default=0)
    avg_comments: Mapped[float] = mapped_column(Float, default=0)
    avg_views: Mapped[float] = mapped_column(Float, default=0)
    engagement_rate: Mapped[float] = mapped_column(Float, default=0)
    posts_per_week: Mapped[float] = mapped_column(Float, default=0)
    is_business_account: Mapped[bool | None] = mapped_column(Boolean)

    # Agent A output
    niche: Mapped[str | None] = mapped_column(String(255))
    sub_niche: Mapped[str | None] = mapped_column(String(255))
    content_pillars: Mapped[dict | None] = mapped_column(JSON)
    brand_tone: Mapped[str | None] = mapped_column(String(255))
    audience_demo: Mapped[str | None] = mapped_column(String(255))
    weaknesses: Mapped[list | None] = mapped_column(JSON)
    audit_summary: Mapped[str | None] = mapped_column(Text)

    # Agent B output
    competitors: Mapped[list | None] = mapped_column(JSON)
    missed_trends: Mapped[list | None] = mapped_column(JSON)
    top_competitor_spike: Mapped[dict | None] = mapped_column(JSON)

    status: Mapped[str] = mapped_column(
        SAEnum(CreatorStatus), default=CreatorStatus.DISCOVERED, index=True
    )
    discovered_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    audited_at: Mapped[datetime | None] = mapped_column(DateTime)
    velocity_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    blueprint_generated_at: Mapped[datetime | None] = mapped_column(DateTime)
    dm_sent_at: Mapped[datetime | None] = mapped_column(DateTime)

    blueprint: Mapped["Blueprint | None"] = relationship(back_populates="creator", uselist=False)
    dm_record: Mapped["DMRecord | None"] = relationship(back_populates="creator", uselist=False)


class CompetitorPost(Base):
    """Tracked posts from competitors of ICP targets."""
    __tablename__ = "competitor_posts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    creator_handle: Mapped[str] = mapped_column(String(255), index=True)
    competitor_handle: Mapped[str] = mapped_column(String(255), index=True)
    post_shortcode: Mapped[str] = mapped_column(String(255), unique=True)
    post_type: Mapped[str | None] = mapped_column(String(50))
    caption: Mapped[str | None] = mapped_column(Text)
    views: Mapped[int] = mapped_column(Integer, default=0)
    likes: Mapped[int] = mapped_column(Integer, default=0)
    comments: Mapped[int] = mapped_column(Integer, default=0)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime)

    velocity: Mapped[float | None] = mapped_column(Float)
    zscore: Mapped[float | None] = mapped_column(Float)
    is_spike: Mapped[bool] = mapped_column(Boolean, default=False)
    detected_format: Mapped[str | None] = mapped_column(String(100))

    scraped_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("competitor_handle", "post_shortcode"),
    )


class Blueprint(Base):
    """The personalized content blueprint sent to a creator."""
    __tablename__ = "blueprints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    creator_id: Mapped[int] = mapped_column(ForeignKey("creators.id"), unique=True)

    # The trend they're missing
    competitor_handle: Mapped[str] = mapped_column(String(255))
    spike_post_shortcode: Mapped[str | None] = mapped_column(String(255))
    spike_views: Mapped[int] = mapped_column(Integer, default=0)
    spike_multiplier: Mapped[float] = mapped_column(Float, default=0)
    spike_format: Mapped[str | None] = mapped_column(String(100))

    # The blueprint content
    headline: Mapped[str] = mapped_column(Text)
    hook: Mapped[str] = mapped_column(Text)
    beat_structure: Mapped[list | None] = mapped_column(JSON)
    adaptation_rationale: Mapped[str | None] = mapped_column(Text)
    full_dm_message: Mapped[str] = mapped_column(Text)

    # Tracking link
    tracking_url: Mapped[str] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    creator: Mapped["Creator"] = relationship(back_populates="blueprint")


class DMRecord(Base):
    """Tracks DM delivery and engagement."""
    __tablename__ = "dm_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    creator_id: Mapped[int] = mapped_column(ForeignKey("creators.id"), unique=True)
    sender_account: Mapped[str] = mapped_column(String(255))
    blueprint_id: Mapped[int] = mapped_column(ForeignKey("blueprints.id"))

    sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    delivered: Mapped[bool] = mapped_column(Boolean, default=False)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime)
    link_clicked_at: Mapped[datetime | None] = mapped_column(DateTime)
    replied: Mapped[bool] = mapped_column(Boolean, default=False)
    reply_text: Mapped[str | None] = mapped_column(Text)
    converted: Mapped[bool] = mapped_column(Boolean, default=False)

    error: Mapped[str | None] = mapped_column(Text)

    creator: Mapped["Creator"] = relationship(back_populates="dm_record")


class SenderAccount(Base):
    """Warmed-up Instagram accounts for sending DMs."""
    __tablename__ = "sender_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(255), unique=True)
    session_file: Mapped[str] = mapped_column(Text)
    is_warmed: Mapped[bool] = mapped_column(Boolean, default=False)
    warmup_started_at: Mapped[datetime | None] = mapped_column(DateTime)
    daily_sends_today: Mapped[int] = mapped_column(Integer, default=0)
    last_send_at: Mapped[datetime | None] = mapped_column(DateTime)
    total_sends: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_flagged: Mapped[bool] = mapped_column(Boolean, default=False)


engine = create_engine(settings.database_url, echo=False)
SessionLocal = sessionmaker(bind=engine)


def init_db():
    Base.metadata.create_all(engine)


def get_db() -> Session:
    return SessionLocal()
