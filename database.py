from sqlalchemy import create_engine, event, Column, Integer, String, DateTime, Float, Text, Index, Boolean
from sqlalchemy.orm import sessionmaker, declarative_base
from config import Config
from timeutil import utcnow

# Database setup
_is_sqlite = Config.DATABASE_URL.startswith("sqlite")
engine = create_engine(
    Config.DATABASE_URL,
    echo=False,
    # Sessions are used from FastAPI's threadpool, so allow cross-thread use.
    connect_args={"check_same_thread": False, "timeout": 30} if _is_sqlite else {},
)

if _is_sqlite:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, connection_record):
        """WAL lets dashboard reads run while webhooks are being written
        (the default rollback journal makes every long read block writes)."""
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class WebhookEvent(Base):
    """Raw webhook events from Agora"""
    __tablename__ = "webhook_events"
    
    id = Column(Integer, primary_key=True, index=True)
    app_id = Column(String(50), nullable=False, index=True)
    notice_id = Column(String(100), unique=True, nullable=False, index=True)
    product_id = Column(Integer, nullable=False)
    event_type = Column(Integer, nullable=False, index=True)
    
    # Payload fields
    channel_name = Column(String(255), nullable=False, index=True)
    uid = Column(Integer, nullable=False, index=True)
    client_seq = Column(Integer, nullable=False)
    platform = Column(Integer)
    reason = Column(Integer)
    client_type = Column(Integer)
    ts = Column(Integer, nullable=False, index=True)  # Unix timestamp
    duration = Column(Integer)  # Duration in seconds
    
    # Channel session tracking
    channel_session_id = Column(String(100), nullable=True, index=True)
    
    # Metadata
    received_at = Column(DateTime, default=utcnow, index=True)
    raw_payload = Column(Text)  # Store original JSON payload
    
    # Indexes for performance
    __table_args__ = (
        Index('idx_app_channel_ts', 'app_id', 'channel_name', 'ts'),
        Index('idx_app_uid_ts', 'app_id', 'uid', 'ts'),
        Index('idx_app_event_ts', 'app_id', 'event_type', 'ts'),
    )

class ChannelSession(Base):
    """Calculated channel sessions with join/leave times"""
    __tablename__ = "channel_sessions"
    
    id = Column(Integer, primary_key=True, index=True)
    app_id = Column(String(50), nullable=False, index=True)
    channel_name = Column(String(255), nullable=False, index=True)
    uid = Column(Integer, nullable=False, index=True)
    
    # Channel session tracking
    channel_session_id = Column(String(100), nullable=True, index=True)
    
    # Session ID from Agora
    sid = Column(String(100), nullable=True, index=True)
    
    # Session timing
    join_time = Column(DateTime, nullable=False, index=True)
    leave_time = Column(DateTime, nullable=True, index=True)
    duration_seconds = Column(Integer, nullable=True)  # Calculated duration
    
    # Per-user ordering (for clientSeq)
    last_client_seq = Column(Integer, nullable=True)  # Last clientSeq processed for this user
    
    # Additional fields from webhook
    product_id = Column(Integer, nullable=True)
    platform = Column(Integer, nullable=True)
    reason = Column(Integer, nullable=True)
    client_type = Column(Integer, nullable=True)
    account = Column(String(255), nullable=True)  # Account field from webhook payload (string UID)
    
    # Role and communication mode tracking
    communication_mode = Column(Integer, nullable=True)  # 0=audience, 1=host/broadcaster
    role_switches = Column(Integer, default=0)  # Count of role changes for this user
    is_host = Column(Boolean, default=False)  # Current role (host/audience)
    
    # Quality metrics
    join_to_media_time = Column(Integer, nullable=True)  # Time from join to first media (seconds)
    session_quality_score = Column(Float, nullable=True)  # Calculated quality score
    
    # Metadata
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    
    # Indexes
    __table_args__ = (
        Index('idx_app_channel_uid', 'app_id', 'channel_name', 'uid'),
        Index('idx_app_join_time', 'app_id', 'join_time'),
    )

class ChannelMetrics(Base):
    """Aggregated metrics per channel"""
    __tablename__ = "channel_metrics"
    
    id = Column(Integer, primary_key=True, index=True)
    app_id = Column(String(50), nullable=False, index=True)
    channel_name = Column(String(255), nullable=False, index=True)
    channel_session_id = Column(String(100), nullable=True, index=True)
    date = Column(DateTime, nullable=False, index=True)  # Date for daily aggregation
    
    # Metrics
    total_users = Column(Integer, default=0)
    total_minutes = Column(Float, default=0.0)
    unique_users = Column(Integer, default=0)
    
    # Activity tracking
    first_activity = Column(DateTime, nullable=True)
    last_activity = Column(DateTime, nullable=True)
    
    # Metadata
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    
    # Unique constraint
    __table_args__ = (
        Index('idx_app_channel_session_date', 'app_id', 'channel_name', 'channel_session_id', 'date', unique=True),
    )

