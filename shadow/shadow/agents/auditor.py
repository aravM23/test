"""
Agent A — The Auditor.

Scrapes a target creator's public profile, recent posts, and engagement
to build a deep understanding of their niche, content pillars, brand tone,
audience, and weaknesses. This mirrors the "Customize Stanley" onboarding
logic but runs autonomously against ICP targets.
"""
import logging
import json
from datetime import datetime

import instaloader
from openai import OpenAI
from sqlalchemy import select

from shadow.config import settings
from shadow.db.models import Creator, CreatorStatus, get_db

logger = logging.getLogger(__name__)

AUDIT_SYSTEM_PROMPT = """You are a content strategist analyzing an Instagram creator's profile for a growth opportunity.

Given their bio, recent captions, engagement metrics, and posting patterns, produce a JSON audit:

{
  "niche": "primary niche (e.g. fitness, fashion, tech, finance)",
  "sub_niche": "specific angle (e.g. minimalist menswear, bootstrapped SaaS)",
  "content_pillars": ["pillar 1", "pillar 2", "pillar 3"],
  "brand_tone": "how they communicate (e.g. casual and relatable, authoritative and polished)",
  "audience_demo": "likely audience (e.g. 18-25 male, career-driven professionals)",
  "weaknesses": ["weakness 1", "weakness 2", "weakness 3"],
  "audit_summary": "2-3 sentence summary of their brand, what they do well, and the biggest gap in their content strategy"
}

For weaknesses, focus on actionable gaps:
- Inconsistent posting frequency
- No clear CTA strategy (no comments-to-DM funnels)
- Missing trending formats their competitors are using
- Low engagement relative to follower count
- No product/monetization funnel visible
- Stale content pillars (same format repeatedly)

Be specific to THIS creator. Do not be generic."""


class Auditor:
    def __init__(self):
        self._loader = instaloader.Instaloader(
            download_pictures=False,
            download_videos=False,
            download_video_thumbnails=False,
            download_geotags=False,
            download_comments=False,
            save_metadata=False,
        )

    def scrape_profile_deep(self, handle: str, max_posts: int = 20) -> dict:
        """Pull profile info and recent post captions/metrics."""
        try:
            profile = instaloader.Profile.from_username(self._loader.context, handle)

            posts_data = []
            for i, post in enumerate(profile.get_posts()):
                if i >= max_posts:
                    break
                posts_data.append({
                    "caption": (post.caption or "")[:300],
                    "likes": post.likes,
                    "comments": post.comments,
                    "views": post.video_view_count or 0,
                    "type": "reel" if post.is_video else "image",
                    "date": post.date_utc.isoformat() if post.date_utc else None,
                })

            return {
                "handle": handle,
                "display_name": profile.full_name,
                "bio": profile.biography,
                "followers": profile.followers,
                "following": profile.followees,
                "post_count": profile.mediacount,
                "is_business": getattr(profile, "is_business_account", None),
                "recent_posts": posts_data,
            }
        except Exception as e:
            logger.error(f"Deep scrape failed for @{handle}: {e}")
            return None

    def analyze_with_llm(self, profile_data: dict) -> dict | None:
        """Use GPT to produce the structured audit."""
        if not settings.openai_api_key or settings.openai_api_key.startswith("sk-your"):
            return self._heuristic_audit(profile_data)

        posts_summary = "\n".join(
            f"- [{p['type']}] {p['likes']} likes, {p['comments']} comments, {p['views']} views: {p['caption'][:150]}"
            for p in profile_data.get("recent_posts", [])[:15]
        )

        prompt = f"""Creator: @{profile_data['handle']}
Bio: {profile_data.get('bio', 'N/A')}
Followers: {profile_data.get('followers', 0):,}
Following: {profile_data.get('following', 0):,}
Total posts: {profile_data.get('post_count', 0)}

Recent posts:
{posts_summary}"""

        try:
            client = OpenAI(api_key=settings.openai_api_key)
            response = client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": AUDIT_SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0.7,
                max_tokens=800,
            )
            return json.loads(response.choices[0].message.content)
        except Exception as e:
            logger.error(f"LLM audit failed: {e}")
            return self._heuristic_audit(profile_data)

    def _heuristic_audit(self, data: dict) -> dict:
        """Fallback audit when LLM is unavailable."""
        bio = (data.get("bio") or "").lower()
        posts = data.get("recent_posts", [])

        niche = "general"
        for keyword, n in [
            ("fashion", "fashion"), ("style", "fashion"), ("fitness", "fitness"),
            ("coach", "coaching"), ("startup", "entrepreneurship"), ("founder", "entrepreneurship"),
            ("tech", "technology"), ("code", "technology"), ("food", "food"),
            ("travel", "travel"), ("beauty", "beauty"), ("music", "music"),
        ]:
            if keyword in bio:
                niche = n
                break

        avg_likes = sum(p["likes"] for p in posts) / max(len(posts), 1)
        followers = data.get("followers", 1)
        eng_rate = avg_likes / max(followers, 1)

        weaknesses = []
        if eng_rate < 0.03:
            weaknesses.append("Low engagement rate — content may not be resonating with audience")
        if len(posts) > 0:
            has_cta = any("comment" in (p.get("caption") or "").lower() or "dm" in (p.get("caption") or "").lower() for p in posts)
            if not has_cta:
                weaknesses.append("No comment-to-DM funnel detected in recent posts")
        reel_pct = sum(1 for p in posts if p.get("type") == "reel") / max(len(posts), 1)
        if reel_pct < 0.5:
            weaknesses.append("Under-utilizing reel format — missing algorithmic reach")
        if not weaknesses:
            weaknesses.append("Content strategy could benefit from trending format adoption")

        return {
            "niche": niche,
            "sub_niche": niche,
            "content_pillars": [niche, "personal brand", "audience building"],
            "brand_tone": "authentic",
            "audience_demo": "18-34, growth-minded",
            "weaknesses": weaknesses,
            "audit_summary": (
                f"@{data['handle']} is a {niche} creator with {followers:,} followers. "
                f"Engagement rate is {eng_rate:.1%}. "
                f"Key opportunity: {weaknesses[0].lower() if weaknesses else 'trending format adoption'}."
            ),
        }


