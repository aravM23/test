"""
Pipeline Orchestrator.

Runs the full Shadow pipeline in sequence:
  1. ICP Discovery  — find new creators matching the profile
  2. Agent A Audit  — deep-scrape and classify each creator
  3. Agent B Velocity — track competitor spikes they're missing
  4. Blueprint Gen  — create personalized content blueprints
  5. DM Delivery    — send blueprints via warmed accounts

Can be run as a one-shot CLI command or scheduled on an interval.
"""
import logging
from datetime import datetime

from shadow.scrapers.icp_scraper import run_discovery
from shadow.agents.auditor import audit_batch
from shadow.agents.velocity_tracker import velocity_batch
from shadow.blueprints.generator import generate_blueprints
from shadow.engine.dm_engine import send_blueprint_dms
from shadow.analytics.tracker import generate_report
from shadow.db.models import init_db

logger = logging.getLogger(__name__)


class PipelineResult:
    def __init__(self):
        self.started_at = datetime.utcnow()
        self.discovered = 0
        self.audited = 0
        self.velocity_tracked = 0
        self.blueprints_generated = 0
        self.dms_sent = 0
        self.dm_stats = {}
        self.errors: list[str] = []
        self.completed_at: datetime | None = None

    def summary(self) -> str:
        elapsed = (self.completed_at or datetime.utcnow()) - self.started_at
        return (
            f"Shadow Pipeline Run — {elapsed.total_seconds():.0f}s\n"
            f"  Discovered:  {self.discovered} new ICPs\n"
            f"  Audited:     {self.audited} creators\n"
            f"  Velocity:    {self.velocity_tracked} with spikes\n"
            f"  Blueprints:  {self.blueprints_generated} generated\n"
            f"  DMs sent:    {self.dms_sent}\n"
            f"  Errors:      {len(self.errors)}"
        )


def run_pipeline(
    skip_discovery: bool = False,
    skip_audit: bool = False,
    skip_velocity: bool = False,
    skip_blueprints: bool = False,
    skip_dms: bool = False,
    discovery_limit: int = 30,
    batch_limit: int = 50,
) -> PipelineResult:
    """Execute the full Shadow pipeline."""
    init_db()
    result = PipelineResult()
    logger.info("=== Shadow Pipeline Starting ===")

    if not skip_discovery:
        try:
            logger.info("Phase 1: ICP Discovery")
            result.discovered = run_discovery(
                max_hashtags=5, max_per_tag=discovery_limit
            )
        except Exception as e:
            result.errors.append(f"Discovery: {e}")
            logger.error(f"Discovery failed: {e}")

    if not skip_audit:
        try:
            logger.info("Phase 2: Agent A — Audit")
            result.audited = audit_batch(limit=batch_limit)
        except Exception as e:
            result.errors.append(f"Audit: {e}")
            logger.error(f"Audit failed: {e}")

    if not skip_velocity:
        try:
            logger.info("Phase 3: Agent B — Velocity Tracking")
            result.velocity_tracked = velocity_batch(limit=batch_limit)
        except Exception as e:
            result.errors.append(f"Velocity: {e}")
            logger.error(f"Velocity failed: {e}")

    if not skip_blueprints:
        try:
            logger.info("Phase 4: Blueprint Generation")
            result.blueprints_generated = generate_blueprints(limit=batch_limit)
        except Exception as e:
            result.errors.append(f"Blueprints: {e}")
            logger.error(f"Blueprint generation failed: {e}")

    if not skip_dms:
        try:
            logger.info("Phase 5: DM Delivery")
            dm_stats = send_blueprint_dms(limit=batch_limit)
            result.dms_sent = dm_stats.get("sent", 0)
            result.dm_stats = dm_stats
        except Exception as e:
            result.errors.append(f"DM: {e}")
            logger.error(f"DM delivery failed: {e}")

    result.completed_at = datetime.utcnow()
    logger.info("=== Shadow Pipeline Complete ===")
    logger.info(result.summary())

    try:
        report = generate_report()
        logger.info(f"\n{report}")
    except Exception:
        pass

    return result
