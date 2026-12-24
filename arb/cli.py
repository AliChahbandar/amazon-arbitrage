"""Command line: `arb run`, `import-distributor`, `check`, `report`, `fees-check`, `doctor`, `serve`."""
from __future__ import annotations

import datetime as dt
import logging
import os
import secrets
import sys
from pathlib import Path
from typing import Optional

import typer

app = typer.Typer(add_completion=False, no_args_is_help=True, help="Amazon arbitrage deal finder (margin first).")


def _setup_logging(verbose: bool = False) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)


def run_hint(command: str, *, windows: bool | None = None) -> str:
    """How to type a command here: `run.cmd serve` on Windows, `./run serve` on a Mac or Linux."""
    windows = os.name == "nt" if windows is None else windows
    return f"{'run.cmd' if windows else './run'} {command}"


def _money(value: float) -> str:
    return f"-${abs(value):,.2f}" if value < 0 else f"${value:,.2f}"


def _mode_banner() -> None:
    from .sources.base import market_mode

    mode = market_mode()
    if mode == "sample":
        typer.secho("SAMPLE DATA: ARB_FORCE_MOCK=true in .env. Every product and price is invented.", fg=typer.colors.YELLOW)
    elif mode == "upload":
        typer.secho("Using Keepa exports uploaded on the Settings page (no KEEPA_API_KEY).", fg=typer.colors.CYAN)
    elif mode == "none":
        typer.secho("NO AMAZON DATA: no Keepa upload and no KEEPA_API_KEY, so nothing can be priced.", fg=typer.colors.YELLOW)


def _no_market_data(exc: Exception) -> None:
    typer.secho(str(exc), fg=typer.colors.RED)
    raise typer.Exit(1)


@app.command()
def run(
    verbose: bool = typer.Option(False, "--verbose", "-v"),
    top: int = typer.Option(15, help="How many passing deals to print"),
):
    """Analyse every imported supplier item and store the deals."""
    _setup_logging(verbose)
    from .config import load_config
    from .db import init_db, session_scope
    from .models import Deal
    from .pipeline import ensure_sample_data, run_pipeline
    from .sources.base import NoMarketData, market_mode
    from sqlalchemy import select

    _mode_banner()
    init_db()
    cfg = load_config()
    with session_scope() as session:
        if market_mode(session) == "sample" and ensure_sample_data(session):
            typer.echo("Loaded sample suppliers, price lists and watchlist.")
        try:
            result = run_pipeline(session, cfg, username="cli")
        except NoMarketData as exc:
            _no_market_data(exc)
        typer.echo(
            f"\nRun {result.id} ({result.source}): {result.items_total} supplier items, {result.deals_total} deals, "
            f"{result.deals_pass} pass, {result.not_found} not found on Amazon, {len(result.errors)} problems."
            + (f" {result.not_sellable} left out: Amazon says our account can't sell them." if result.not_sellable else "")
        )
        for problem in result.errors[:10]:
            typer.secho(f"  ! {problem}", fg=typer.colors.YELLOW)
        deals = session.scalars(select(Deal).where(Deal.status == "pass").order_by(Deal.net_profit.desc()).limit(top)).all()
        if deals:
            typer.echo(f"\nTop {len(deals)} passing deals (90-day average Buy Box):")
            typer.echo(f"{'net/unit':>9} {'margin':>7} {'ROI':>6} {'pessim.':>8} {'score':>6}  product")
            for d in deals:
                typer.echo(f"{_money(d.net_profit):>9} {d.margin_pct:>6.0f}% {d.roi_pct:>5.0f}% {_money(d.pess_profit):>8} {d.score:>6.0f}  {d.title[:62]}")
    typer.echo(f"\nOpen the dashboard with:  {run_hint('serve')}")