def audit_creator(creator_id: int) -> bool:
    """Run a full audit on a single creator. Returns True on success."""
    db = get_db()
    creator = db.get(Creator, creator_id)
    if not creator:
        logger.error(f"Creator {creator_id} not found")
        return False

    auditor = Auditor()

    profile_data = auditor.scrape_profile_deep(creator.instagram_handle)
    if not profile_data:
        creator.status = CreatorStatus.FAILED
        db.commit()
        db.close()
        return False

    creator.avg_likes = sum(p["likes"] for p in profile_data.get("recent_posts", [])) / max(len(profile_data.get("recent_posts", [])), 1)
    creator.avg_comments = sum(p["comments"] for p in profile_data.get("recent_posts", [])) / max(len(profile_data.get("recent_posts", [])), 1)
    creator.avg_views = sum(p["views"] for p in profile_data.get("recent_posts", []) if p["views"]) / max(len([p for p in profile_data.get("recent_posts", []) if p["views"]]), 1)
    creator.engagement_rate = (creator.avg_likes + creator.avg_comments) / max(creator.follower_count, 1)

    if creator.engagement_rate < settings.icp_min_engagement_rate:
        creator.status = CreatorStatus.SKIPPED
        db.commit()
        db.close()
        logger.info(f"@{creator.instagram_handle} skipped — engagement {creator.engagement_rate:.2%} below threshold")
        return False

    audit = auditor.analyze_with_llm(profile_data)
    if audit:
        creator.niche = audit.get("niche")
        creator.sub_niche = audit.get("sub_niche")
        creator.content_pillars = audit.get("content_pillars")
        creator.brand_tone = audit.get("brand_tone")
        creator.audience_demo = audit.get("audience_demo")
        creator.weaknesses = audit.get("weaknesses")
        creator.audit_summary = audit.get("audit_summary")

    creator.status = CreatorStatus.AUDITED
    creator.audited_at = datetime.utcnow()
    db.commit()
    db.close()
    logger.info(f"Audited @{creator.instagram_handle}: niche={creator.niche}, weaknesses={len(creator.weaknesses or [])}")
    return True


def audit_batch(limit: int = 50) -> int:
    """Audit all discovered creators that haven't been audited yet."""
    db = get_db()
    creators = db.execute(
        select(Creator)
        .where(Creator.status == CreatorStatus.DISCOVERED)
        .limit(limit)
    ).scalars().all()
    db.close()

    success = 0
    for c in creators:
        if audit_creator(c.id):
            success += 1
    logger.info(f"Audit batch complete: {success}/{len(creators)} succeeded")
    return success
