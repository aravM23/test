"""
Shadow Pipeline CLI.

Production commands for running the full pipeline or individual stages.
"""
import logging
import click
from rich.console import Console
from rich.table import Table
from rich.panel import Panel

from shadow.db.models import init_db, get_db, Creator, SenderAccount, CreatorStatus
from shadow.config import settings

console = Console()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)


@click.group()
def cli():
    """Shadow Pipeline — Proactive Creator Acquisition."""
    pass


@cli.command()
@click.option("--skip-discovery", is_flag=True, help="Skip ICP discovery phase")
@click.option("--skip-audit", is_flag=True, help="Skip Agent A audit phase")
@click.option("--skip-velocity", is_flag=True, help="Skip Agent B velocity phase")
@click.option("--skip-blueprints", is_flag=True, help="Skip blueprint generation")
@click.option("--skip-dms", is_flag=True, help="Skip DM delivery")
@click.option("--batch", default=50, help="Batch size per phase")
def run(skip_discovery, skip_audit, skip_velocity, skip_blueprints, skip_dms, batch):
    """Run the full Shadow pipeline."""
    from shadow.engine.pipeline import run_pipeline

    console.print(Panel("Shadow Pipeline — Starting", style="bold green"))
    result = run_pipeline(
        skip_discovery=skip_discovery,
        skip_audit=skip_audit,
        skip_velocity=skip_velocity,
        skip_blueprints=skip_blueprints,
        skip_dms=skip_dms,
        batch_limit=batch,
    )
    console.print(Panel(result.summary(), title="Pipeline Results", style="bold cyan"))
    if result.errors:
        for err in result.errors:
            console.print(f"  [red]Error:[/red] {err}")


@cli.command()
@click.option("--max-per-tag", default=30, help="Max creators per hashtag")
@click.option("--max-hashtags", default=5, help="Number of hashtags to scan")
def discover(max_per_tag, max_hashtags):
    """Run ICP discovery only."""
    from shadow.scrapers.icp_scraper import run_discovery
    init_db()
    count = run_discovery(max_hashtags=max_hashtags, max_per_tag=max_per_tag)
    console.print(f"[green]Discovered {count} new ICP creators[/green]")


@cli.command()
@click.option("--limit", default=50, help="Max creators to audit")
def audit(limit):
    """Run Agent A audit on discovered creators."""
    from shadow.agents.auditor import audit_batch
    init_db()
    count = audit_batch(limit=limit)
    console.print(f"[green]Audited {count} creators[/green]")


@cli.command()
@click.option("--limit", default=50, help="Max creators to track")
def velocity(limit):
    """Run Agent B velocity tracking on audited creators."""
    from shadow.agents.velocity_tracker import velocity_batch
    init_db()
    count = velocity_batch(limit=limit)
    console.print(f"[green]Found spikes for {count} creators[/green]")


@cli.command()
@click.option("--limit", default=50, help="Max blueprints to generate")
def blueprints(limit):
    """Generate content blueprints for velocity-checked creators."""
    from shadow.blueprints.generator import generate_blueprints
    init_db()
    count = generate_blueprints(limit=limit)
    console.print(f"[green]Generated {count} blueprints[/green]")


@cli.command()
@click.option("--limit", default=50, help="Max DMs to send")
def send_dms(limit):
    """Send blueprint DMs via warmed accounts."""
    from shadow.engine.dm_engine import send_blueprint_dms
    init_db()
    stats = send_blueprint_dms(limit=limit)

    table = Table(title="DM Results")
    table.add_column("Metric")
    table.add_column("Value", justify="right")
    for k, v in stats.items():
        table.add_row(k, str(v))
    console.print(table)


@cli.command()
@click.argument("username")
@click.argument("session_file")
@click.option("--warmed", is_flag=True, help="Mark account as already warmed up")
def add_sender(username, session_file, warmed):
    """Register a sender account for DM delivery."""
    from shadow.engine.dm_engine import register_sender
    init_db()
    register_sender(username, session_file, warmed=warmed)
    console.print(f"[green]Registered sender @{username}[/green]")


@cli.command()
@click.option("--days", default=30, help="Reporting period in days")
def report(days):
    """Generate analytics report."""
    from shadow.analytics.tracker import generate_report
    init_db()
    r = generate_report(days=days)
    console.print(r)


