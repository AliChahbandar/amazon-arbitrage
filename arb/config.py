"""Loads the YAML config. Fees, costs and rules live in `config/`, never in code.

`rules.yaml` and `costs.yaml` are validated with pydantic and can be edited from the dashboard; edits are
written back with ruamel so the comments in the files survive.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, ValidationError, model_validator
from ruamel.yaml import YAML

from .paths import config_dir


# ------------------------------------------------------------------ rules
class Thresholds(BaseModel):
    min_net_profit: float = Field(2.0, ge=0, le=1000)
    min_roi_pct: float = Field(30.0, ge=0, le=1000)
    min_margin_pct: float = Field(15.0, ge=0, le=100)
    require_pessimistic_profit: bool = True
    # Products bought this often a month (all sellers, from Keepa) only need the lower bar below. 0 = off.
    fast_seller_monthly_sold: int = Field(0, ge=0, le=10_000_000)
    fast_seller_min_roi_pct: float = Field(20.0, ge=0, le=1000)
    fast_seller_min_margin_pct: float = Field(10.0, ge=0, le=100)


class SkipRules(BaseModel):
    max_amazon_instock_pct_90d: float = Field(30.0, ge=0, le=100)
    max_fba_offers: int = Field(15, ge=1, le=500)
    max_price_drop_pct_90d: float = Field(15.0, ge=0, le=100)
    # Skip a listing with fewer known sales a month than this. 1 = skip only when there is evidence of no
    # sale at all in 30 days. An unknown sales rate is a warning flag, not a skip.
    min_monthly_sales: int = Field(1, ge=0, le=100000)


class FlagRules(BaseModel):
    fuzzy_match_threshold: float = Field(0.45, ge=0, le=1)
    gated_brands: list[str] = []
    hazmat_keywords: list[str] = []


class BuyQuantity(BaseModel):
    weeks_of_stock_min: float = Field(6, gt=0, le=52)
    weeks_of_stock_max: float = Field(8, gt=0, le=52)

    @model_validator(mode="after")
    def _ordered(self):
        if self.weeks_of_stock_max < self.weeks_of_stock_min:
            raise ValueError("weeks_of_stock_max must be at least weeks_of_stock_min")
        return self


class SpendFilter(BaseModel):
    enabled: bool = False
    max_min_order_cost: float = Field(3000, gt=0)
    presets: list[float] = [1000, 3000, 5000]


class PlannerRules(BaseModel):
    max_weeks_of_stock: float = Field(8, gt=0, le=104)
    concentration_warning_pct: float = Field(50, ge=0, le=100)
    max_share_per_item_pct: float = Field(100, gt=0, le=100)   # most of the budget one item may take
    min_bought_per_month: int = Field(0, ge=0)   # What to buy: only items Amazon customers buy this often (all sellers)


class ScoreWeights(BaseModel):
    margin: float = Field(30, ge=0)
    roi: float = Field(30, ge=0)
    velocity: float = Field(15, ge=0)
    competition: float = Field(12.5, ge=0)
    stability: float = Field(12.5, ge=0)

    @model_validator(mode="after")
    def _sum_to_100(self):
        total = self.margin + self.roi + self.velocity + self.competition + self.stability
        if abs(total - 100) > 0.01:
            raise ValueError(f"score weights must add to 100 (they add to {total:g})")
        return self


class FullMarks(BaseModel):
    margin_pct: float = Field(35.0, gt=0)
    roi_pct: float = Field(100.0, gt=0)
    monthly_units_my_share: float = Field(150, gt=0)
    fba_offers_best: int = Field(2, ge=0)
    price_range_pct_best: float = Field(5.0, ge=0)
    price_range_pct_worst: float = Field(30.0, gt=0)


class Scoring(BaseModel):
    weights: ScoreWeights = ScoreWeights()
    full_marks: FullMarks = FullMarks()


class Schedule(BaseModel):
    """Automatic runs while the dashboard (or `./run watch`) is running. They only analyse; nothing is bought or sent."""
    enabled: bool = True
    every_minutes: int = Field(60, ge=15, le=1440)
    pricelists_folder: str = "pricelists"   # files dropped here are imported before each run when they change
    write_reports: bool = True


class KeepaUploadRules(BaseModel):
    """Keepa Pro exports uploaded by hand instead of the API."""
    max_age_days: int = Field(7, ge=1, le=365)          # older uploaded data gets a "Keepa data N days old" flag
    codes_per_file: int = Field(10000, ge=100, le=100000)  # "Codes for Keepa" splits bigger lists into parts


class Rules(BaseModel):
    schedule: Schedule = Schedule()
    keepa_upload: KeepaUploadRules = KeepaUploadRules()
    thresholds: Thresholds = Thresholds()
    skip_rules: SkipRules = SkipRules()
    flags: FlagRules = FlagRules()
    buy_quantity: BuyQuantity = BuyQuantity()
    spend_filter: SpendFilter = SpendFilter()
    planner: PlannerRules = PlannerRules()
    scoring: Scoring = Scoring()


# ------------------------------------------------------------------ costs
class PrepAssumptions(BaseModel):
    assumed_monthly_units: int = Field(300, ge=1, le=1_000_000)
    customer_type: Literal["wholesale", "online_arbitrage"] = "wholesale"
    amortize_setup_fee_months: int = Field(12, ge=1, le=60)


class Freight(BaseModel):
    supplier_to_prep_per_lb: float = Field(0.50, ge=0, le=50)
    supplier_to_prep_min_per_unit: float = Field(0.10, ge=0, le=50)
    prep_to_amazon_per_lb: float = Field(0.40, ge=0, le=50)
    prep_to_amazon_min_per_unit: float = Field(0.08, ge=0, le=50)
    source_note: str = ""
    checked: dt.date | None = None


class LeadTime(BaseModel):
    supplier_to_prep_days: int = Field(7, ge=0, le=120)
    prep_turnaround_days: int = Field(4, ge=0, le=120)
    prep_to_amazon_days: int = Field(7, ge=0, le=120)
    amazon_checkin_days: int = Field(5, ge=0, le=120)

    @property
    def total_days(self) -> int:
        return (
            self.supplier_to_prep_days + self.prep_turnaround_days + self.prep_to_amazon_days + self.amazon_checkin_days
        )


class SalesTax(BaseModel):
    has_resale_certificate: bool = False


class Reserves(BaseModel):
    returns_reserve_pct_default: float = Field(2.0, ge=0, le=50)
    defect_buffer_pct: float = Field(1.0, ge=0, le=50)


class SellerPlan(BaseModel):
    expected_monthly_units: int = Field(300, ge=1, le=1_000_000)


class Scenario(BaseModel):
    default_months_to_sell: float = Field(1.75, gt=0, le=24)
    pessimistic_time_multiplier: float = Field(2.0, ge=1, le=10)
    min_storage_months: float = Field(0.5, ge=0, le=12)


class Fbm(BaseModel):
    shipping_per_lb: float = Field(1.10, ge=0)
    shipping_base: float = Field(4.25, ge=0)
    packaging_per_unit: float = Field(0.45, ge=0)
    handling_per_unit: float = Field(0.75, ge=0)
    source_note: str = ""
    checked: dt.date | None = None


class SelfPrep(BaseModel):
    """We label and pack ourselves and ship straight to Amazon. Shown next to the prep-center numbers."""
    supplies_per_unit: float = Field(0.15, ge=0, le=50)   # labels, bags, boxes, tape
    labor_per_unit: float = Field(0.0, ge=0, le=50)       # our own time; 0 = not counted
    sales_tax_pct: float = Field(7.5, ge=0, le=20)        # our county's rate, used only without a resale certificate
    location: str = "Ourselves"


class OutreachLimits(BaseModel):
    max_emails_per_hour: int = Field(10, ge=1, le=200)
    max_emails_per_day: int = Field(40, ge=1, le=1000)
    min_seconds_between_sends: int = Field(20, ge=0, le=3600)
    follow_up_after_days: int = Field(5, ge=1, le=90)


class Costs(BaseModel):
    default_prep_center: str = "ready_set_prep_n_pack"
    prep: PrepAssumptions = PrepAssumptions()
    freight: Freight = Freight()
    lead_time: LeadTime = LeadTime()
    sales_tax: SalesTax = SalesTax()
    reserves: Reserves = Reserves()
    seller_plan: SellerPlan = SellerPlan()
    scenario: Scenario = Scenario()
    fbm: Fbm = Fbm()
    self_prep: SelfPrep = SelfPrep()
    outreach: OutreachLimits = OutreachLimits()


# ------------------------------------------------------------------ bundle
class Config(BaseModel):
    fees: dict[str, Any]
    categories: dict[str, Any]
    categories_meta: dict[str, Any] = {}
    prep_centers: dict[str, Any]
    prep_meta: dict[str, Any] = {}
    prep_quote_only: list[dict[str, Any]] = []
    rules: Rules
    costs: Costs

    def category(self, key: str | None) -> dict[str, Any]:
        return self.categories.get(key or "other") or self.categories["other"]

    def prep_center(self, key: str | None = None) -> dict[str, Any]:
        key = key or self.costs.default_prep_center
        if key not in self.prep_centers:
            key = next(iter(self.prep_centers))
        return self.prep_centers[key]


class ConfigError(Exception):
    pass


def _read(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigError(f"Missing config file: {path}")
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name} must be a YAML mapping")
    return data


_cache: dict[str, Config] = {}


def load_config(directory: Path | None = None, *, reload: bool = False) -> Config:
    directory = Path(directory) if directory else config_dir()
    key = str(directory)
    if key in _cache and not reload:
        return _cache[key]
    fees = _read(directory / "fees.yaml")
    cats = _read(directory / "categories.yaml")
    preps = _read(directory / "prep_centers.yaml")
    try:
        rules = Rules.model_validate(_read(directory / "rules.yaml"))
        costs = Costs.model_validate(_read(directory / "costs.yaml"))
    except ValidationError as exc:
        raise ConfigError(f"Invalid rules/costs config: {exc}") from exc
    if "other" not in cats.get("categories", {}):
        raise ConfigError("categories.yaml needs an 'other' fallback category")
    if costs.default_prep_center not in preps.get("prep_centers", {}):
        raise ConfigError(f"default_prep_center '{costs.default_prep_center}' is not in prep_centers.yaml")
    cfg = Config(
        fees=fees,
        categories=cats["categories"],
        categories_meta=cats.get("meta", {}),
        prep_centers=preps["prep_centers"],
        prep_meta=preps.get("meta", {}),
        prep_quote_only=preps.get("quote_only", []) or [],
        rules=rules,
        costs=costs,
    )
    _cache[key] = cfg
    return cfg


def clear_config_cache() -> None:
    _cache.clear()


# ------------------------------------------------------------------ saving
def _set_path(doc: Any, dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    node = doc
    for part in parts[:-1]:
        if part not in node or node[part] is None:
            node[part] = {}
        node = node[part]
    node[parts[-1]] = value


def _get_path(doc: Any, dotted: str) -> Any:
    node = doc
    for part in dotted.split("."):
        node = node[part]
    return node


def update_yaml(filename: str, updates: dict[str, Any], model: type[BaseModel], directory: Path | None = None) -> BaseModel:
    """Apply dotted-path updates to a YAML file after validating the result. Raises ConfigError if invalid."""
    directory = Path(directory) if directory else config_dir()
    path = directory / filename
    rt = YAML()
    rt.preserve_quotes = True
    rt.width = 4096  # never re-wrap long lines
    rt.indent(mapping=2, sequence=4, offset=2)
    with path.open(encoding="utf-8") as fh:
        doc = rt.load(fh)
    for dotted, value in updates.items():
        _set_path(doc, dotted, value)
    # validate the merged document before anything touches the disk
    plain = yaml.safe_load(_dump_to_string(rt, doc))
    try:
        validated = model.model_validate(plain)
    except ValidationError as exc:
        messages = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
        raise ConfigError(messages) from exc
    tmp = path.with_suffix(".yaml.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        rt.dump(doc, fh)
    tmp.replace(path)
    clear_config_cache()
    return validated


def _dump_to_string(rt: YAML, doc: Any) -> str:
    import io

    buf = io.StringIO()
    rt.dump(doc, buf)
    return buf.getvalue()


def save_rules(updates: dict[str, Any], directory: Path | None = None) -> Rules:
    return update_yaml("rules.yaml", updates, Rules, directory)  # type: ignore[return-value]


def save_costs(updates: dict[str, Any], directory: Path | None = None) -> Costs:
    directory = Path(directory) if directory else config_dir()
    if "default_prep_center" in updates:
        preps = _read(directory / "prep_centers.yaml").get("prep_centers", {})
        if updates["default_prep_center"] not in preps:
            raise ConfigError(f"Unknown prep center: {updates['default_prep_center']}")
    return update_yaml("costs.yaml", updates, Costs, directory)  # type: ignore[return-value]
