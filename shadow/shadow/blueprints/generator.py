"""
Blueprint Generator.

Takes Agent A's audit + Agent B's velocity spikes and produces a
"Programmatic Content Blueprint" — a personalized, zero-ask value bomb
that proves we understand the creator's brand better than they do.

The blueprint is the DM payload. No pitch. Pure utility.
"""
import json
import logging
import urllib.parse
from datetime import datetime

from openai import OpenAI
from sqlalchemy import select

from shadow.config import settings
from shadow.db.models import Creator, CreatorStatus, Blueprint, get_db

logger = logging.getLogger(__name__)

BLUEPRINT_SYSTEM_PROMPT = """You are just a regular person on Instagram messaging a creator. You scroll a lot,
you notice when stuff goes viral, and you sent this DM because you genuinely noticed someone in their
niche pop off and thought they'd want to know.

You are NOT a consultant. NOT a growth operator. NOT an agency. NOT a strategist. NOT pitching anything.
You don't have a "platform" or "tool" or "setup." You're just someone who pays attention.

The DM should feel like a real person who was scrolling and thought "huh, this person should see this."
Casual. Lowercase. A little lazy in the good way. Like texting a friend.

You will receive:
- The creator's niche, pillars, tone, and weaknesses
- The competitor's spike details (format, views, multiplier)

Generate a JSON response:
{
  "headline": "One casual opening observation — literally something a person would say about views/followers (no titles, no buzzwords, no emojis)",
  "hook": "The opening hook the creator could use if they made their own version (max 2 sentences, ready to film, in their tone)",
  "beat_structure": [
    "Beat 1: what happens in first 3 seconds",
    "Beat 2: the tension or value reveal",
    "Beat 3: the payoff or twist",
    "Beat 4: CTA"
  ],
  "adaptation_rationale": "1-2 casual sentences on why this would work for them specifically — written like a friend guessing, not a consultant analyzing"
}

Rules:
- Write like a real person texting. Lowercase. Contractions. Short sentences.
- NEVER use words like: strategy, optimize, leverage, operator, growth, tracking, data, analytics, system, framework, tool, platform, setup, blueprint, structured, funnel.
- NEVER say "I've been tracking" or "I noticed a spike" or "I pulled this together."
- Talk about what you SAW — views, followers, how a video did, who popped off.
- NEVER mention a company or product by name.
- NEVER offer ongoing help, monitoring, or to "send more."
- The headline is just a casual observation, like "yo @competitor's last reel hit 400k, have u seen it"
- No emojis. No bullet points in the headline. No corporate words."""


DM_TEMPLATE = """{headline}

their last one did like {views:,} views which is nuts, think it was abt {multiplier}x what they normally get. it was basically a {format} thing.

was kinda thinking u could do ur own version — the way u post abt {niche} would honestly fit this format way better than theirs did

if u were gonna film it, opener could be something like:
"{hook}"

then roughly:
{beats}

{rationale}

anyway just thought u should see it lol — {tracking_url}"""