@cli.command()
def status():
    """Show current pipeline status."""
    init_db()
    db = get_db()

    table = Table(title="Creator Pipeline Status")
    table.add_column("Status")
    table.add_column("Count", justify="right")

    from sqlalchemy import func, select
    for s in CreatorStatus:
        count = db.execute(
            select(func.count(Creator.id)).where(Creator.status == s)
        ).scalar() or 0
        if count > 0:
            table.add_row(s.value, str(count))

    console.print(table)

    senders = db.execute(select(SenderAccount)).scalars().all()
    if senders:
        st = Table(title="Sender Accounts")
        st.add_column("Username")
        st.add_column("Warmed")
        st.add_column("Flagged")
        st.add_column("Today")
        st.add_column("Total")
        for s in senders:
            st.add_row(
                f"@{s.username}",
                "Yes" if s.is_warmed else "No",
                "YES" if s.is_flagged else "No",
                str(s.daily_sends_today),
                str(s.total_sends),
            )
        console.print(st)

    db.close()


@cli.command()
@click.option("--interval", default=None, type=int, help="Override scan interval (hours)")
def schedule(interval):
    """Run the pipeline on a recurring schedule."""
    from apscheduler.schedulers.blocking import BlockingScheduler
    from shadow.engine.pipeline import run_pipeline
    from shadow.engine.dm_engine import DMEngine

    hours = interval or settings.scan_interval_hours
    scheduler = BlockingScheduler()

    scheduler.add_job(
        run_pipeline,
        "interval",
        hours=hours,
        id="shadow_pipeline",
        next_run_time=None,  # don't run immediately, let midnight reset happen first
    )
    scheduler.add_job(
        DMEngine().reset_daily_counts,
        "cron",
        hour=0, minute=0,
        id="reset_daily_counts",
    )

    console.print(f"[green]Scheduler started — pipeline runs every {hours}h[/green]")
    console.print("[dim]Press Ctrl+C to stop[/dim]")

    try:
        run_pipeline()
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        scheduler.shutdown()
        console.print("[yellow]Scheduler stopped[/yellow]")


@cli.command()
@click.argument("handle")
def test_single(handle):
    """Test the full pipeline on a single Instagram handle (for debugging)."""
    from shadow.agents.auditor import Auditor, audit_creator
    from shadow.agents.velocity_tracker import track_velocity
    from shadow.blueprints.generator import BlueprintGenerator
    from sqlalchemy import select as sa_select

    init_db()
    db = get_db()

    existing = db.execute(
        sa_select(Creator).where(Creator.instagram_handle == handle)
    ).scalar_one_or_none()

    if not existing:
        creator = Creator(instagram_handle=handle, status=CreatorStatus.DISCOVERED)
        db.add(creator)
        db.commit()
        creator_id = creator.id
    else:
        creator_id = existing.id
        if existing.status != CreatorStatus.DISCOVERED:
            existing.status = CreatorStatus.DISCOVERED
            db.commit()

    db.close()

    console.print(f"\n[bold]Testing pipeline on @{handle}[/bold]\n")

    console.print("[cyan]Phase 1: Audit[/cyan]")
    audit_creator(creator_id)

    db = get_db()
    creator = db.get(Creator, creator_id)
    if creator and creator.niche:
        console.print(f"  Niche: {creator.niche}")
        console.print(f"  Pillars: {creator.content_pillars}")
        console.print(f"  Weaknesses: {creator.weaknesses}")
    db.close()

    console.print("\n[cyan]Phase 2: Velocity[/cyan]")
    result = track_velocity(creator_id)
    console.print(f"  Competitors: {result.get('competitors', 0)}")
    console.print(f"  Spikes: {result.get('spikes', 0)}")

    console.print("\n[cyan]Phase 3: Blueprint[/cyan]")
    db = get_db()
    creator = db.get(Creator, creator_id)
    if creator and creator.missed_trends:
        gen = BlueprintGenerator()
        bp = gen.generate(creator)
        if bp:
            console.print(Panel(bp["full_dm_message"], title="Generated DM", style="green"))
    else:
        console.print("  [yellow]No spikes found — cannot generate blueprint[/yellow]")
    db.close()


if __name__ == "__main__":
    cli()
