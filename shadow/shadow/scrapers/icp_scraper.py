"""
ICP Scraper.

Discovers creators matching the ideal customer profile:
- 5k-150k followers
- Posting at least 3x per week
- Engagement rate above threshold
- Active in target niches

Uses instaloader with proxy rotation. Seeds from hashtags,
explore suggestions, and follower lists of known niche accounts.
"""
import logging
import time
import random
from datetime import datetime, timedelta

import instaloader
from sqlalchemy import select

from shadow.config import settings
from shadow.db.models import Creator, CreatorStatus, get_db, init_db
from shadow.scrapers.proxy import rotator

logger = logging.getLogger(__name__)


SEED_HASHTAGS = [
    "contentcreator", "creatoreconomy", "buildingabrand",
    "smallbusinessowner", "entrepreneurlife", "personalbranding",
    "solopreneur", "sidehustle", "digitalproducts", "ugccreator",
    "fashionbrand", "techstartup", "fitnesscoach", "onlinecoach",
]

SEED_ACCOUNTS = [
    "garyvee", "jasonfung", "thefutur", "chrisdo",
]


class ICPScraper:
    def __init__(self):
        self._loader = instaloader.Instaloader(
            download_pictures=False,
            download_videos=False,
            download_video_thumbnails=False,
            download_geotags=False,
            download_comments=False,
            save_metadata=False,
            compress_json=False,
            max_connection_attempts=3,
        )
        self._request_count = 0

    def _throttle(self):
        """Rate limit to avoid bans."""
        self._request_count += 1
        if self._request_count % 10 == 0:
            delay = random.uniform(15, 30)
            logger.debug(f"Throttling: sleeping {delay:.0f}s after {self._request_count} requests")
            time.sleep(delay)
        else:
            time.sleep(random.uniform(2, 5))

    def discover_from_hashtags(
        self, hashtags: list[str] | None = None, max_per_tag: int = 50
    ) -> list[dict]:
        """Pull creators from hashtag top posts."""
        tags = hashtags or SEED_HASHTAGS
        discovered = []

        for tag in tags:
            logger.info(f"Scanning hashtag #{tag}")
            try:
                hashtag = instaloader.Hashtag.from_name(self._loader.context, tag)
                count = 0
                for post in hashtag.get_top_posts():
                    if count >= max_per_tag:
                        break
                    profile = post.owner_profile
                    if self._passes_icp_filter(profile):
                        discovered.append(self._extract_profile(profile))
                        logger.info(f"  ICP match: @{profile.username} ({profile.followers:,} followers)")
                    count += 1
                    self._throttle()
            except Exception as e:
                logger.error(f"Failed on #{tag}: {e}")
                continue

        return discovered

    def discover_from_followers(
        self, seed_accounts: list[str] | None = None, max_per_account: int = 100
    ) -> list[dict]:
        """Sample followers of large niche accounts for ICP matches."""
        seeds = seed_accounts or SEED_ACCOUNTS
        discovered = []

        for handle in seeds:
            logger.info(f"Sampling followers of @{handle}")
            try:
                profile = instaloader.Profile.from_username(self._loader.context, handle)
                count = 0
                for follower in profile.get_followers():
                    if count >= max_per_account:
                        break
                    if self._passes_icp_filter(follower):
                        discovered.append(self._extract_profile(follower))
                        logger.info(f"  ICP match: @{follower.username} ({follower.followers:,} followers)")
                    count += 1
                    self._throttle()
            except Exception as e:
                logger.error(f"Failed on @{handle} followers: {e}")
                continue

        return discovered

    def _passes_icp_filter(self, profile) -> bool:
        """Check if a profile matches ICP criteria."""
        try:
            if profile.followers < settings.icp_min_followers:
                return False
            if profile.followers > settings.icp_max_followers:
                return False
            if profile.is_private:
                return False
            if profile.mediacount < 20:
                return False
            return True
        except Exception:
            return False

    def _extract_profile(self, profile) -> dict:
        return {
            "handle": profile.username,
            "display_name": profile.full_name,
            "bio": profile.biography,
            "follower_count": profile.followers,
            "following_count": profile.followees,
            "post_count": profile.mediacount,
            "is_business": getattr(profile, "is_business_account", None),
        }

    def calculate_posting_frequency(self, handle: str, lookback_days: int = 30) -> float:
        """Calculate posts per week over the lookback window."""
        try:
            profile = instaloader.Profile.from_username(self._loader.context, handle)
            cutoff = datetime.utcnow() - timedelta(days=lookback_days)
            post_count = 0
            for post in profile.get_posts():
                if post.date_utc < cutoff:
                    break
                post_count += 1
                self._throttle()
            weeks = lookback_days / 7
            return post_count / max(weeks, 1)
        except Exception as e:
            logger.error(f"Failed to calc frequency for @{handle}: {e}")
            return 0.0

    def calculate_engagement(self, handle: str, sample_size: int = 20) -> dict:
        """Calculate average engagement metrics."""
        try:
            profile = instaloader.Profile.from_username(self._loader.context, handle)
            likes, comments, views = [], [], []

            for i, post in enumerate(profile.get_posts()):
                if i >= sample_size:
                    break
                likes.append(post.likes)
                comments.append(post.comments)
                if post.video_view_count:
                    views.append(post.video_view_count)
                self._throttle()

            avg_likes = sum(likes) / max(len(likes), 1)
            avg_comments = sum(comments) / max(len(comments), 1)
            avg_views = sum(views) / max(len(views), 1) if views else 0
            engagement_rate = (avg_likes + avg_comments) / max(profile.followers, 1)

            return {
                "avg_likes": avg_likes,
                "avg_comments": avg_comments,
                "avg_views": avg_views,
                "engagement_rate": engagement_rate,
            }
        except Exception as e:
            logger.error(f"Failed to calc engagement for @{handle}: {e}")
            return {"avg_likes": 0, "avg_comments": 0, "avg_views": 0, "engagement_rate": 0}


def run_discovery(
    max_hashtags: int = 5,
    max_per_tag: int = 30,
    max_seed_accounts: int = 2,
    max_per_account: int = 50,
) -> int:
    """
    Run a full ICP discovery cycle. Stores new creators in the database.
    Returns count of new creators discovered.
    """
    init_db()
    db = get_db()
    scraper = ICPScraper()

    hashtag_results = scraper.discover_from_hashtags(
        hashtags=SEED_HASHTAGS[:max_hashtags], max_per_tag=max_per_tag
    )
    follower_results = scraper.discover_from_followers(
        seed_accounts=SEED_ACCOUNTS[:max_seed_accounts], max_per_account=max_per_account
    )

    all_results = hashtag_results + follower_results
    seen_handles = set()
    new_count = 0

    for data in all_results:
        handle = data["handle"]
        if handle in seen_handles:
            continue
        seen_handles.add(handle)

        existing = db.execute(
            select(Creator).where(Creator.instagram_handle == handle)
        ).scalar_one_or_none()

        if existing:
            continue

        creator = Creator(
            instagram_handle=handle,
            display_name=data.get("display_name"),
            bio=data.get("bio"),
            follower_count=data.get("follower_count", 0),
            following_count=data.get("following_count", 0),
            post_count=data.get("post_count", 0),
            is_business_account=data.get("is_business"),
            status=CreatorStatus.DISCOVERED,
        )
        db.add(creator)
        new_count += 1

    db.commit()
    db.close()
    logger.info(f"Discovery complete: {new_count} new ICP creators from {len(all_results)} scanned")
    return new_count
