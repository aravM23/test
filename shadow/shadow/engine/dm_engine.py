"""
DM Engine.

Manages warmed-up sender accounts and delivers blueprint DMs
with rate limiting, rotation, delay jitter, and failure handling.

Safety-first design:
- Respects daily send limits per account
- Randomized delays between sends (120-360s default)
- Account rotation to distribute load
- Auto-pauses flagged accounts
- Tracks every send for analytics
"""
import logging
import time
import random
from datetime import datetime, timedelta

import instaloader
from sqlalchemy import select, and_, func

from shadow.config import settings
from shadow.db.models import (
    Creator, CreatorStatus, Blueprint, DMRecord,
    SenderAccount, get_db
)

logger = logging.getLogger(__name__)


class DMEngine:
    def __init__(self):
        self._loaders: dict[str, instaloader.Instaloader] = {}

    def _get_loader(self, account: SenderAccount) -> instaloader.Instaloader:
        if account.username in self._loaders:
            return self._loaders[account.username]

        loader = instaloader.Instaloader()
        try:
            loader.load_session_from_file(account.username, account.session_file)
            self._loaders[account.username] = loader
            return loader
        except Exception as e:
            logger.error(f"Failed to load session for @{account.username}: {e}")
            return None

    def get_available_sender(self, db) -> SenderAccount | None:
        """Pick the next sender account that hasn't hit its daily limit."""
        account = db.execute(
            select(SenderAccount)
            .where(
                and_(
                    SenderAccount.is_active == True,
                    SenderAccount.is_flagged == False,
                    SenderAccount.is_warmed == True,
                    SenderAccount.daily_sends_today < settings.dm_daily_limit_per_account,
                )
            )
            .order_by(SenderAccount.daily_sends_today.asc())
        ).scalar_one_or_none()
        return account

    def send_dm(self, sender: SenderAccount, creator: Creator, blueprint: Blueprint, db) -> bool:
        """Send a single DM. Returns True on success."""
        loader = self._get_loader(sender)
        if not loader:
            self._flag_account(sender, db, "Session load failed")
            return False

        try:
            recipient = instaloader.Profile.from_username(loader.context, creator.instagram_handle)
            user_id = recipient.userid

            loader.context.do_sleep()
            response = loader.context._session.post(
                "https://i.instagram.com/api/v1/direct_v2/threads/broadcast/text/",
                data={
                    "recipient_users": f"[[{user_id}]]",
                    "action": "send_item",
                    "text": blueprint.full_dm_message,
                },
                headers={
                    "User-Agent": "Instagram 275.0.0.27.98 Android",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )

            if response.status_code == 200:
                sender.daily_sends_today += 1
                sender.last_send_at = datetime.utcnow()
                sender.total_sends += 1
                return True
            else:
                logger.error(f"DM failed ({response.status_code}): {response.text[:200]}")
                if response.status_code in (400, 403, 429):
                    self._flag_account(sender, db, f"HTTP {response.status_code}")
                return False

        except Exception as e:
            logger.error(f"DM send exception for @{creator.instagram_handle}: {e}")
            return False

    def _flag_account(self, account: SenderAccount, db, reason: str):
        account.is_flagged = True
        db.commit()
        logger.warning(f"Account @{account.username} flagged: {reason}")

    def reset_daily_counts(self):
        """Call at midnight to reset daily send counters."""
        db = get_db()
        accounts = db.execute(select(SenderAccount)).scalars().all()
        for a in accounts:
            a.daily_sends_today = 0
        db.commit()
        db.close()


def send_blueprint_dms(limit: int = None) -> dict:
    """
    Send DMs to all creators with generated blueprints.
    Respects rate limits and rotates sender accounts.

    Returns stats dict.
    """
    limit = limit or settings.blueprint_batch_size
    db = get_db()
    engine = DMEngine()

    creators = db.execute(
        select(Creator)
        .where(Creator.status == CreatorStatus.BLUEPRINT_GENERATED)
        .limit(limit)
    ).scalars().all()

    stats = {"attempted": 0, "sent": 0, "failed": 0, "no_sender": 0}

    for creator in creators:
        sender = engine.get_available_sender(db)
        if not sender:
            logger.warning("No available sender accounts — stopping batch")
            stats["no_sender"] = len(creators) - stats["attempted"]
            break

        blueprint = db.execute(
            select(Blueprint).where(Blueprint.creator_id == creator.id)
        ).scalar_one_or_none()
        if not blueprint:
            continue

        stats["attempted"] += 1
        success = engine.send_dm(sender, creator, blueprint, db)

        record = DMRecord(
            creator_id=creator.id,
            sender_account=sender.username,
            blueprint_id=blueprint.id,
            sent_at=datetime.utcnow() if success else None,
            delivered=success,
            error=None if success else "send_failed",
        )
        db.add(record)

        if success:
            creator.status = CreatorStatus.DM_SENT
            creator.dm_sent_at = datetime.utcnow()
            stats["sent"] += 1
            logger.info(f"DM sent to @{creator.instagram_handle} via @{sender.username}")
        else:
            creator.status = CreatorStatus.FAILED
            stats["failed"] += 1

        db.commit()

        delay = random.uniform(settings.dm_delay_min_seconds, settings.dm_delay_max_seconds)
        logger.debug(f"Sleeping {delay:.0f}s before next DM")
        time.sleep(delay)

    db.close()
    logger.info(f"DM batch complete: {stats}")
    return stats


def register_sender(username: str, session_file: str, warmed: bool = False) -> SenderAccount:
    """Register a new sender account."""
    db = get_db()
    existing = db.execute(
        select(SenderAccount).where(SenderAccount.username == username)
    ).scalar_one_or_none()

    if existing:
        existing.session_file = session_file
        existing.is_warmed = warmed
        existing.is_active = True
        existing.is_flagged = False
    else:
        account = SenderAccount(
            username=username,
            session_file=session_file,
            is_warmed=warmed,
            warmup_started_at=datetime.utcnow(),
        )
        db.add(account)

    db.commit()
    result = existing or account
    db.close()
    logger.info(f"Registered sender @{username} (warmed={warmed})")
    return result