class UserMetrics(Base):
    """Aggregated metrics per user"""
    __tablename__ = "user_metrics"
    
    id = Column(Integer, primary_key=True, index=True)
    app_id = Column(String(50), nullable=False, index=True)
    uid = Column(Integer, nullable=False, index=True)
    channel_name = Column(String(255), nullable=False, index=True)
    channel_session_id = Column(String(100), nullable=True, index=True)
    date = Column(DateTime, nullable=False, index=True)  # Date for daily aggregation
    
    # Metrics
    total_minutes = Column(Float, default=0.0)
    session_count = Column(Integer, default=0)
    
    # Role analytics
    host_minutes = Column(Float, default=0.0)
    audience_minutes = Column(Float, default=0.0)
    role_switches = Column(Integer, default=0)
    
    # Platform analytics
    platform_distribution = Column(Text)  # JSON string of platform usage
    
    # Quality metrics
    avg_session_length = Column(Float, default=0.0)
    avg_join_to_media_time = Column(Float, default=0.0)
    churn_events = Column(Integer, default=0)  # reason=999 events
    failed_calls = Column(Integer, default=0)  # sessions < 5 seconds
    
    # Metadata
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    
    # Unique constraint
    __table_args__ = (
        Index('idx_app_uid_channel_date', 'app_id', 'uid', 'channel_name', 'date', unique=True),
    )

class UserAnalytics(Base):
    """Comprehensive user analytics and insights"""
    __tablename__ = "user_analytics"
    
    id = Column(Integer, primary_key=True, index=True)
    app_id = Column(String(50), nullable=False, index=True)
    uid = Column(Integer, nullable=False, index=True)
    
    # Overall metrics
    total_channels_joined = Column(Integer, default=0)
    total_active_minutes = Column(Float, default=0.0)
    total_role_switches = Column(Integer, default=0)
    
    # Platform distribution (JSON)
    platform_distribution = Column(Text)  # {"web": 120, "ios": 60, "android": 30}
    
    # Quality indicators
    avg_session_length = Column(Float, default=0.0)
    spike_detection_score = Column(Float, default=0.0)  # Frequency of reason=999 events
    churn_events = Column(Integer, default=0)
    failed_calls = Column(Integer, default=0)
    
    # Product usage breakdown
    rtc_minutes = Column(Float, default=0.0)
    cloud_recording_minutes = Column(Float, default=0.0)
    media_push_minutes = Column(Float, default=0.0)
    media_pull_minutes = Column(Float, default=0.0)
    conversational_ai_minutes = Column(Float, default=0.0)
    
    # Metadata
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    
    # Unique constraint
    __table_args__ = (
        Index('idx_app_uid_unique', 'app_id', 'uid', unique=True),
    )

class RoleEvent(Base):
    """Role change events (111/112) to track role switches"""
    __tablename__ = "role_events"
    
    id = Column(Integer, primary_key=True, index=True)
    app_id = Column(String(50), nullable=False, index=True)
    channel_name = Column(String(255), nullable=False, index=True)
    channel_session_id = Column(String(100), nullable=True, index=True)
    uid = Column(Integer, nullable=False, index=True)
    ts = Column(Integer, nullable=False, index=True)  # Unix timestamp
    new_role = Column(Integer, nullable=False)  # 111=broadcaster, 112=audience
    
    # Metadata
    created_at = Column(DateTime, default=utcnow)
    
    # Indexes
    __table_args__ = (
        Index('idx_role_channel_session_uid_ts', 'channel_session_id', 'uid', 'ts'),
    )

class QualityMetrics(Base):
    """Channel and session quality metrics"""
    __tablename__ = "quality_metrics"
    
    id = Column(Integer, primary_key=True, index=True)
    app_id = Column(String(50), nullable=False, index=True)
    channel_name = Column(String(255), nullable=False, index=True)
    channel_session_id = Column(String(100), nullable=True, index=True)
    date = Column(DateTime, nullable=False, index=True)
    
    # Quality indicators
    avg_user_session_length = Column(Float, default=0.0)
    avg_join_to_media_time = Column(Float, default=0.0)
    max_concurrent_users = Column(Integer, default=0)
    churn_events = Column(Integer, default=0)
    failed_calls = Column(Integer, default=0)
    test_channels = Column(Integer, default=0)  # Channels with only 1 user
    
    # Session length histogram (JSON)
    session_length_histogram = Column(Text)  # {"0-5s": 10, "5-30s": 25, "30-60s": 15}
    
    # Performance data
    peak_concurrent_time = Column(DateTime, nullable=True)
    first_media_time = Column(DateTime, nullable=True)
    
    # Metadata
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow, onupdate=utcnow)
    
    # Unique constraint (SQLite index names are global, so this must differ from channel_metrics')
    __table_args__ = (
        Index('idx_quality_app_channel_session_date', 'app_id', 'channel_name', 'channel_session_id', 'date', unique=True),
    )

def create_tables():
    """Create missing tables, then add any model columns missing from existing tables."""
    Base.metadata.create_all(bind=engine)
    _add_missing_columns()


def _add_missing_columns():
    """create_all() never alters existing tables, so a column added to a model would be
    missing from an older database. Add such columns (nullable or with a scalar default)."""
    import logging
    from sqlalchemy import inspect, text
    log = logging.getLogger(__name__)
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not inspector.has_table(table.name):
                continue
            existing = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in existing:
                    continue
                col_type = column.type.compile(dialect=engine.dialect)
                default_sql = ""
                if column.default is not None and column.default.is_scalar:
                    value = column.default.arg
                    if isinstance(value, bool):
                        value = int(value)
                    default_sql = f" DEFAULT {value!r}" if isinstance(value, str) else f" DEFAULT {value}"
                elif not column.nullable:
                    log.warning(f"Cannot auto-add NOT NULL column {table.name}.{column.name} without a default")
                    continue
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {col_type}{default_sql}'))
                log.info(f"Added missing column {table.name}.{column.name} ({col_type}{default_sql})")

def get_db():
    """Dependency to get database session"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
