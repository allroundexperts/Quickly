"""SQLAlchemy models for the LinkedIn channel.

LinkedIn outreach lives beside email outreach: its own accounts, lead lists and
campaigns, sharing Quickly's users, settings, notifications and Unibox. Tables are
created by ``Base.metadata.create_all`` in :func:`app.database.init_db`.
"""

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.database import Base
from app.security import EncryptedText
from app.time import utcnow as _utcnow


# Account status values
ACCOUNT_PENDING_LOGIN = "pending_login"  # created, never signed in
ACCOUNT_ACTIVE = "active"
ACCOUNT_PAUSED = "paused"  # paused by the user
ACCOUNT_NEEDS_RELOGIN = "needs_relogin"  # session cookie stopped working
ACCOUNT_RESTRICTED = "restricted"  # checkpoint or restriction seen; automation stopped
ACCOUNT_STATUSES = (
    ACCOUNT_PENDING_LOGIN,
    ACCOUNT_ACTIVE,
    ACCOUNT_PAUSED,
    ACCOUNT_NEEDS_RELOGIN,
    ACCOUNT_RESTRICTED,
)

PROXY_PROTOCOLS = ("http", "https", "socks5")


class LinkedInAccount(Base):
    """A LinkedIn account automated through its own residential proxy and browser profile."""

    __tablename__ = "linkedin_account"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    status = Column(String(32), nullable=False, default=ACCOUNT_PENDING_LOGIN)
    status_reason = Column(Text, nullable=True, default=None)
    profile_name = Column(String(255), nullable=True, default=None)
    profile_url = Column(String(512), nullable=True, default=None)

    proxy_protocol = Column(String(16), nullable=False, default="http")
    proxy_host = Column(String(255), nullable=False)
    proxy_port = Column(Integer, nullable=False)
    proxy_username = Column(String(255), nullable=True, default=None)
    proxy_password = Column(EncryptedText, nullable=True, default=None)
    proxy_ip = Column(String(64), nullable=True, default=None)
    proxy_country = Column(String(8), nullable=True, default=None)
    proxy_checked_at = Column(DateTime, nullable=True, default=None)

    # JSON list of LinkedIn cookies, Fernet-encrypted at rest. Passwords are never stored.
    session_cookies = Column(EncryptedText, nullable=True, default=None)
    session_saved_at = Column(DateTime, nullable=True, default=None)
    # Fixed browser identity: user agent, viewport, locale, timezone.
    fingerprint = Column(JSON, nullable=True, default=None)

    timezone = Column(String(64), nullable=False, default="UTC")
    work_start = Column(String(5), nullable=False, default="09:00")
    work_end = Column(String(5), nullable=False, default="18:00")
    # 0=Mon .. 6=Sun
    work_days = Column(JSON, nullable=False, default=lambda: [0, 1, 2, 3, 4])
    daily_invite_cap = Column(Integer, nullable=False, default=15)
    weekly_invite_cap = Column(Integer, nullable=False, default=80)
    daily_message_cap = Column(Integer, nullable=False, default=20)
    warmup_enabled = Column(Boolean, nullable=False, default=True)
    warmup_started_at = Column(DateTime, nullable=True, default=None)

    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    campaign_accounts = relationship("LinkedInCampaignAccount", back_populates="account", cascade="all, delete-orphan")
    actions = relationship("LinkedInAction", back_populates="account", cascade="all, delete-orphan")
    conversations = relationship("LinkedInConversation", back_populates="account", cascade="all, delete-orphan")


class LinkedInLeadList(Base):
    """An uploaded CSV of LinkedIn profiles."""

    __tablename__ = "linkedin_lead_list"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    file_name = Column(String(255), nullable=True, default=None)
    created_at = Column(DateTime, default=_utcnow)
    members = relationship("LinkedInLeadListMember", back_populates="lead_list", cascade="all, delete-orphan")


class LinkedInLead(Base):
    """A person on LinkedIn, unique by normalized profile URL."""

    __tablename__ = "linkedin_lead"
    id = Column(Integer, primary_key=True, index=True)
    profile_url = Column(String(512), nullable=False, unique=True, index=True)
    first_name = Column(String(255), nullable=True, default=None)
    last_name = Column(String(255), nullable=True, default=None)
    company = Column(String(255), nullable=True, default=None)
    title = Column(String(255), nullable=True, default=None)
    custom_data = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=_utcnow)
    lists = relationship("LinkedInLeadListMember", back_populates="lead", cascade="all, delete-orphan")


class LinkedInLeadListMember(Base):
    __tablename__ = "linkedin_lead_list_member"
    __table_args__ = (UniqueConstraint("list_id", "lead_id", name="uq_linkedin_list_lead"),)
    id = Column(Integer, primary_key=True, index=True)
    list_id = Column(Integer, ForeignKey("linkedin_lead_list.id", ondelete="CASCADE"), nullable=False, index=True)
    lead_id = Column(Integer, ForeignKey("linkedin_lead.id", ondelete="CASCADE"), nullable=False, index=True)
    added_at = Column(DateTime, default=_utcnow)
    lead_list = relationship("LinkedInLeadList", back_populates="members")
    lead = relationship("LinkedInLead", back_populates="lists")


class LinkedInCampaign(Base):
    __tablename__ = "linkedin_campaign"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    status = Column(String(16), nullable=False, default="draft")  # draft | active | paused | finished
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    steps = relationship("LinkedInStep", back_populates="campaign", order_by="LinkedInStep.position", cascade="all, delete-orphan")
    accounts = relationship("LinkedInCampaignAccount", back_populates="campaign", cascade="all, delete-orphan")
    leads = relationship("LinkedInCampaignLead", back_populates="campaign", cascade="all, delete-orphan")


