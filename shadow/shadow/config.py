from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "sqlite:///./shadow.db"
    instagram_session_file: str = "./session-shadow"
    proxy_list: str = ""
    openai_api_key: str = ""

    icp_min_followers: int = 5000
    icp_max_followers: int = 150000
    icp_min_posts_per_week: int = 3
    icp_min_engagement_rate: float = 0.02

    velocity_zscore_threshold: float = 2.0
    velocity_lookback_posts: int = 30

    dm_daily_limit_per_account: int = 40
    dm_delay_min_seconds: int = 120
    dm_delay_max_seconds: int = 360
    dm_warmup_days: int = 7

    stanley_download_url: str = "https://stan.store/download"
    # Keep UTM source generic so creators inspecting the URL don't see internal campaign names.
    # Stan team can still filter by this value in their install attribution.
    stanley_utm_source: str = "creator_outreach"

    scan_interval_hours: int = 12
    blueprint_batch_size: int = 50

    model_config = {"env_file": ".env", "extra": "ignore"}

    def get_proxies(self) -> list[str]:
        if not self.proxy_list:
            return []
        return [p.strip() for p in self.proxy_list.replace("\n", ",").split(",") if p.strip()]


settings = Settings()
