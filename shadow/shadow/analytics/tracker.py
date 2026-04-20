"""
Analytics & Metrics Tracker.

Tracks the full funnel: DM sent → opened → link clicked → converted.
Provides reporting for the primary metric: 15% CTR from DM to Stanley download.
"""
import logging
from datetime import datetime, timedelta

from sqlalchemy import select, func, and_

from shadow.db.models import (
    Creator, CreatorStatus, DMRecord, Blueprint,
    SenderAccount, get_db
)

logger = logging.getLogger(__name__)


def get_funnel_metrics(days: int = 30) -> dict:
    """
    Calculate the full funnel metrics.

    Returns:
        dict with counts and rates for each funnel stage.
    """
    db = get_db()
    cutoff = datetime.utcnow() - timedelta(days=days)

    total_discovered = db.execute(
        select(func.count(Creator.id))
        .where(Creator.discovered_at >= cutoff)
    ).scalar() or 0

    total_audited = db.execute(
        select(func.count(Creator.id))
        .where(
            and_(Creator.audited_at >= cutoff, Creator.audited_at.isnot(None))
        )
    ).scalar() or 0

    total_velocity = db.execute(
        select(func.count(Creator.id))
        .where(
            and_(Creator.velocity_checked_at >= cutoff, Creator.velocity_checked_at.isnot(None))
        )
    ).scalar() or 0

    total_blueprints = db.execute(
        select(func.count(Creator.id))
        .where(
            and_(Creator.blueprint_generated_at >= cutoff, Creator.blueprint_generated_at.isnot(None))
        )
    ).scalar() or 0

    total_dms_sent = db.execute(
        select(func.count(DMRecord.id))
        .where(
            and_(DMRecord.sent_at >= cutoff, DMRecord.delivered == True)
        )
    ).scalar() or 0

    total_opened = db.execute(
        select(func.count(DMRecord.id))
        .where(
            and_(DMRecord.sent_at >= cutoff, DMRecord.opened_at.isnot(None))
        )
    ).scalar() or 0

    total_clicked = db.execute(
        select(func.count(DMRecord.id))
        .where(
            and_(DMRecord.sent_at >= cutoff, DMRecord.link_clicked_at.isnot(None))
        )
    ).scalar() or 0

    total_converted = db.execute(
        select(func.count(DMRecord.id))
        .where(
            and_(DMRecord.sent_at >= cutoff, DMRecord.converted == True)
        )
    ).scalar() or 0

    total_replied = db.execute(
        select(func.count(DMRecord.id))
        .where(
            and_(DMRecord.sent_at >= cutoff, DMRecord.replied == True)
        )
    ).scalar() or 0

    db.close()

    def rate(num, denom):
        return round(num / max(denom, 1) * 100, 1)

    return {
        "period_days": days,
        "discovered": total_discovered,
        "audited": total_audited,
        "velocity_checked": total_velocity,
        "blueprints_generated": total_blueprints,
        "dms_sent": total_dms_sent,
        "dms_opened": total_opened,
        "links_clicked": total_clicked,
        "converted": total_converted,
        "replied": total_replied,
        # Funnel rates
        "audit_rate": rate(total_audited, total_discovered),
        "velocity_rate": rate(total_velocity, total_audited),
        "blueprint_rate": rate(total_blueprints, total_velocity),
        "dm_delivery_rate": rate(total_dms_sent, total_blueprints),
        "open_rate": rate(total_opened, total_dms_sent),
        "ctr": rate(total_clicked, total_dms_sent),  # PRIMARY METRIC: target 15%
        "conversion_rate": rate(total_converted, total_clicked),
        "reply_rate": rate(total_replied, total_dms_sent),
    }