@app.command("import-distributor")
def import_distributor(
    file: Path = typer.Argument(..., exists=True, readable=True, help="CSV or XLSX price list"),
    supplier: Optional[str] = typer.Option(None, "--supplier", "-s", help="Supplier name (created if new). Defaults to the name in the mapping."),
    mapping: Optional[str] = typer.Option(None, "--mapping", "-m", help="Mapping name in config/mappings (guessed from headers if omitted)"),
    save_mapping_as: Optional[str] = typer.Option(None, "--save-mapping", help="Save the guessed mapping under this name"),
):
    """Import a distributor price list using that supplier's saved column mapping."""
    _setup_logging()
    from .db import get_or_create_supplier, init_db, session_scope
    from .sources.distributor import guess_mapping, import_price_list, load_mapping, read_table, save_mapping

    init_db()
    if mapping:
        column_mapping = load_mapping(mapping)
        supplier = supplier or column_mapping.supplier
    if not supplier:
        typer.secho("Give the supplier a name with --supplier.", fg=typer.colors.RED)
        raise typer.Exit(1)
    if not mapping:
        column_mapping = guess_mapping(list(read_table(file).columns), supplier=supplier)
        typer.echo("No mapping given; guessed from the headers:")
        for field, column in column_mapping.columns.items():
            typer.echo(f"  {field:10} <- {column}")
        if save_mapping_as:
            typer.echo(f"Saved mapping to {save_mapping(save_mapping_as, column_mapping)}")
    with session_scope() as session:
        sup = get_or_create_supplier(session, supplier)
        try:
            record, result = import_price_list(session, sup, file, column_mapping, mapping_name=mapping or save_mapping_as or "")
        except ValueError as exc:
            typer.secho(f"Import failed: {exc}", fg=typer.colors.RED)
            raise typer.Exit(1)
        typer.echo(f"Imported {record.rows_imported} of {record.rows_total} rows for {sup.name}; {record.rows_skipped} skipped.")
        for error in result.errors[:15]:
            typer.secho(f"  row {error.row}: {error.reason}", fg=typer.colors.YELLOW)
    typer.echo(f"Now run:  {run_hint('run')}")


@app.command()
def check(
    code: str = typer.Argument(..., help="UPC, EAN or ASIN"),
    cost: float = typer.Argument(..., help="Your cost for one supplier unit"),
    case_pack: int = typer.Option(1, help="Units per case"),
    moq: int = typer.Option(1, help="Supplier minimum, in units"),
):
    """Instant full-profit breakdown for one product."""
    _setup_logging()
    from .config import load_config
    from .pipeline import quick_check

    _mode_banner()
    from .sources.base import NoMarketData

    try:
        result = quick_check(code, cost, load_config(), case_pack=case_pack, moq_units=moq)
    except NoMarketData as exc:
        _no_market_data(exc)
    if result is None:
        typer.secho(f"{code}: not found.", fg=typer.colors.RED)
        raise typer.Exit(1)
    m, e = result.market, result.econ
    typer.echo(f"\n{m.title}\nASIN {m.asin} | {m.brand} | {m.category_key} | {e.base.size_tier}, {e.base.shipping_weight_lb:.2f} lb billed")
    typer.echo(f"\n{'':34}{'90-day avg':>12}{'today':>12}{'pessimistic':>13}{'FBM':>10}")
    typer.echo(f"{'Sale price':34}{_money(e.base.sale_price):>12}{_money(e.today.sale_price):>12}{_money(e.pessimistic.sale_price):>13}{_money(e.fbm.sale_price):>10}")
    labels = [label for label, _ in e.base.lines()] + [label for label, _ in e.fbm.lines() if label.startswith("FBM")]
    for label in dict.fromkeys(labels):
        cells = [dict(b.lines()).get(label, 0.0) for b in (e.base, e.today, e.pessimistic, e.fbm)]
        typer.echo(f"{'  - ' + label:34}{_money(cells[0]):>12}{_money(cells[1]):>12}{_money(cells[2]):>13}{_money(cells[3]):>10}")
    typer.secho(f"{'NET PROFIT per unit':34}{_money(e.base.net_profit):>12}{_money(e.today.net_profit):>12}{_money(e.pessimistic.net_profit):>13}{_money(e.fbm.net_profit):>10}", bold=True)
    typer.echo(f"{'Net margin':34}{e.base.margin_pct:>11.1f}%{e.today.margin_pct:>11.1f}%{e.pessimistic.margin_pct:>12.1f}%{e.fbm.margin_pct:>9.1f}%")
    typer.echo(f"{'ROI':34}{e.base.roi_pct:>11.1f}%{e.today.roi_pct:>11.1f}%{e.pessimistic.roi_pct:>12.1f}%{e.fbm.roi_pct:>9.1f}%")
    color = {"pass": typer.colors.GREEN, "fail": typer.colors.RED, "skip": typer.colors.YELLOW}[result.status]
    typer.secho(f"\nVerdict: {result.status.upper()} (score {result.score:.0f}/100)", fg=color, bold=True)
    for reason in result.reasons:
        typer.echo(f"  - {reason}")
    for flag in result.flags:
        typer.echo(f"  [{flag.label}] {flag.detail}")
    p = result.plan
    typer.echo(f"\nMy share of sales: {p.my_monthly_share:.0f} units/month. Suggested buy: {p.qty_low}-{p.qty_high} units "
               f"(suggested {p.qty_suggested}, about {p.weeks_of_stock:.1f} weeks). Prep center: {e.base.prep_center}.")
    if e.cheapest_prep_key and e.cheapest_prep_gain > 0:
        best = next(c for c in e.prep_comparison if c.center_key == e.cheapest_prep_key)
        typer.echo(f"Cheapest usable prep center: {best.center_name} (+{_money(e.cheapest_prep_gain)} per unit vs the default).")


