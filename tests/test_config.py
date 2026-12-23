"""Config loading and validated editing."""
import datetime as dt
import shutil
from pathlib import Path

import pytest
import yaml

from arb.config import ConfigError, load_config, save_costs, save_rules

ROOT = Path(__file__).resolve().parent.parent


def test_live_config_loads_and_is_complete():
    cfg = load_config(ROOT / "config", reload=True)
    assert {"toys", "kitchen_home", "health_beauty", "household", "grocery", "pet", "other"} <= set(cfg.categories)
    assert len(cfg.prep_centers) >= 8 and cfg.costs.default_prep_center in cfg.prep_centers
    for center in cfg.prep_centers.values():
        assert center["pricing_url"].startswith("http") and isinstance(center["checked"], dt.date)
        assert center["source_type"] in {"own_site", "directory"}
    for category in cfg.categories.values():
        assert category["referral"]["tiers"] and "returns_reserve_pct" in category
    assert cfg.categories["toys"]["returns_reserve_pct"] == 4.0 and cfg.costs.reserves.returns_reserve_pct_default == 2.0
    assert cfg.categories["toys"]["holiday_rules"]["fbm_requirements"]
    t = cfg.rules.thresholds
    assert (t.min_net_profit, t.min_roi_pct, t.min_margin_pct) == (0, 25, 12)
    assert (t.fast_seller_monthly_sold, t.fast_seller_min_roi_pct, t.fast_seller_min_margin_pct) == (1000, 20, 10)
    assert cfg.costs.sales_tax.has_resale_certificate is True
    assert t.require_sales_estimate is True and t.too_good_roi_pct == 200
    assert cfg.rules.skip_rules.max_fba_offers == 15 and cfg.rules.spend_filter.enabled is False


def test_supplier_seed_uses_only_public_business_contacts():
    seed = yaml.safe_load((ROOT / "config" / "suppliers_seed.yaml").read_text())["suppliers"]
    assert len(seed) >= 30
    categories = {c for s in seed for c in s["categories"]}
    assert {"toys", "kitchen_home", "health_beauty", "household", "grocery", "pet"} <= categories
    for supplier in seed:
        assert supplier["website"].startswith("http") and supplier["verified"]
        email = supplier.get("email")
        if email:   # general company inboxes only, never a named person
            assert email.split("@")[0].lower() in {"sales", "info", "hello", "customercare", "newaccounts", "service"}


@pytest.fixture()
def config_copy(tmp_path):
    shutil.copytree(ROOT / "tests" / "fixtures" / "config", tmp_path / "config")
    return tmp_path / "config"


def test_saving_rules_keeps_comments_and_validates(config_copy):
    rules = save_rules({"thresholds.min_net_profit": 3.5, "skip_rules.max_fba_offers": 10}, config_copy)
    assert rules.thresholds.min_net_profit == 3.5
    text = (config_copy / "rules.yaml").read_text()
    assert "min_net_profit: 3.5" in text and "# dollars per unit" in text       # comment survived
    assert load_config(config_copy, reload=True).rules.skip_rules.max_fba_offers == 10

    before = (config_copy / "rules.yaml").read_text()
    for bad in ({"scoring.weights.margin": 95}, {"thresholds.min_margin_pct": 250}, {"buy_quantity.weeks_of_stock_max": 2},
                {"skip_rules.max_fba_offers": "many"}):
        with pytest.raises(ConfigError):
            save_rules(bad, config_copy)
        assert (config_copy / "rules.yaml").read_text() == before                # an invalid edit writes nothing


def test_saving_costs(config_copy):
    costs = save_costs({"default_prep_center": "urva_prep_center", "prep.assumed_monthly_units": 800}, config_copy)
    assert costs.default_prep_center == "urva_prep_center" and costs.prep.assumed_monthly_units == 800
    with pytest.raises(ConfigError, match="Unknown prep center"):
        save_costs({"default_prep_center": "not_a_center"}, config_copy)
    with pytest.raises(ConfigError):
        save_costs({"freight.supplier_to_prep_per_lb": -1}, config_copy)


def test_broken_config_is_reported_clearly(config_copy):
    (config_copy / "costs.yaml").write_text("default_prep_center: nowhere\n")
    with pytest.raises(ConfigError, match="nowhere"):
        load_config(config_copy, reload=True)
    (config_copy / "fees.yaml").unlink()
    with pytest.raises(ConfigError, match="Missing config file"):
        load_config(config_copy, reload=True)


def test_older_database_gets_the_new_columns(tmp_path):
    """A database created before deal-linked emails existed is upgraded in place, keeping its rows."""
    from sqlalchemy import create_engine, inspect, text

    from arb.db import ensure_columns

    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE outreach_emails (id INTEGER PRIMARY KEY, supplier_id INTEGER, subject VARCHAR(300))"))
        conn.execute(text("INSERT INTO outreach_emails (id, supplier_id, subject) VALUES (1, 7, 'kept')"))
    assert sorted(ensure_columns(engine)) == ["outreach_emails.deal_id", "outreach_emails.deal_title"]
    assert ensure_columns(engine) == []                                   # second start: nothing to do
    assert {"deal_id", "deal_title"} <= {c["name"] for c in inspect(engine).get_columns("outreach_emails")}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT subject, deal_id FROM outreach_emails")).one() == ("kept", None)
    engine.dispose()