def get_sender_stats() -> list[dict]:
    """Per-sender account breakdown."""
    db = get_db()
    accounts = db.execute(select(SenderAccount)).scalars().all()
    stats = []
    for a in accounts:
        sent = db.execute(
            select(func.count(DMRecord.id))
            .where(DMRecord.sender_account == a.username)
        ).scalar() or 0
        delivered = db.execute(
            select(func.count(DMRecord.id))
            .where(
                and_(DMRecord.sender_account == a.username, DMRecord.delivered == True)
            )
        ).scalar() or 0
        stats.append({
            "username": a.username,
            "total_sends": a.total_sends,
            "today_sends": a.daily_sends_today,
            "is_warmed": a.is_warmed,
            "is_flagged": a.is_flagged,
            "delivery_rate": round(delivered / max(sent, 1) * 100, 1),
        })
    db.close()
    return stats


def get_niche_breakdown() -> list[dict]:
    """Performance breakdown by creator niche."""
    db = get_db()
    niches = db.execute(
        select(Creator.niche, func.count(Creator.id).label("count"))
        .group_by(Creator.niche)
        .order_by(func.count(Creator.id).desc())
    ).all()

    breakdown = []
    for niche, count in niches:
        dm_sent = db.execute(
            select(func.count(DMRecord.id))
            .join(Creator, DMRecord.creator_id == Creator.id)
            .where(and_(Creator.niche == niche, DMRecord.delivered == True))
        ).scalar() or 0
        clicked = db.execute(
            select(func.count(DMRecord.id))
            .join(Creator, DMRecord.creator_id == Creator.id)
            .where(and_(Creator.niche == niche, DMRecord.link_clicked_at.isnot(None)))
        ).scalar() or 0

        breakdown.append({
            "niche": niche or "unknown",
            "creators": count,
            "dms_sent": dm_sent,
            "clicks": clicked,
            "ctr": round(clicked / max(dm_sent, 1) * 100, 1),
        })
    db.close()
    return breakdown


def generate_report(days: int = 30) -> str:
    """Generate a human-readable analytics report."""
    metrics = get_funnel_metrics(days)
    niches = get_niche_breakdown()
    senders = get_sender_stats()

    report = f"""
╔══════════════════════════════════════════════════════════════╗
║  SHADOW PIPELINE — {days}-DAY REPORT                           ║
╚══════════════════════════════════════════════════════════════╝

FUNNEL METRICS
──────────────
  Discovered:       {metrics['discovered']:>6}
  Audited:          {metrics['audited']:>6}  ({metrics['audit_rate']}% of discovered)
  Velocity Checked: {metrics['velocity_checked']:>6}  ({metrics['velocity_rate']}% of audited)
  Blueprints:       {metrics['blueprints_generated']:>6}  ({metrics['blueprint_rate']}% of velocity checked)
  DMs Sent:         {metrics['dms_sent']:>6}  ({metrics['dm_delivery_rate']}% delivery)

ENGAGEMENT
──────────
  DMs Opened:       {metrics['dms_opened']:>6}  ({metrics['open_rate']}% open rate)
  Links Clicked:    {metrics['links_clicked']:>6}  ({metrics['ctr']}% CTR)  ← PRIMARY METRIC
  Converted:        {metrics['converted']:>6}  ({metrics['conversion_rate']}% of clicks)
  Replied:          {metrics['replied']:>6}  ({metrics['reply_rate']}% reply rate)

TARGET: 15% CTR — Currently at {metrics['ctr']}%
"""

    if niches:
        report += "\nNICHE BREAKDOWN\n───────────────\n"
        for n in niches[:10]:
            report += f"  {n['niche']:<20} {n['creators']:>4} creators  {n['dms_sent']:>4} DMs  {n['clicks']:>4} clicks  {n['ctr']}% CTR\n"

    if senders:
        report += "\nSENDER ACCOUNTS\n───────────────\n"
        for s in senders:
            flag = " ⚠️ FLAGGED" if s["is_flagged"] else ""
            warm = "✓" if s["is_warmed"] else "✗"
            report += f"  @{s['username']:<20} {s['total_sends']:>4} total  {s['today_sends']:>2}/day  warm={warm}{flag}\n"

    return report
