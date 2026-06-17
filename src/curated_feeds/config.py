from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    anthropic_api_key: str | None = None
    anthropic_auth_token: str | None = None

    allowed_origins: str = "http://localhost:8000,http://127.0.0.1:8000,null"

    database_url: str = "sqlite+aiosqlite:////data/curated_feeds.db"
    import_interval_hours: int = 24
    max_posts_per_import: int = 20
    feed_fetch_timeout_seconds: int = 15
    visible_post_max_age_hours: int = 168
    import_max_age_hours: int = 168
    visibility_threshold: float = 6.0
    removal_threshold: float = 3.0
    min_active_sources: int = 5
    source_score_prior: float = 1.0
    source_stale_post_count: int = 5
    profile_dir: str = "profiles"
    summary_language: str = "English"
    discovery_search_timeout_seconds: int = 300
    discovery_max_attempts: int = 3
    discovery_retry_backoff_seconds: float = 5.0
    discovery_retry_on_timeout: bool = False
    discovery_audit_log_raw: bool = False
    discovery_audit_log_candidate_urls: bool = True
    discovery_audit_log_max_chars: int = 20000
    discovery_exclude_known_domains: bool = True
    feed_resolver_enabled: bool = True
    feed_resolver_agent_enabled: bool = True
    feed_resolver_timeout_seconds: int = 30
    feed_resolver_agent_timeout_seconds: int = 60
    profile_tuning_enabled: bool = True
    profile_tuner_model: str = "claude-sonnet-4-6"
    profile_tuner_max_comments: int = 100


settings = Settings()