@app.command()
def report(out: Optional[Path] = typer.Option(None, help="Folder for the report files (default data/reports)")):
    """Write deals.csv, categories.csv and a summary, and print the category comparison."""
    _setup_logging()
    from .config import load_config
    from .db import init_db, session_scope
    from .reports import category_comparison, write_reports

    _mode_banner()
    init_db()
    cfg = load_config()
    with session_scope() as session:
        paths = write_reports(session, cfg, out)
        rows = category_comparison(session, cfg)
    typer.echo(f"\n{'#':>2} {'category':32} {'pass':>7} {'avg net':>8} {'margin':>7} {'ROI':>6} {'weeks':>6} {'gating':>7}")
    for r in rows:
        typer.echo(f"{r.rank:>2} {r.label:32} {str(r.deals_pass) + '/' + str(r.deals_found):>7} {_money(r.avg_net_profit):>8} "
                   f"{r.avg_margin_pct:>6.0f}% {r.avg_roi_pct:>5.0f}% {r.avg_weeks_to_sell:>6.1f} {r.gating_difficulty:>5}/5")
    typer.echo("")
    for name, path in paths.items():
        typer.echo(f"{name}: {path}")


@app.command("fees-check")
def fees_check():
    """Show every fee source, when it was checked, and what still needs a human check against Seller Central."""
    from .config import load_config
    from .fees import audit_fees

    cfg = load_config()
    today = dt.date.today()
    problems = 0
    typer.echo(f"Fee config last reviewed {cfg.fees['meta']['last_checked']} (stale after {cfg.fees['meta']['stale_after_days']} days)\n")
    for row in audit_fees(cfg.fees, today):
        tags = []
        if row["stale"]:
            tags.append("STALE")
        if not row["verified_against_amazon"]:
            tags.append("not verified against Amazon")
        if row["estimated"]:
            tags.append("ESTIMATED")
        problems += bool(tags)
        color = typer.colors.YELLOW if tags else typer.colors.GREEN
        typer.secho(f"{'!' if tags else 'ok':>2} {row['name']}", fg=color)
        typer.echo(f"     checked {row['checked']} ({row['age_days']} days ago) | {row['source_url']}")
        if tags:
            typer.echo(f"     {', '.join(tags)}")
    stale_preps = [p["name"] for p in cfg.prep_centers.values() if (today - p["checked"]).days > 90]
    typer.echo(f"\nPrep centers: {len(cfg.prep_centers)} priced, {len(stale_preps)} older than 90 days.")
    directory = [p["name"] for p in cfg.prep_centers.values() if p.get("source_type") != "own_site"]
    if directory:
        typer.echo(f"  Relayed by a directory, confirm on their own site: {', '.join(directory)}")
    typer.echo(f"\n{problems} fee blocks need attention. Compare them with Seller Central > Help > 'FBA fulfillment fees', then "
               "update config/fees.yaml (numbers, `checked` date and `verified_against_amazon: true`).")