class LinkedInCampaignAccount(Base):
    __tablename__ = "linkedin_campaign_account"
    __table_args__ = (UniqueConstraint("campaign_id", "account_id", name="uq_linkedin_campaign_account"),)
    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(Integer, ForeignKey("linkedin_campaign.id", ondelete="CASCADE"), nullable=False)
    account_id = Column(Integer, ForeignKey("linkedin_account.id", ondelete="CASCADE"), nullable=False)
    campaign = relationship("LinkedInCampaign", back_populates="accounts")
    account = relationship("LinkedInAccount", back_populates="campaign_accounts")


class LinkedInStep(Base):
    """One step of a LinkedIn campaign: a connection request, then messages."""

    __tablename__ = "linkedin_step"
    __table_args__ = (UniqueConstraint("campaign_id", "position", name="uq_linkedin_step_position"),)
    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(Integer, ForeignKey("linkedin_campaign.id", ondelete="CASCADE"), nullable=False)
    position = Column(Integer, nullable=False)
    step_type = Column(String(16), nullable=False)  # connect | message
    # Days after the previous step; for the first message, days after the request is accepted.
    wait_days = Column(Integer, nullable=False, default=0)
    # Supports {{first_name}}, {{last_name}}, {{company}}, {{title}} and custom fields.
    body = Column(Text, nullable=True, default=None)
    campaign = relationship("LinkedInCampaign", back_populates="steps")


class LinkedInCampaignLead(Base):
    __tablename__ = "linkedin_campaign_lead"
    __table_args__ = (
        UniqueConstraint("campaign_id", "lead_id", name="uq_linkedin_campaign_lead"),
        Index("ix_linkedin_campaign_lead_due", "state", "next_action_at"),
    )
    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(Integer, ForeignKey("linkedin_campaign.id", ondelete="CASCADE"), nullable=False)
    lead_id = Column(Integer, ForeignKey("linkedin_lead.id", ondelete="CASCADE"), nullable=False)
    account_id = Column(Integer, ForeignKey("linkedin_account.id", ondelete="SET NULL"), nullable=True)
    # queued | invited | connected | messaging | replied | finished | failed | skipped
    state = Column(String(16), nullable=False, default="queued")
    current_step = Column(Integer, nullable=False, default=0)
    next_action_at = Column(DateTime, nullable=True, default=None)
    invited_at = Column(DateTime, nullable=True, default=None)
    connected_at = Column(DateTime, nullable=True, default=None)
    replied_at = Column(DateTime, nullable=True, default=None)
    error = Column(Text, nullable=True, default=None)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    campaign = relationship("LinkedInCampaign", back_populates="leads")
    lead = relationship("LinkedInLead")
    account = relationship("LinkedInAccount")


class LinkedInAction(Base):
    """Every action the worker takes, scheduled or done. Limits and the activity log read from here."""

    __tablename__ = "linkedin_action"
    __table_args__ = (
        Index("ix_linkedin_action_account_type_done", "account_id", "action_type", "done_at"),
        Index("ix_linkedin_action_status_scheduled", "status", "scheduled_at"),
    )
    id = Column(Integer, primary_key=True, index=True)
    account_id = Column(Integer, ForeignKey("linkedin_account.id", ondelete="CASCADE"), nullable=False)
    campaign_lead_id = Column(Integer, ForeignKey("linkedin_campaign_lead.id", ondelete="SET NULL"), nullable=True)
    # invite | message | withdraw | reply | check_accepts | sync_inbox
    action_type = Column(String(16), nullable=False)
    # scheduled | running | done | failed | cancelled
    status = Column(String(16), nullable=False, default="scheduled")
    payload = Column(JSON, nullable=True, default=None)
    scheduled_at = Column(DateTime, nullable=False)
    started_at = Column(DateTime, nullable=True, default=None)
    done_at = Column(DateTime, nullable=True, default=None)
    error = Column(Text, nullable=True, default=None)
    created_at = Column(DateTime, default=_utcnow)
    account = relationship("LinkedInAccount", back_populates="actions")


class LinkedInConversation(Base):
    __tablename__ = "linkedin_conversation"
    __table_args__ = (UniqueConstraint("account_id", "thread_urn", name="uq_linkedin_conversation_thread"),)
    id = Column(Integer, primary_key=True, index=True)
    account_id = Column(Integer, ForeignKey("linkedin_account.id", ondelete="CASCADE"), nullable=False, index=True)
    lead_id = Column(Integer, ForeignKey("linkedin_lead.id", ondelete="SET NULL"), nullable=True)
    thread_urn = Column(String(255), nullable=False)
    participant_name = Column(String(255), nullable=True, default=None)
    participant_url = Column(String(512), nullable=True, default=None)
    last_message_at = Column(DateTime, nullable=True, default=None, index=True)
    unread = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=_utcnow)
    account = relationship("LinkedInAccount", back_populates="conversations")
    lead = relationship("LinkedInLead")
    messages = relationship(
        "LinkedInMessage",
        back_populates="conversation",
        order_by="LinkedInMessage.sent_at",
        cascade="all, delete-orphan",
    )


class LinkedInMessage(Base):
    __tablename__ = "linkedin_message"
    id = Column(Integer, primary_key=True, index=True)
    conversation_id = Column(Integer, ForeignKey("linkedin_conversation.id", ondelete="CASCADE"), nullable=False, index=True)
    direction = Column(String(8), nullable=False)  # inbound | outbound
    body = Column(Text, nullable=False, default="")
    sent_at = Column(DateTime, nullable=False)
    message_urn = Column(String(255), nullable=True, unique=True)
    conversation = relationship("LinkedInConversation", back_populates="messages")