class BlueprintGenerator:
    def generate(self, creator: Creator) -> dict | None:
        """Produce the full blueprint for a creator."""
        if not creator.missed_trends:
            logger.warning(f"No missed trends for @{creator.instagram_handle}")
            return None

        spike = creator.top_competitor_spike or creator.missed_trends[0]

        tracking_url = self._build_tracking_url(creator)

        if settings.openai_api_key and not settings.openai_api_key.startswith("sk-your"):
            blueprint_data = self._generate_with_llm(creator, spike)
        else:
            blueprint_data = self._generate_heuristic(creator, spike)

        if not blueprint_data:
            return None

        beats_text = "\n".join(
            f"  {i+1}. {beat}" for i, beat in enumerate(blueprint_data.get("beat_structure", []))
        )

        full_dm = DM_TEMPLATE.format(
            headline=blueprint_data["headline"],
            niche=creator.niche or "your",
            competitor=spike.get("competitor", "a competitor"),
            views=spike.get("views", 0),
            format=spike.get("format", "viral"),
            multiplier=spike.get("multiplier", 2.0),
            hook=blueprint_data["hook"],
            beats=beats_text,
            rationale=blueprint_data.get("adaptation_rationale", ""),
            tracking_url=tracking_url,
        )

        return {
            "competitor_handle": spike.get("competitor", ""),
            "spike_post_shortcode": spike.get("shortcode"),
            "spike_views": spike.get("views", 0),
            "spike_multiplier": spike.get("multiplier", 0),
            "spike_format": spike.get("format"),
            "headline": blueprint_data["headline"],
            "hook": blueprint_data["hook"],
            "beat_structure": blueprint_data.get("beat_structure", []),
            "adaptation_rationale": blueprint_data.get("adaptation_rationale", ""),
            "full_dm_message": full_dm,
            "tracking_url": tracking_url,
        }

    def _generate_with_llm(self, creator: Creator, spike: dict) -> dict | None:
        prompt = f"""Creator: @{creator.instagram_handle}
Niche: {creator.niche}
Sub-niche: {creator.sub_niche}
Content pillars: {', '.join(creator.content_pillars or [])}
Brand tone: {creator.brand_tone}
Weaknesses: {', '.join(creator.weaknesses or [])}

Competitor spike:
- @{spike.get('competitor')} hit {spike.get('views', 0):,} views
- Format: {spike.get('format', 'unknown')}
- Multiplier: {spike.get('multiplier', 0)}x their average
- Z-score: {spike.get('zscore', 0)}"""

        try:
            client = OpenAI(api_key=settings.openai_api_key)
            response = client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": BLUEPRINT_SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0.8,
                max_tokens=600,
            )
            return json.loads(response.choices[0].message.content)
        except Exception as e:
            logger.error(f"LLM blueprint generation failed: {e}")
            return self._generate_heuristic(creator, spike)

    def _generate_heuristic(self, creator: Creator, spike: dict) -> dict:
        niche = creator.niche or "your niche"
        pillars = creator.content_pillars or ["growth", "authenticity"]
        fmt = spike.get("format", "reel")
        comp = spike.get("competitor", "a creator")

        headlines = {
            "listicle": f"yo have u seen @{comp}'s last reel, it's everywhere rn",
            "storytime": f"idk if u saw @{comp}'s last video but it's been popping up on my fyp nonstop",
            "hot take": f"@{comp} posted something kinda wild the other day that's going crazy",
            "tutorial": f"@{comp}'s last one is doing huge numbers and i feel like u'd crush this format",
            "day in the life": f"@{comp} just posted one of those bts reels and it's blowing up lol",
        }

        hooks = {
            "listicle": f"\"Here are {3 if niche != 'fashion' else 5} things about {pillars[0]} nobody talks about...\"",
            "storytime": f"\"Something happened last week that completely changed how I think about {pillars[0]}...\"",
            "hot take": f"\"Unpopular opinion: everything you've been told about {pillars[0]} is wrong...\"",
            "tutorial": f"\"In the next 60 seconds, I'll show you exactly how to {pillars[0].lower()}...\"",
            "day in the life": f"\"5am. The alarm goes off. Here's what a real day building {pillars[0]} looks like...\"",
        }

        beats = {
            "listicle": [
                "Open with the hook — speak directly to camera with energy",
                "Deliver 3-5 rapid points with visual transitions between each",
                "End on the most surprising/valuable point to drive rewatches",
                "CTA: 'Save this for later. Which one surprised you? Drop it below.'"
            ],
            "storytime": [
                "Hook: create immediate tension or curiosity in the first 2 seconds",
                "Build the narrative — what happened, who was involved, the stakes",
                "The revelation — the lesson or twist that makes it worth watching",
                "CTA: 'Has this happened to you? Tell me in the comments.'"
            ],
            "hot take": [
                "State the controversial opinion immediately — no buildup",
                "Give your 2-3 strongest reasons with conviction",
                "Acknowledge the counterargument, then demolish it",
                "CTA: 'Fight me in the comments. I'll respond to every one.'"
            ],
            "tutorial": [
                "Promise the outcome in the first 3 seconds — show the result",
                "Walk through each step with clear visual demonstration",
                "Show the before/after to prove the transformation",
                "CTA: 'Want the full breakdown? Comment GUIDE and I'll send it.'"
            ],
            "day in the life": [
                "Start with an unexpected or intimate moment (alarm, routine, chaos)",
                "Show the work — the grind, the creative process, the real moments",
                "Include one moment of vulnerability or realness",
                "CTA: 'This is what it actually looks like. Follow for more real talk.'"
            ],
        }

        fmt_key = fmt if fmt in headlines else "listicle"

        return {
            "headline": headlines[fmt_key],
            "hook": hooks[fmt_key],
            "beat_structure": beats[fmt_key],
            "adaptation_rationale": (
                f"honestly u already post abt {pillars[0]} so this format would just click for u. "
                f"feels like an easy win."
            ),
        }

    def _build_tracking_url(self, creator: Creator) -> str:
        params = urllib.parse.urlencode({
            "utm_source": settings.stanley_utm_source,
            "utm_medium": "dm",
            "utm_campaign": creator.niche or "general",
            "utm_content": creator.instagram_handle,
            "ref": creator.instagram_handle,
        })
        return f"{settings.stanley_download_url}?{params}"


def generate_blueprints(limit: int = None) -> int:
    """Generate blueprints for all velocity-checked creators with spikes."""
    limit = limit or settings.blueprint_batch_size
    db = get_db()
    creators = db.execute(
        select(Creator)
        .where(Creator.status == CreatorStatus.VELOCITY_CHECKED)
        .where(Creator.missed_trends.isnot(None))
        .limit(limit)
    ).scalars().all()

    gen = BlueprintGenerator()
    count = 0

    for creator in creators:
        result = gen.generate(creator)
        if not result:
            continue

        blueprint = Blueprint(
            creator_id=creator.id,
            **{k: v for k, v in result.items() if k != "full_dm_message" and k != "tracking_url"},
            full_dm_message=result["full_dm_message"],
            tracking_url=result["tracking_url"],
        )
        db.add(blueprint)
        creator.status = CreatorStatus.BLUEPRINT_GENERATED
        creator.blueprint_generated_at = datetime.utcnow()
        count += 1

    db.commit()
    db.close()
    logger.info(f"Generated {count} blueprints")
    return count