@app.command()
def doctor():
    """Check the setup: config, keys, database, accounts, email."""
    from .config import ConfigError, load_config
    from .settings import get_env

    ok = True

    def line(good: bool | None, text: str) -> None:
        nonlocal ok
        mark, color = {True: ("ok", typer.colors.GREEN), False: ("XX", typer.colors.RED), None: ("--", typer.colors.YELLOW)}[good]
        if good is False:
            ok = False
        typer.secho(f"[{mark}] {text}", fg=color)

    line(sys.version_info >= (3, 11), f"Python {sys.version.split()[0]} (3.11+ needed)")
    try:
        cfg = load_config(reload=True)
        line(True, f"Config loaded: {len(cfg.categories)} categories, {len(cfg.prep_centers)} prep centers, default prep center '{cfg.costs.default_prep_center}'")
    except ConfigError as exc:
        line(False, f"Config: {exc}")
        raise typer.Exit(1)
    env = get_env()
    from .paths import ROOT

    line((ROOT / ".env").exists() or None, ".env file present" if (ROOT / ".env").exists() else ".env missing: copy .env.example to .env")
    from .sources.base import market_mode

    mode = market_mode()
    mode_text = {"api": "Keepa key set: live data", "upload": "No KEEPA_API_KEY: using uploaded Keepa exports",
                 "sample": "ARB_FORCE_MOCK=true: showing invented SAMPLE data",
                 "none": "No KEEPA_API_KEY and no Keepa upload: no Amazon prices, so no deals"}[mode]
    line(True if mode in ("api", "upload") else None, mode_text)
    line(True if env.spapi_enabled else None, "SP-API enabled" if env.spapi_enabled else "SP-API off (fine until the seller account is live)")
    line(bool(env.session_secret) or None, "SESSION_SECRET set" if env.session_secret else f"SESSION_SECRET missing: `{run_hint('serve')}` will create one in .env")
    line(bool(env.user1_name and env.user1_password) or None, f"Login account 1: {env.user1_name or 'not set'}")
    line(bool(env.user2_name and env.user2_password) or None, f"Login account 2: {env.user2_name or 'not set'}")
    line(True if env.smtp_configured else None, "SMTP configured: emails can be sent on click" if env.smtp_configured else "SMTP not set: emails can be drafted and copied, not sent")
    try:
        from sqlalchemy import func, select

        from .db import get_business, init_db, session_scope
        from .models import Deal, Supplier, SupplierItem, User

        init_db()
        with session_scope() as session:
            users = session.scalar(select(func.count(User.id)))
            line(users > 0 or None, f"Database ok: {users} users, {session.scalar(select(func.count(Supplier.id)))} suppliers, "
                 f"{session.scalar(select(func.count(SupplierItem.id)))} price-list items, {session.scalar(select(func.count(Deal.id)))} deals")
            business = get_business(session)
            line(bool(business["business_name"] and business["address"]) or None,
                 "Business name and address set (needed before any email can be sent)" if business["business_name"] and business["address"]
                 else "Business name / postal address not set: add them under Settings before sending email")
    except Exception as exc:
        line(False, f"Database: {exc}")
    from .fees import audit_fees

    pending = [r for r in audit_fees(cfg.fees) if r["stale"] or not r["verified_against_amazon"]]
    line(None if pending else True, f"{len(pending)} fee blocks not yet verified against Amazon (run `{run_hint('fees-check')}`)" if pending else "All fee blocks verified")
    typer.echo("\nAll required checks passed." if ok else "\nSomething required is broken (see XX above).")
    raise typer.Exit(0 if ok else 1)


