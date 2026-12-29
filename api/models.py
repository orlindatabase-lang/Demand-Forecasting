"""Pydantic response schemas for the SKU Production Plan API.

Field names match the dashboard's `PlanningRow` type exactly so the React app
can consume this API with no transformation.
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class PlanRow(BaseModel):
    skuCode: str
    designNo: str
    date: str  # snapshot date (ISO)
    forecast7: int
    forecast10: int
    forecast35: int
    designForecast35: int = 0  # this SKU's parent design's own 5-week forecast (compute_design(),
    # measurably more accurate than SKU-week — context only, NOT used for
    # DRR/reorder/production math below, which stays SKU-level deliberately
    # (redistributing a design total back to SKU grain tested worse)
    inventoryQty: int
    wipQty: int
    availableQty: int  # inventoryQty + wipQty
    # --- production policy: forecast through the actual replenishment lead time ---
    leadTimeDays: int = 0
    safetyStock: int = 0        # P95 reference safety stock (service-level diagnostic)
    forecastLeadTimeP50: int = 0
    forecastLeadTimeP80: int = 0
    reorderPoint: int = 0       # = P80 lead-time demand target
    totalSuggestedProduction: int  # P80 lead-time demand target
    calculatedProductionSuggestion: int  # max(0, target - availableQty)
    stockStatus: str  # "In Stock" | "Needs Production"
    historicalLast10d: int
    subCategory: str = ""  # SUB CATEGORY from the SKU master sheet (see design_attributes.sub_category_of)
    category: str = ""  # top-level CATEGORY from the SKU master sheet (see design_attributes.category_of)
    price: float = 0.0  # realized avg selling price (revenue/qty) over the last 90 days; 0 if no recent sales
    # --- velocity tier (back-compat; now mirrors currentTier) ---
    tier: str = ""
    tierSuggestedProduction: int = 0
    tierPolicy: str = ""  # = lifecycle stage policy label
    # --- product lifecycle intelligence ---
    launchTier: str = ""        # Launch_T0..T3 (first-20-day DRR percentile) / "Unknown"
    currentTier: str = ""       # Current_T0..T3 (trailing-30-day DRR percentile)
    lifecycleStage: str = ""    # Emerging/Growing/Stable/Declining/Dead/Reviving
    daysSinceLaunch: int = -1
    launchDate: str = ""        # ISO date (YYYY-MM-DD), "" if unknown
    launchDrr: float = 0.0      # units/day over first 20 days
    currentDrr: float = 0.0     # units/day over trailing 30 days
    growthRate: float = 0.0     # (currentDrr - launchDrr) / launchDrr
    healthScore: int = 0        # 0-100
    riskScore: int = 0          # 0-100 (higher = riskier)
    productionPriority: int = 0  # 0-100 (produce-first rank)
    suggestedProduction: int = 0  # stage-aware: max(0, stage target - availableQty)
    # --- predicted festival/sale spike (real calendar dates, e.g. "8-15 Aug") ---
    festivalEvent: str = ""        # "" if this design clears no festival window
    festivalEventStart: str = ""   # ISO date
    festivalEventEnd: str = ""     # ISO date
    festivalQty: int = 0           # forecast total for [festivalEventStart, festivalEventEnd]
    festivalUpliftPct: int = 0     # vs. this design's own non-festival-day daily-rate baseline


class HistoricalPoint(BaseModel):
    date: str  # Monday start of the week
    forecast: int  # what had been forecast for that past week (back-test)
    actual: int  # what actually sold that week
    variance: int  # actual - forecast
    partial: bool = False  # True for the current, still-in-progress week (actual will keep rising)


class ForecastPoint(BaseModel):
    date: str  # Monday start of the forecast week
    qty: int  # forecast units for the week
    event: str | None = None  # festival / sale season driving an uplift, if any


class WeeklyGridCell(BaseModel):
    """One week's numbers for one row of the weekly sales grid (see
    WeeklyGridResponse). ``actual`` is None for a future/forecast-only week
    (it hasn't happened yet) - the frontend renders that as "-"."""
    actual: int | None = None
    forecast: int = 0
    partial: bool = False  # the current, still-in-progress week
    # Frozen vs unfrozen (2026-10-14, user-requested): frozenForecast = running
    # and upcoming weeks (~3 months) as forecast at the start of the current
    # week, a completed week as forecast when it began (None if not recorded);
    # liveForecast = today's forecast for a running or upcoming week (None for
    # a completed week, which is not re-forecast). ``forecast`` stays what the
    # report shows: completed weeks locked at their end, others live.
    liveForecast: int | None = None
    frozenForecast: int | None = None


class WeeklyGridEvent(BaseModel):
    name: str
    category: str  # "festival" | "sale"
    start: str  # ISO date - the event's OWN real start date, not the week's
    end: str    # ISO date - the event's OWN real end date, not the week's


class WeeklyGridWeek(BaseModel):
    weekStart: str  # ISO Monday date - matches the key in each row's `cells`
    label: str       # "W1", "W2", ... position within its month
    eventCategory: str = ""  # "festival" | "sale" | "both" | "" - see festival_calendar.py (2026-09-24, user-requested)
    eventName: str = ""      # overlapping event name(s), joined with " + " if more than one; "" if none
    events: list[WeeklyGridEvent] = []  # per-event exact start/end dates (2026-09-24, user-requested: click a W1..W4 header to see them)


class WeeklyGridMonth(BaseModel):
    label: str  # e.g. "March 2025"
    weeks: list[WeeklyGridWeek]


class WeeklyGridRow(BaseModel):
    key: str  # Sub Category name, or Style/DESIGN_NO
    subCategory: str  # this row's Sub Category (== key when groupBy="subCategory")
    category: str = ""  # this row's top-level Category (see design_attributes.category_of)
    skuCount: int    # distinct SKUs (size/color variants) pooled into this row; one SKU spelled two ways ("-M" / "_M") or relisted ("-XL-A") counts once
    styleCount: int  # distinct STYLE/DESIGN_NO codes pooled into this row (== 1 for a "style" row)
    launchDate: str = ""      # ISO date of this row's earliest-launched SKU, "" if unknown/a Sub Category row
    daysSinceLaunch: int = -1  # days since that earliest launch, -1 if unknown
    cells: dict[str, WeeklyGridCell]  # weekStart (ISO) -> cell
    monthActualTotal: dict[str, int]     # month label -> summed actual
    monthForecastTotal: dict[str, int]   # month label -> summed forecast
    grandActualTotal: int
    grandForecastTotal: int
    futureForecastTotal: int   # sum of the forward-only forecast weeks (excludes historical backtested figures)
    availableQty: int          # summed inventory + WIP across this row's SKUs
    suggestedProduction: int   # max(0, futureForecastTotal - availableQty)
    # Frozen view (2026-11-26): the same, with each week's frozen forecast in
    # place of the latest one (weeks not frozen yet keep the latest).
    frozenFutureForecastTotal: int = 0
    frozenSuggestedProduction: int = 0  # max(0, frozenFutureForecastTotal - availableQty)
    festivalBoosted: bool = False  # true if the upcoming festival's weeks were raised above the base forecast


class WeeklyGridTotals(BaseModel):
    """Grand-total row (2026-09-14, user-requested) - same cell/month shape
    as a WeeklyGridRow, but summed across EVERY matching group (search/Sub
    Category filtered, but not paginated), not just the current page."""
    cells: dict[str, WeeklyGridCell]  # weekStart (ISO) -> cell, summed across every matching group
    monthActualTotal: dict[str, int]     # month label -> summed actual, every matching group
    monthForecastTotal: dict[str, int]   # month label -> summed forecast, every matching group
    frozenOn: str = ""     # date the active 3-month forecast freeze was taken ("" = none yet)
    frozenUntil: str = ""  # end of its window - the next freeze is taken then


class FestivalSubCategorySales(BaseModel):
    subCategory: str
    qty: int  # real actual units sold during the historical festival window
    upliftPct: int | None = None  # vs. an equal-length pre-event control period; None = no baseline to compare


class FestivalColorSales(BaseModel):
    color: str  # design's primary garment color (Top_Color in the SKU master sheet)
    qty: int  # real actual units sold during the historical festival window
    upliftPct: int | None = None  # vs. an equal-length pre-event control period; None = no baseline to compare


class UpcomingEventOutlook(BaseModel):
    """One upcoming event from the real festival/sale calendar
    (festival_calendar.py) - either a Festival or a Sale - plus the
    top-selling Sub Categories and Design colors during that SAME event's
    most recent past occurrence, from REAL actual sales (not a forecast)."""
    eventName: str
    eventStart: str  # ISO date, the UPCOMING occurrence
    eventEnd: str
    historicalYear: int | None  # year of the past occurrence used, None if no real data covers one
    historicalStart: str = ""
    historicalEnd: str = ""
    spikeLeadDays: int | None = None  # days before the historical occurrence real demand started rising
    topSubCategories: list[FestivalSubCategorySales]
    topColors: list[FestivalColorSales] = []


class UpcomingSaleItem(BaseModel):
    """One platform sale in the next 12 months (festival_calendar.upcoming_sales)."""
    name: str        # sale name without the platform tag, e.g. "Amazon Republic Day Sale"
    platform: str    # Amazon / Flipkart / Myntra / Meesho / Shopify
    start: str       # ISO date
    end: str         # ISO date
    days: int
    status: str = ""  # "estimated" = dates not announced yet (from past years); "" / "observed" / "confirmed ..." otherwise
    running: bool = False  # already on today


class FestivalOutlook(BaseModel):
    """The next upcoming Festival and the next upcoming Sale, from the real
    festival/sale calendar (festival_calendar.py) - shown as two distinct
    things rather than just whichever comes first chronologically
    (2026-09-12, user-requested). Powers the Weekly Sales Report's festival
    outlook card.
    Either can be None if none is found within the lookahead window (999
    days) - shouldn't normally happen since festival.py's windows repeat
    every year."""
    upcomingFestival: UpcomingEventOutlook | None
    upcomingSale: UpcomingEventOutlook | None
    # Every platform sale in the next 12 months, for the by-platform / by-month view (2026-12-29).
    upcomingSales: list[UpcomingSaleItem] = []
    # Every festival in the next 12 months (festival_calendar.upcoming_festivals); platform is ""
    upcomingFestivals: list[UpcomingSaleItem] = []
    # Wedding days + festival dates per month, next 12 months (Wedding_Days_2027.csv): [{"month": "2027-01", "days": 9, "festivals": 2}]
    weddingDays: list[dict] = []


class WeeklyGridResponse(BaseModel):
    """Forecasted + Actual sales pivoted by week/month, grouped by Sub
    Category or Style - powers the Weekly Sales Report page. ``months`` is
    the shared week/month axis every row's `cells` are keyed against; `rows`
    is one page (see `total`) of groups, sorted by combined actual+forecast
    volume descending."""
    groupBy: str  # "subCategory" | "style"
    total: int  # total distinct groups matching (before pagination)
    totalForecast: int  # sum of futureForecastTotal across EVERY matching group, not just this page
    totalActual: int    # sum of grandActualTotal across EVERY matching group, not just this page (GROSS: the
    # user's own explicit status allowlist, see data.py's _GROSS_SALE_STATUSES - 2026-09-15, includes returns/RTO)
    currentWeekForecast: int  # sum of the current (possibly still in-progress) week's forecast, ALL groups
    currentWeekActual: int    # sum of the current week's actual-so-far, ALL groups
    currentWeekLabel: str     # ISO week number of the current week, e.g. "W37"
    totalSuggestedProduction: int  # sum of suggestedProduction across EVERY matching group, not just this page
    totalFrozenForecast: int = 0             # Frozen view: sum of frozenFutureForecastTotal, every matching group
    totalFrozenSuggestedProduction: int = 0  # Frozen view: sum of frozenSuggestedProduction, every matching group
    subCategoryOptions: list[str]  # every distinct Sub Category in the current plan, for the filter dropdown
    categoryOptions: list[str] = []  # every distinct top-level Category in the current plan, for the filter dropdown
    categorySubCategoryMap: dict[str, list[str]] = {}  # category -> its own Sub Categories, for the cascading filter
    festivalOutlook: FestivalOutlook | None  # None if no source data is loaded yet
    months: list[WeeklyGridMonth]
    rows: list[WeeklyGridRow]
    weeklyTotals: WeeklyGridTotals  # grand-total row, every matching group (not just this page)


class CatalogStyleImage(BaseModel):
    """One Style's catalog image + externally-maintained forecast tier (from
    Cloud SQL's CatalogStyle.forecastStatus) - see api/catalog_style.py."""
    name: str  # Style/DESIGN_NO, e.g. "417-03"
    tier: str  # "T0".."T3"/"T11"/"T12" as found in the source, or "" if unclassified
    imageUrl: str  # public GCS URL: launchImage, else approvedImage (2026-12-04); "" if neither


class CatalogStyleTierGroup(BaseModel):
    tier: str  # tier label, or "Unclassified" for a null forecastStatus
    count: int
    styles: list[CatalogStyleImage]


class CatalogStyleTiersResponse(BaseModel):
    """Every active catalog Style, grouped by its forecastStatus tier and
    sorted in natural tier order (T0, T1, T2, T3, T11, T12, ..., Unclassified
    last) - powers the Style Tier Gallery page's tier buttons + image grid."""
    tiers: list[CatalogStyleTierGroup]


class TopRegion(BaseModel):
    """Top-selling state/city (matches dashboard's TopRegionRow); revenue +
    quantity for the last 10/30/90 days."""
    name: str
    revenue10: int
    revenue30: int
    revenue90: int
    units10: int
    units30: int
    units90: int


class TopWarehouse(BaseModel):
    """Top warehouse (matches dashboard's TopWarehouseRow); revenue +
    quantity for the last 10/30/90 days."""
    name: str
    revenue10: int
    revenue30: int
    revenue90: int
    units10: int
    units30: int
    units90: int


class ChannelSourceWeeklySeries(BaseModel):
    # Marketplace/site name (2026-09-16, user-requested: name the actual
    # platform, not the raw internal channel_name) - "Amazon", "Flipkart",
    # "Meesho", "Myntra", "Nykaa" for OMS rows, "MOKOSH"/"Color's Of Earth"
    # for WEBSITE rows. Several raw channel_name values (different legal
    # entities selling on the same platform, e.g. "DiEGO International -
    # Amazon FBA" and "Turritopsis - Amazon FBA") roll up into one row here.
    marketplace: str
    source: str   # "OMS" | "WEBSITE"
    totalQty: int  # summed across every week in the response's weekStarts
    cells: dict[str, int]  # weekStart (ISO) -> Gross qty, sparse (only weeks with any qty)


class ChannelSourceWeeklyResponse(BaseModel):
    """Per-marketplace week-wise Gross Sale for one Style, on the SAME
    calendar-day week axis as the Weekly Sales Report's own row cells (see
    data.py's _calendar_chunk_axis) - the inline expandable-row drill-down
    behind the Demand Forecasting page's per-Style rows (2026-09-16,
    user-requested: replace the month-level dialog with an inline dropdown,
    shown week-wise)."""
    style: str
    weekStarts: list[str]  # ISO dates, oldest to newest - same axis as WeeklyGridRow.cells keys
    series: list[ChannelSourceWeeklySeries]  # one per marketplace with any sales, sorted by totalQty descending


# --- /api/weekly-sales/skus/{style} (2026-11-02, user-requested: click a
# Style's "6 SKUs" to drill down into the numbers per SKU).
class StyleSkuRow(BaseModel):
    skuCode: str
    otherCodes: list[str] = []  # other spellings / relistings of the same SKU merged into this row, e.g. "474-03_M", "005-03-XL-A"
    size: str  # SKU code after the design number, e.g. "M", "XL"; "" if it doesn't follow that pattern
    sold30: int  # gross sale, last 30 days up to the data date
    sold90: int  # gross sale, last 90 days up to the data date
    sharePct: float  # this SKU's share of the Style's sale, used to split the Style's forecast
    forecast: int  # the Style's forecast (same horizon as the report) x sharePct
    inventoryQty: int
    wipQty: int
    availableQty: int  # inventoryQty + wipQty
    suggestedProduction: int  # max(0, forecast - availableQty)
    actual: dict[str, int] = {}  # report weekStart -> gross sale, completed and running weeks (Weekly Sales Report axis)
    forecastByMonth: dict[str, int] = {}  # "YYYY-MM" -> this SKU's share of the Style's month forecast


class StyleSkusResponse(BaseModel):
    style: str
    tier: str = ""  # the Style's current tier (catalog forecastStatus, e.g. "T3"); "" if not classified
    shareBasis: str  # which sale the shares come from, e.g. "last 90 days"
    forecast: int  # the Style row's own forecast (sum of the SKU forecasts)
    forecastByMonth: dict[str, int] = {}  # "YYYY-MM" -> the Style's forecast for that month (the report's month TOTAL), running month onward
    availableQty: int
    suggestedProduction: int  # the Style row's own: max(0, forecast - available)
    rows: list[StyleSkuRow]  # sorted by size order where known, else by sale


class TierSkusResponse(BaseModel):
    """/api/weekly-sales/skus?tier=T3 (2026-11-02, user-requested): every Style
    of one tier with its SKUs, plus the tier's totals."""
    tier: str
    styleCount: int
    skuCount: int
    forecast: int  # sum of the Styles' forecasts (same horizon as the report)
    forecastByMonth: dict[str, int] = {}  # "YYYY-MM" -> sum of the Styles' month forecasts
    availableQty: int
    suggestedProduction: int  # sum of the Styles' own suggestions
    styles: list[StyleSkusResponse]  # biggest forecast first


# --- /api/forecast/latest and /api/forecast/frozen (2026-10-31, user-requested:
# separate Latest / Frozen forecast endpoints with a simple, self-explaining JSON).
class ForecastWeek(BaseModel):
    weekStart: str = Field(description="First day of the report week (YYYY-MM-DD). The key used in every byWeek.")
    weekEnd: str = Field(description="Last day of the report week (YYYY-MM-DD).")
    month: str = Field(description="Month the week belongs to (YYYY-MM). The key used in every byMonth.")
    label: str = Field(description="Short name for display, e.g. 'Nov W2'. Weeks are 1-7, 8-15, 16-23 and 24-end of month.")
    status: str = Field(description="'running' (contains today), 'upcoming', or 'completed' (frozen only, with pastWeeks).")


class ForecastTableTotal(BaseModel):
    total: int = Field(description="Sum over every row and every week in this response.")
    byMonth: dict[str, int] = Field(description="Sum over every row, per month (YYYY-MM). Only the weeks in this response count.")
    byWeek: dict[str, int] = Field(description="Sum over every row, per week (weekStart).")


class ForecastTableRow(BaseModel):
    style: str | None = Field(default=None, description="Style (design number). Only when groupBy=style.")
    subCategory: str = Field(description="Sub Category of the row.")
    category: str = Field(description="Top-level Category of the row.")
    total: int = Field(description="This row's forecast over every week in this response.")
    byMonth: dict[str, int] = Field(description="This row's forecast per month (YYYY-MM).")
    byWeek: dict[str, int] = Field(description="This row's forecast per week (weekStart). A week with no value is left out.")


class ForecastTable(BaseModel):
    forecast: str = Field(description="'latest' or 'frozen'.")
    about: str = Field(description="One-line explanation of what these numbers are.")
    unit: str = Field(description="What the numbers count.")
    dataThrough: str = Field(description="Last day of sales data the forecast is based on (YYYY-MM-DD).")
    frozenOn: str | None = Field(default=None, description="Frozen only: the date the current weeks were frozen.")
    heldOn: str | None = Field(default=None, description="Latest only: the date it was last updated.")
    groupBy: str = Field(description="'style' or 'subCategory': what each row is.")
    weeks: list[ForecastWeek] = Field(description="The weeks in this response, oldest first.")
    total: ForecastTableTotal = Field(description="Totals over every row.")
    rowCount: int = Field(description="Number of rows.")
    rows: list[ForecastTableRow] = Field(description="One row per Style or Sub Category, largest total first.")


class DesignInfo(BaseModel):
    image: str = Field(description="Catalog image URL (approved image, else launch image); '' if none.")
    style: str = Field(description="Style (design number), e.g. '084-01'.")
    newLaunch: bool = Field(description="First sold within the last newLaunchDays days (never sold: launched within them).")
    launchDate: str = Field(description="Earliest ERP launch date of the style's SKUs (YYYY-MM-DD); '' if unknown.")
    subCategory: str = Field(description="Sub Category from the SKU master; '' if blank.")
    colour: str = Field(description="Top colour from the SKU master; '' if blank.")
    fabric: str = Field(description="Top fabric from the SKU master; '' if blank.")
    neck: str = Field(description="Neck style from the SKU master; '' if blank.")
    sleeve: str = Field(description="Sleeve type from the SKU master; '' if blank.")
    embroidery: str = Field(description="Top embroidery type from the SKU master; '' if none.")
    hasDupatta: bool = Field(description="The SKU master gives the style a dupatta (any dupatta field filled).")
    dupattaType: str = Field(description="Dupatta type, e.g. Dyed / Print; '' if no dupatta.")
    dupattaColour: str = Field(description="Dupatta colour; '' if no dupatta.")
    dupattaFabric: str = Field(description="Dupatta fabric; '' if no dupatta.")
    dupattaEmbroidery: str = Field(description="Dupatta embroidery type; '' if none.")


class DesignCatalogResponse(BaseModel):
    snapshot: str = Field(description="Last day of sales data (YYYY-MM-DD).")
    newLaunchDays: int = Field(description="Days that count as a new launch.")
    count: int = Field(description="Number of designs.")
    designs: list[DesignInfo] = Field(description="Every design in the SKU master, the catalog or the sales, by style.")
