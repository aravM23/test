"""
Agent B — The Velocity Tracker.

For each audited creator, identifies their niche competitors and monitors
for viral spikes (posts performing 2+ standard deviations above the
competitor's mean). These spikes represent formats the ICP target is MISSING.
"""
import logging
import time
import random
from datetime import datetime, timedelta

import numpy as np
import instaloader
from sqlalchemy import select, and_

from shadow.config import settings
from shadow.db.models import (
    Creator, CreatorStatus, CompetitorPost, get_db
)

logger = logging.getLogger(__name__)


class VelocityTracker:
    def __init__(self):
        self._loader = instaloader.Instaloader(
            download_pictures=False,
            download_videos=False,
            download_video_thumbnails=False,
            download_geotags=False,
            download_comments=False,
            save_metadata=False,
        )

    def find_competitors(self, creator: Creator, max_competitors: int = 5) -> list[str]:
        """
        Identify competitors by checking who the creator follows
        in the same niche, or by hashtag overlap.
        Falls back to niche-based heuristics.
        """
        competitors = []
        try:
            profile = instaloader.Profile.from_username(
                self._loader.context, creator.instagram_handle
            )
            followees_checked = 0
            for followee in profile.get_followees():
                if followees_checked >= 200:
                    break
                followees_checked += 1
                if (
                    followee.followers >= settings.icp_min_followers
                    and followee.followers <= settings.icp_max_followers * 3
                    and not followee.is_private
                    and followee.mediacount >= 30
                    and followee.username != creator.instagram_handle
                ):
                    competitors.append(followee.username)
                    if len(competitors) >= max_competitors:
                        break
                time.sleep(random.uniform(1, 3))
        except Exception as e:
            logger.warning(f"Competitor discovery failed for @{creator.instagram_handle}: {e}")

        return competitors[:max_competitors]

    def scan_competitor_posts(
        self, competitor_handle: str, creator_handle: str, max_posts: int = None
    ) -> list[dict]:
        """Fetch recent posts and calculate velocity metrics."""
        max_posts = max_posts or settings.velocity_lookback_posts
        posts = []
        try:
            profile = instaloader.Profile.from_username(
                self._loader.context, competitor_handle
            )
            for i, post in enumerate(profile.get_posts()):
                if i >= max_posts:
                    break
                views = post.video_view_count or 0
                engagement = post.likes + post.comments + views
                posts.append({
                    "shortcode": post.shortcode,
                    "type": "reel" if post.is_video else ("carousel" if post.typename == "GraphSidecar" else "image"),
                    "caption": (post.caption or "")[:500],
                    "views": views,
                    "likes": post.likes,
                    "comments": post.comments,
                    "engagement": engagement,
                    "posted_at": post.date_utc,
                })
                time.sleep(random.uniform(1, 3))
        except Exception as e:
            logger.error(f"Failed scanning @{competitor_handle}: {e}")

        return posts

    def detect_spikes(self, posts: list[dict]) -> list[dict]:
        """Flag posts with engagement > 2σ above the mean."""
        if len(posts) < 5:
            return []

        engagements = np.array([p["engagement"] for p in posts], dtype=float)
        mean = np.mean(engagements)
        std = np.std(engagements)
        if std == 0:
            return []

        threshold = settings.velocity_zscore_threshold
        spikes = []
        for post, eng in zip(posts, engagements):
            zscore = (eng - mean) / std
            if zscore >= threshold:
                post["zscore"] = round(float(zscore), 2)
                post["multiplier"] = round(float(eng / max(mean, 1)), 2)
                post["is_spike"] = True
                post["detected_format"] = self._classify_format(post.get("caption", ""), post.get("type", ""))
                spikes.append(post)

        spikes.sort(key=lambda p: p["zscore"], reverse=True)
        return spikes

    def _classify_format(self, caption: str, post_type: str) -> str:
        caption_lower = caption.lower()
        if any(w in caption_lower for w in ["things", "ways", "steps", "tips", "reasons"]):
            return "listicle"
        if any(w in caption_lower for w in ["story", "happened", "told me", "changed"]):
            return "storytime"
        if any(w in caption_lower for w in ["unpopular", "hot take", "controversial", "nobody talks"]):
            return "hot take"
        if any(w in caption_lower for w in ["how to", "tutorial", "step by step", "guide"]):
            return "tutorial"
        if any(w in caption_lower for w in ["day in", "routine", "morning"]):
            return "day in the life"
        if post_type == "reel":
            return "reel"
        return "general"


def track_velocity(creator_id: int) -> dict:
    """
    For a single audited creator:
    1. Find their competitors
    2. Scan competitor posts
    3. Detect velocity spikes
    4. Store the missed trends on the creator record
    """
    db = get_db()
    creator = db.get(Creator, creator_id)
    if not creator:
        return {"error": "not_found"}

    tracker = VelocityTracker()

    competitors = tracker.find_competitors(creator)
    if not competitors:
        logger.warning(f"No competitors found for @{creator.instagram_handle}")
        creator.status = CreatorStatus.VELOCITY_CHECKED
        creator.velocity_checked_at = datetime.utcnow()
        creator.competitors = []
        creator.missed_trends = []
        db.commit()
        db.close()
        return {"competitors": 0, "spikes": 0}

    creator.competitors = competitors
    all_spikes = []

    for comp_handle in competitors:
        logger.info(f"  Scanning competitor @{comp_handle} for @{creator.instagram_handle}")
        posts = tracker.scan_competitor_posts(comp_handle, creator.instagram_handle)
        spikes = tracker.detect_spikes(posts)

        for spike in spikes:
            existing = db.execute(
                select(CompetitorPost).where(
                    CompetitorPost.post_shortcode == spike["shortcode"]
                )
            ).scalar_one_or_none()

            if not existing:
                cp = CompetitorPost(
                    creator_handle=creator.instagram_handle,
                    competitor_handle=comp_handle,
                    post_shortcode=spike["shortcode"],
                    post_type=spike.get("type"),
                    caption=spike.get("caption"),
                    views=spike.get("views", 0),
                    likes=spike.get("likes", 0),
                    comments=spike.get("comments", 0),
                    posted_at=spike.get("posted_at"),
                    velocity=spike.get("engagement", 0),
                    zscore=spike.get("zscore"),
                    is_spike=True,
                    detected_format=spike.get("detected_format"),
                )
                db.add(cp)

            all_spikes.append({
                "competitor": comp_handle,
                "shortcode": spike["shortcode"],
                "zscore": spike["zscore"],
                "multiplier": spike["multiplier"],
                "format": spike.get("detected_format"),
                "views": spike.get("views", 0),
            })

    creator.missed_trends = all_spikes[:10]
    if all_spikes:
        creator.top_competitor_spike = all_spikes[0]

    creator.status = CreatorStatus.VELOCITY_CHECKED
    creator.velocity_checked_at = datetime.utcnow()
    db.commit()
    db.close()

    logger.info(
        f"Velocity check for @{creator.instagram_handle}: "
        f"{len(competitors)} competitors, {len(all_spikes)} spikes"
    )
    return {"competitors": len(competitors), "spikes": len(all_spikes)}


def velocity_batch(limit: int = 50) -> int:
    """Run velocity tracking on all audited creators."""
    db = get_db()
    creators = db.execute(
        select(Creator)
        .where(Creator.status == CreatorStatus.AUDITED)
        .limit(limit)
    ).scalars().all()
    db.close()

    processed = 0
    for c in creators:
        result = track_velocity(c.id)
        if result.get("spikes", 0) > 0:
            processed += 1
    logger.info(f"Velocity batch: {processed}/{len(creators)} had spikes")
    return processed