def ensure_env_file() -> list[str]:
    """Create `.env` from `.env.example` with a session secret and two random passwords if it is missing."""
    from .paths import ROOT

    env_path, example = ROOT / ".env", ROOT / ".env.example"
    messages: list[str] = []
    if not env_path.exists():
        text = example.read_text(encoding="utf-8") if example.exists() else ""
        env_path.write_text(text, encoding="utf-8")
        messages.append("Created .env from .env.example")
    text = env_path.read_text(encoding="utf-8")
    changed = False

    def fill(key: str, value: str) -> None:
        nonlocal text, changed
        lines = text.splitlines()
        for i, line_text in enumerate(lines):
            if line_text.strip().startswith(f"{key}="):
                if line_text.split("=", 1)[1].strip():
                    return
                lines[i] = f"{key}={value}"
                break
        else:
            lines.append(f"{key}={value}")
        text = "\n".join(lines) + "\n"
        changed = True
        messages.append(f"Generated {key}")

    fill("SESSION_SECRET", secrets.token_urlsafe(48))
    fill("USER1_NAME", "ali")
    fill("USER1_PASSWORD", secrets.token_urlsafe(12))
    fill("USER2_NAME", "partner")
    fill("USER2_PASSWORD", secrets.token_urlsafe(12))
    if changed:
        env_path.write_text(text, encoding="utf-8")
        env_path.chmod(0o600)
    return messages


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Use 0.0.0.0 inside Docker"),
    port: int = typer.Option(8000),
    reload: bool = typer.Option(False, help="Auto-reload on code changes (development)"),
):
    """Start the dashboard at http://127.0.0.1:8000"""
    _setup_logging()
    import uvicorn

    for message in ensure_env_file():
        typer.echo(message)
    from .settings import get_env, reset_env_cache

    reset_env_cache()
    env = get_env()
    _mode_banner()
    typer.echo(f"Dashboard: http://{host}:{port}   (log in as '{env.user1_name}' or '{env.user2_name}'; passwords are in .env)")
    uvicorn.run("arb.web.app:app", host=host, port=port, reload=reload, proxy_headers=True, forwarded_allow_ips="*")


@app.command()
def watch():
    """Look for deals on a timer without the dashboard (for a server). Interval: Settings or config/rules.yaml."""
    _setup_logging()
    from .config import load_config
    from .db import init_db
    from .scheduler import Scheduler

    _mode_banner()
    init_db()
    schedule = load_config().rules.schedule
    if not schedule.enabled:
        typer.secho("Automatic runs are off (schedule.enabled in config/rules.yaml). Turn them on first.", fg=typer.colors.YELLOW)
        raise typer.Exit(1)
    typer.echo(f"Looking for deals every {schedule.every_minutes} minutes. Press Ctrl+C to stop.")
    typer.echo("Nothing is bought, listed or emailed; this only runs the deal finder and writes reports.")
    try:
        Scheduler().run_forever()
    except KeyboardInterrupt:
        typer.echo("Stopped.")


@app.command("clear-sample")
def clear_sample():
    """Remove the sample suppliers and deals (the dashboard also does this when it starts)."""
    from .db import init_db, session_scope
    from .pipeline import clear_sample_data

    init_db()
    with session_scope() as session:
        typer.echo(f"Removed {clear_sample_data(session)} sample suppliers and their deals.")


@app.command("set-password")
def set_password(username: str, password: str = typer.Option(..., prompt=True, hide_input=True, confirmation_prompt=True)):
    """Change a dashboard password."""
    from sqlalchemy import select

    from .auth import hash_password
    from .db import init_db, session_scope
    from .models import User

    init_db()
    with session_scope() as session:
        user = session.scalar(select(User).where(User.username == username.lower()))
        if user is None:
            typer.secho(f"No user '{username}'.", fg=typer.colors.RED)
            raise typer.Exit(1)
        user.password_hash = hash_password(password)
    typer.echo(f"Password updated for {username}.")


if __name__ == "__main__":
    app()
