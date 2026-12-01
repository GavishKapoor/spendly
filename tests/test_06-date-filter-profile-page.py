"""Tests for Step 6: the date-range filter on GET /profile.

Spec: .claude/specs/06-date-filter-profile-page.md

Every test runs against a temporary SQLite file. `database.db.DB_PATH` is
patched before `app` is imported, because importing it runs init_db() and
seed_db().
"""

import calendar
import inspect
import re
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from database import db, queries

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "templates" / "profile.html"
STYLESHEETS = (
    ROOT / "static" / "css" / "profile.css",
    ROOT / "static" / "css" / "style.css",
)

REVERSED_MESSAGE = "Start date must be before end date."
PRESET_LABELS = ["This Month", "Last 3 Months", "Last 6 Months", "All Time"]

EMAIL = "filter@example.com"
PASSWORD = "password123"

# (date, category, amount, description)
EXPENSES = [
    ("2025-02-28", "Transport", 70.00, "Before range"),
    ("2025-03-01", "Food", 100.00, "On start date"),
    ("2025-03-15", "Bills", 300.00, "Mid range"),
    ("2025-03-31", "Food", 50.50, "On end date"),
    ("2025-04-01", "Shopping", 1000.00, "After range"),
]

MARCH = {"date_from": "2025-03-01", "date_to": "2025-03-31"}

# What /profile shows for EXPENSES with no filter.
ALL_TIME_VIEW = {
    "stats": ["₹1,520.50", "5", "Shopping"],
    "transactions": [
        "After range",
        "On end date",
        "Mid range",
        "On start date",
        "Before range",
    ],
    "amounts": ["₹1,000.00", "₹50.50", "₹300.00", "₹100.00", "₹70.00"],
    "categories": [
        ("Shopping", "₹1,000.00"),
        ("Bills", "₹300.00"),
        ("Food", "₹150.50"),
        ("Transport", "₹70.00"),
    ],
}

# What /profile shows for EXPENSES filtered to March 2025.
MARCH_VIEW = {
    "stats": ["₹450.50", "3", "Bills"],
    "transactions": ["On end date", "Mid range", "On start date"],
    "amounts": ["₹50.50", "₹300.00", "₹100.00"],
    "categories": [("Bills", "₹300.00"), ("Food", "₹150.50")],
}

MALFORMED_VALUES = [
    "not-a-date",
    "",
    " ",
    "2025-13-01",
    "2025-02-30",
    "2025-00-10",
    "01-03-2025",
    "2025/03/01",
    "20250301",
    "2025-03-01T00:00:00",
    "2025-03-01' OR '1'='1",
    "'; DROP TABLE expenses; --",
    "<script>alert(1)</script>",
    "9" * 5000,
]


# ------------------------------------------------------------------ #
# Fixtures                                                            #
# ------------------------------------------------------------------ #

@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    db.init_db()
    db.seed_db()


@pytest.fixture
def app(temp_db, monkeypatch):
    # Import only after DB_PATH is patched (temp_db runs first).
    from app import app as flask_app

    monkeypatch.setitem(flask_app.config, "TESTING", True)
    return flask_app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def empty_id(temp_db):
    """A user with no expenses."""
    return db.create_user("Filter User", EMAIL, PASSWORD)


@pytest.fixture
def user_id(empty_id):
    """The same user, holding the fixed EXPENSES data set."""
    for day, category, amount, description in EXPENSES:
        _add_expense(empty_id, day, category, amount, description)
    return empty_id


@pytest.fixture
def auth_client(client, user_id):
    _sign_in(client)
    return client


@pytest.fixture
def empty_client(client, empty_id):
    _sign_in(client)
    return client


# ------------------------------------------------------------------ #
# Helpers                                                             #
# ------------------------------------------------------------------ #

def _add_expense(user_id, day, category="Food", amount=10.0,
                 description="Test expense"):
    with closing(db.get_db()) as conn:
        conn.execute(
            "INSERT INTO expenses (user_id, amount, category, date, description) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, amount, category, day, description),
        )
        conn.commit()


def _sign_in(client, email=EMAIL, password=PASSWORD):
    response = client.post("/login", data={"email": email, "password": password})
    assert response.status_code == 302, "Expected a successful sign-in redirect"


def _get_html(client, params=None):
    response = client.get("/profile", query_string=params or {})
    assert response.status_code == 200, f"Expected 200 for filter {params!r}"
    return response.get_data(as_text=True)


def _follow(client, href):
    response = client.get(href)
    assert response.status_code == 200, f"Expected 200 when following {href}"
    return response.get_data(as_text=True)


def _view(html):
    """Extract the data shown by the three filtered sections."""
    return {
        "stats": re.findall(r'class="profile-stat-value">([^<]*)<', html),
        "transactions": re.findall(
            r'<time datetime="[^"]+">[^<]*</time>\s*</td>\s*<td>([^<]*)</td>', html
        ),
        "amounts": re.findall(r'class="profile-amount">([^<]*)</td>', html),
        "categories": list(
            zip(
                re.findall(r'class="profile-category-name">([^<]*)<', html),
                re.findall(r'class="profile-category-total">([^<]*)<', html),
            )
        ),
    }


def _bar_values(html):
    return [
        int(value)
        for value in re.findall(
            r'<progress class="profile-category-bar" value="(\d+)"', html
        )
    ]


class _Page(HTMLParser):
    """Collect the links, forms and elements of a rendered page."""

    def __init__(self, html):
        super().__init__()
        self.elements = []
        self.links = []
        self.forms = []
        self._link = None
        self._form = None
        self._button = None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        element = {"tag": tag, "attrs": {k: v or "" for k, v in attrs}, "text": ""}
        self.elements.append(element)
        if tag == "a":
            self._link = element
            self.links.append(element)
        elif tag == "form":
            self._form = {"element": element, "children": []}
            self.forms.append(self._form)
            return
        elif tag == "button":
            self._button = element
        if self._form is not None:
            self._form["children"].append(element)

    def handle_endtag(self, tag):
        if tag == "a":
            self._link = None
        elif tag == "form":
            self._form = None
        elif tag == "button":
            self._button = None

    def handle_data(self, data):
        for element in (self._link, self._button):
            if element is not None:
                element["text"] += data


def _preset_links(html):
    """Return {label: link element} for the quick-select presets."""
    found = {}
    for link in _Page(html).links:
        label = " ".join(link["text"].split())
        if label in PRESET_LABELS:
            assert label not in found, f"Preset {label!r} appears more than once"
            found[label] = link
    assert list(found) == PRESET_LABELS, "Expected the four preset links in order"
    return found


def _preset_range(link):
    """Return (date_from, date_to) from a preset link's query string."""
    query = parse_qs(urlsplit(link["attrs"]["href"]).query)
    assert set(query) == {"date_from", "date_to"}, (
        f"Preset link needs date_from and date_to: {link['attrs']['href']}"
    )
    values = []
    for name in ("date_from", "date_to"):
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", query[name][0]), (
            f"{name} must be an ISO date, got {query[name][0]!r}"
        )
        values.append(date.fromisoformat(query[name][0]))
    return tuple(values)


def _filter_form(html):
    forms = [
        form
        for form in _Page(html).forms
        if {"date_from", "date_to"}
        <= {child["attrs"].get("name") for child in form["children"]}
    ]
    assert len(forms) == 1, "Expected one custom date range form"
    return forms[0]


def _date_input_values(html):
    return {
        child["attrs"]["name"]: child["attrs"].get("value", "")
        for child in _filter_form(html)["children"]
        if child["tag"] == "input"
        and child["attrs"].get("name") in ("date_from", "date_to")
    }


def _is_marked_active(element):
    attrs = element["attrs"]
    has_class = any(
        re.search(r"(^|[-_])active($|[-_])", token)
        for token in attrs.get("class", "").split()
    )
    return (
        has_class
        or attrs.get("aria-current", "false") != "false"
        or attrs.get("aria-pressed") == "true"
    )


def _active_presets(html):
    return [
        label
        for label, link in _preset_links(html).items()
        if _is_marked_active(link)
    ]


def _custom_range_is_active(html):
    form = _filter_form(html)
    return any(
        _is_marked_active(element)
        for element in [form["element"], *form["children"]]
    )


def _error_elements(html):
    return [
        element
        for element in _Page(html).elements
        if element["attrs"].get("role") == "alert"
        or "error" in element["attrs"].get("class", "")
    ]


def _database_snapshot():
    with closing(db.get_db()) as conn:
        return {
            "users": [
                tuple(row)
                for row in conn.execute("SELECT * FROM users ORDER BY id")
            ],
            "expenses": [
                tuple(row)
                for row in conn.execute("SELECT * FROM expenses ORDER BY id")
            ],
        }


# ------------------------------------------------------------------ #
# Query helpers: signatures                                           #
# ------------------------------------------------------------------ #

@pytest.mark.parametrize(
    "helper, expected",
    [
        ("get_summary_stats", ["user_id", "date_from", "date_to"]),
        ("get_recent_transactions", ["user_id", "limit", "date_from", "date_to"]),
        ("get_category_breakdown", ["user_id", "date_from", "date_to"]),
    ],
)
def test_query_helper_signature_has_optional_date_params(helper, expected):
    parameters = inspect.signature(getattr(queries, helper)).parameters

    assert list(parameters) == expected
    assert parameters["date_from"].default is None
    assert parameters["date_to"].default is None
    if "limit" in parameters:
        assert parameters["limit"].default == 10


# ------------------------------------------------------------------ #
# Query helpers: filtering                                            #
# ------------------------------------------------------------------ #

class TestSummaryStatsFilter:
    def test_range_includes_both_bounds_and_excludes_outside(self, user_id):
        stats = queries.get_summary_stats(user_id, **MARCH)

        assert stats["total_spent"] == pytest.approx(450.50)
        assert stats["transaction_count"] == 3
        assert stats["top_category"] == "Bills"

    def test_single_day_range_includes_that_day(self, user_id):
        stats = queries.get_summary_stats(
            user_id, date_from="2025-03-15", date_to="2025-03-15"
        )

        assert stats["total_spent"] == pytest.approx(300.0)
        assert stats["transaction_count"] == 1
        assert stats["top_category"] == "Bills"

    def test_empty_range_returns_zero_totals(self, user_id):
        stats = queries.get_summary_stats(
            user_id, date_from="2020-01-01", date_to="2020-12-31"
        )

        assert stats["total_spent"] == 0
        assert stats["transaction_count"] == 0
        assert stats["top_category"] not in db.CATEGORIES

    def test_filtered_stats_are_not_capped_by_the_recent_list_limit(self, empty_id):
        for day in range(1, 13):
            _add_expense(empty_id, f"2025-03-{day:02d}", amount=5.0)
        _add_expense(empty_id, "2025-04-01", amount=500.0)

        stats = queries.get_summary_stats(empty_id, **MARCH)

        assert stats["transaction_count"] == 12
        assert stats["total_spent"] == pytest.approx(60.0)


class TestRecentTransactionsFilter:
    def test_range_includes_both_bounds_newest_first(self, user_id):
        rows = queries.get_recent_transactions(user_id, **MARCH)

        assert [row["description"] for row in rows] == MARCH_VIEW["transactions"]

    def test_single_day_range_includes_that_day(self, user_id):
        rows = queries.get_recent_transactions(
            user_id, date_from="2025-03-01", date_to="2025-03-01"
        )

        assert [row["description"] for row in rows] == ["On start date"]

    def test_empty_range_returns_empty_list(self, user_id):
        rows = queries.get_recent_transactions(
            user_id, date_from="2020-01-01", date_to="2020-12-31"
        )

        assert rows == []

    def test_default_limit_keeps_the_ten_newest_in_range(self, empty_id):
        for day in (5, 12, 1, 9, 3, 11, 7, 2, 10, 4, 8, 6):
            _add_expense(empty_id, f"2025-03-{day:02d}")
        _add_expense(empty_id, "2025-04-01")

        rows = queries.get_recent_transactions(empty_id, **MARCH)

        assert [row["date"] for row in rows] == [
            f"2025-03-{day:02d}" for day in range(12, 2, -1)
        ]

    def test_custom_limit_applies_to_filtered_rows(self, user_id):
        rows = queries.get_recent_transactions(user_id, limit=2, **MARCH)

        assert [row["description"] for row in rows] == ["On end date", "Mid range"]

    def test_filter_is_applied_before_the_limit(self, empty_id):
        _add_expense(empty_id, "2025-03-10", description="Old but in range")
        for day in range(1, 13):
            _add_expense(empty_id, f"2025-05-{day:02d}")

        rows = queries.get_recent_transactions(empty_id, **MARCH)

        assert [row["description"] for row in rows] == ["Old but in range"]

    def test_same_day_rows_in_range_show_latest_insert_first(self, empty_id):
        _add_expense(empty_id, "2025-03-10", description="First")
        _add_expense(empty_id, "2025-03-10", description="Second")

        rows = queries.get_recent_transactions(empty_id, **MARCH)

        assert [row["description"] for row in rows] == ["Second", "First"]


class TestCategoryBreakdownFilter:
    def test_range_limits_categories_and_recalculates_percentages(self, user_id):
        breakdown = queries.get_category_breakdown(user_id, **MARCH)

        assert [item["name"] for item in breakdown] == ["Bills", "Food"]
        assert [item["amount"] for item in breakdown] == pytest.approx([300, 150.50])
        assert [item["pct"] for item in breakdown] == [67, 33]

    def test_filtered_percentages_still_sum_to_100(self, empty_id):
        for category in ("Food", "Transport", "Bills"):
            _add_expense(empty_id, "2025-03-10", category=category, amount=1.0)
        _add_expense(empty_id, "2025-04-10", category="Health", amount=500.0)

        breakdown = queries.get_category_breakdown(empty_id, **MARCH)

        assert sorted(item["pct"] for item in breakdown) == [33, 33, 34]

    def test_empty_range_returns_empty_list(self, user_id):
        breakdown = queries.get_category_breakdown(
            user_id, date_from="2020-01-01", date_to="2020-12-31"
        )

        assert breakdown == []


@pytest.mark.parametrize(
    "helper",
    ["get_summary_stats", "get_recent_transactions", "get_category_breakdown"],
)
@pytest.mark.parametrize(
    "bounds",
    [
        {"date_from": None, "date_to": None},
        {"date_from": "2025-03-01"},
        {"date_to": "2025-03-31"},
    ],
    ids=["both-none", "only-from", "only-to"],
)
def test_query_helper_without_both_bounds_is_unfiltered(user_id, helper, bounds):
    query = getattr(queries, helper)

    unfiltered = query(user_id)

    assert query(user_id, **bounds) == unfiltered


def test_query_helpers_without_dates_cover_every_expense(user_id):
    stats = queries.get_summary_stats(user_id)

    assert stats["total_spent"] == pytest.approx(1520.50)
    assert stats["transaction_count"] == 5
    assert len(queries.get_recent_transactions(user_id)) == 5
    assert len(queries.get_category_breakdown(user_id)) == 4


def test_query_helpers_exclude_other_users_inside_the_range(user_id):
    other_id = db.create_user("Other Person", "other@example.com", PASSWORD)
    _add_expense(other_id, "2025-03-15", category="Health", amount=9999.0,
                 description="Not yours")

    stats = queries.get_summary_stats(user_id, **MARCH)
    rows = queries.get_recent_transactions(user_id, **MARCH)
    breakdown = queries.get_category_breakdown(user_id, **MARCH)

    assert stats["total_spent"] == pytest.approx(450.50)
    assert "Not yours" not in [row["description"] for row in rows]
    assert "Health" not in [item["name"] for item in breakdown]


@pytest.mark.parametrize(
    "helper",
    ["get_summary_stats", "get_recent_transactions", "get_category_breakdown"],
)
def test_query_helper_binds_dates_as_parameters(user_id, monkeypatch, helper):
    statements = []

    class RecordingCursor(sqlite3.Cursor):
        def execute(self, sql, parameters=()):
            statements.append((sql, tuple(parameters)))
            return super().execute(sql, parameters)

    class RecordingConnection(sqlite3.Connection):
        def cursor(self, factory=RecordingCursor):
            return super().cursor(factory)

        def execute(self, sql, parameters=()):
            statements.append((sql, tuple(parameters)))
            return super().execute(sql, parameters)

    def recording_get_db():
        conn = sqlite3.connect(db.DB_PATH, factory=RecordingConnection)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    monkeypatch.setattr(db, "get_db", recording_get_db)
    monkeypatch.setattr(queries, "get_db", recording_get_db, raising=False)

    getattr(queries, helper)(user_id, **MARCH)

    expense_queries = [
        (sql, params) for sql, params in statements if "expenses" in sql.lower()
    ]
    assert expense_queries, "Expected the helper to query expenses via get_db()"
    for sql, params in expense_queries:
        assert re.search(r"date\s+BETWEEN\s+\?\s+AND\s+\?", sql, re.IGNORECASE)
        assert MARCH["date_from"] not in sql and MARCH["date_to"] not in sql
        assert MARCH["date_from"] in params and MARCH["date_to"] in params


# ------------------------------------------------------------------ #
# Route: auth guard and HTTP semantics                                #
# ------------------------------------------------------------------ #

@pytest.mark.parametrize(
    "params",
    [
        {},
        MARCH,
        {"date_from": "not-a-date", "date_to": "2025-03-31"},
        {"date_from": "2025-03-31", "date_to": "2025-03-01"},
    ],
    ids=["no-filter", "valid", "malformed", "reversed"],
)
def test_signed_out_filter_request_redirects_to_login(client, user_id, params):
    response = client.get("/profile", query_string=params)

    assert response.status_code == 302
    assert urlsplit(response.headers["Location"]).path == "/login"
    assert b"Mid range" not in response.data


def test_filter_request_for_deleted_user_redirects_to_login(client):
    with client.session_transaction() as session:
        session["user_id"] = 999999

    response = client.get("/profile", query_string=MARCH)

    assert response.status_code == 302
    assert urlsplit(response.headers["Location"]).path == "/login"


def test_filter_adds_no_new_profile_routes(app):
    rules = [rule for rule in app.url_map.iter_rules() if "profile" in rule.rule]

    assert [rule.rule for rule in rules] == ["/profile"]
    assert "GET" in rules[0].methods
    assert "POST" not in rules[0].methods


# ------------------------------------------------------------------ #
# Route: unfiltered and custom ranges                                 #
# ------------------------------------------------------------------ #

def test_profile_without_params_shows_all_expenses(auth_client):
    html = _get_html(auth_client)

    assert _view(html) == ALL_TIME_VIEW
    assert not _error_elements(html)


def test_profile_without_params_matches_step_5_for_the_seed_user(client):
    _sign_in(client, "demo@spendly.com", "demo123")

    view = _view(_get_html(client))

    assert view["stats"] == ["₹6,348.00", "8", "Shopping"]
    assert len(view["transactions"]) == 8
    assert len(view["categories"]) == 7


def test_custom_range_filters_all_three_sections(auth_client):
    html = _get_html(auth_client, MARCH)

    assert _view(html) == MARCH_VIEW
    assert _bar_values(html) == [67, 33]
    assert not _error_elements(html)


def test_single_day_range_is_valid_and_inclusive(auth_client):
    html = _get_html(
        auth_client, {"date_from": "2025-03-15", "date_to": "2025-03-15"}
    )

    assert _view(html) == {
        "stats": ["₹300.00", "1", "Bills"],
        "transactions": ["Mid range"],
        "amounts": ["₹300.00"],
        "categories": [("Bills", "₹300.00")],
    }
    assert _bar_values(html) == [100]
    assert REVERSED_MESSAGE not in html


def test_very_wide_range_shows_all_expenses(auth_client):
    html = _get_html(
        auth_client, {"date_from": "0001-01-01", "date_to": "9999-12-31"}
    )

    assert _view(html) == ALL_TIME_VIEW


@pytest.mark.parametrize(
    "params, expected",
    [
        (
            {"date_from": "2025-3-1", "date_to": "2025-3-31"},
            MARCH_VIEW["transactions"],
        ),
        ({"date_from": "2025-3-2", "date_to": "2025-03-15"}, ["Mid range"]),
    ],
)
def test_unpadded_dates_accepted_by_strptime_filter_correctly(
    auth_client, params, expected
):
    html = _get_html(auth_client, params)

    assert _view(html)["transactions"] == expected
    assert REVERSED_MESSAGE not in html


def test_filtered_page_lists_ten_newest_but_counts_all_in_range(empty_client,
                                                               empty_id):
    for day in range(1, 13):
        _add_expense(empty_id, f"2025-03-{day:02d}", amount=5.0,
                     description=f"March {day}")
    _add_expense(empty_id, "2025-04-01", amount=500.0, description="April")

    view = _view(_get_html(empty_client, MARCH))

    assert view["stats"][:2] == ["₹60.00", "12"]
    assert view["transactions"] == [f"March {day}" for day in range(12, 2, -1)]
    assert view["categories"] == [("Food", "₹60.00")]


def test_custom_range_excludes_other_users_expenses(auth_client):
    other_id = db.create_user("Other Person", "other@example.com", PASSWORD)
    _add_expense(other_id, "2025-03-15", category="Health", amount=9999.0,
                 description="Not yours")

    html = _get_html(auth_client, MARCH)

    assert _view(html) == MARCH_VIEW
    assert "Not yours" not in html


@pytest.mark.parametrize(
    "fixture_name, params",
    [
        ("auth_client", {"date_from": "2020-01-01", "date_to": "2020-12-31"}),
        ("empty_client", MARCH),
    ],
    ids=["no-expenses-in-range", "user-with-no-expenses"],
)
def test_empty_range_shows_zero_state(request, fixture_name, params):
    signed_in = request.getfixturevalue(fixture_name)

    html = _get_html(signed_in, params)
    view = _view(html)

    assert view["stats"][:2] == ["₹0.00", "0"]
    assert view["transactions"] == []
    assert view["amounts"] == []
    assert view["categories"] == []
    assert 'class="profile-row"' not in html


@pytest.mark.parametrize(
    "params",
    [{}, MARCH, {"date_from": "2025-04-01", "date_to": "2025-04-01"}],
    ids=["all-time", "march", "single-day"],
)
def test_every_amount_keeps_the_rupee_symbol(auth_client, params):
    view = _view(_get_html(auth_client, params))
    amounts = [
        view["stats"][0],
        *view["amounts"],
        *(total for _, total in view["categories"]),
    ]

    assert view["amounts"] and view["categories"]
    assert all(re.fullmatch(r"₹[\d,]+\.\d{2}", amount) for amount in amounts)


# ------------------------------------------------------------------ #
# Route: fallback and validation errors                               #
# ------------------------------------------------------------------ #

@pytest.mark.parametrize(
    "params",
    [{"date_from": "2025-03-01"}, {"date_to": "2025-03-31"}],
    ids=["only-from", "only-to"],
)
def test_single_param_falls_back_to_all_time(auth_client, params):
    html = _get_html(auth_client, params)

    assert _view(html) == ALL_TIME_VIEW
    assert _active_presets(html) == ["All Time"]
    assert not _error_elements(html)


@pytest.mark.parametrize("bad", MALFORMED_VALUES, ids=lambda v: repr(v[:30]))
@pytest.mark.parametrize("position", ["date_from", "date_to", "both"])
def test_malformed_date_silently_falls_back_to_all_time(auth_client, position, bad):
    params = dict(MARCH)
    for name in ("date_from", "date_to"):
        if position in (name, "both"):
            params[name] = bad

    html = _get_html(auth_client, params)

    assert _view(html) == ALL_TIME_VIEW
    assert _active_presets(html) == ["All Time"]
    assert REVERSED_MESSAGE not in html
    assert not _error_elements(html), "Malformed input must not show an error"
    assert "<script>alert(1)</script>" not in html


@pytest.mark.parametrize(
    "date_from, date_to",
    [
        ("2025-03-31", "2025-03-01"),
        ("2025-03-16", "2025-03-15"),
        ("2026-01-01", "2025-12-31"),
    ],
    ids=["month-apart", "one-day-apart", "across-years"],
)
def test_reversed_range_flashes_error_and_shows_all_time(
    auth_client, date_from, date_to
):
    html = _get_html(auth_client, {"date_from": date_from, "date_to": date_to})

    assert html.count(REVERSED_MESSAGE) == 1, "Expected the error shown once"
    assert _view(html) == ALL_TIME_VIEW
    assert _active_presets(html) == ["All Time"]
    assert not _custom_range_is_active(html)
    assert _date_input_values(html) == {"date_from": "", "date_to": ""}


def test_reversed_range_error_does_not_persist_to_next_request(auth_client):
    first = _get_html(
        auth_client, {"date_from": "2025-03-31", "date_to": "2025-03-01"}
    )
    second = _get_html(auth_client)

    assert REVERSED_MESSAGE in first
    assert REVERSED_MESSAGE not in second


# ------------------------------------------------------------------ #
# Database side effects                                               #
# ------------------------------------------------------------------ #

@pytest.mark.parametrize(
    "params",
    [
        MARCH,
        {"date_from": "2025-03-31", "date_to": "2025-03-01"},
        {"date_from": "'; DROP TABLE expenses; --", "date_to": "2025-03-31"},
        {
            "date_from": "2025-03-01",
            "date_to": "2025-03-31'; DELETE FROM expenses; --",
        },
    ],
    ids=["valid", "reversed", "drop-injection", "delete-injection"],
)
def test_filtering_leaves_the_database_unchanged(auth_client, params):
    before = _database_snapshot()

    _get_html(auth_client, params)

    assert _database_snapshot() == before


# ------------------------------------------------------------------ #
# Filter bar                                                          #
# ------------------------------------------------------------------ #

def test_filter_bar_appears_above_the_summary_stats(auth_client):
    html = _get_html(auth_client)
    first_stat = html.index('class="profile-stat-value"')

    for label in PRESET_LABELS:
        assert 0 <= html.find(label) < first_stat, f"{label} must precede stats"
    assert 0 <= html.find('name="date_from"') < first_stat
    assert 0 <= html.find('name="date_to"') < first_stat


def test_custom_range_form_has_date_inputs_and_apply_button(auth_client):
    form = _filter_form(_get_html(auth_client))
    attrs = form["element"]["attrs"]

    assert attrs.get("method", "get").lower() == "get"
    assert urlsplit(attrs.get("action", "")).path in ("", "/profile")
    for name in ("date_from", "date_to"):
        inputs = [
            child for child in form["children"]
            if child["attrs"].get("name") == name
        ]
        assert len(inputs) == 1
        assert inputs[0]["tag"] == "input"
        assert inputs[0]["attrs"].get("type") == "date"
    assert any(
        (
            child["tag"] == "button"
            and child["attrs"].get("type", "submit") == "submit"
            and child["text"].strip() == "Apply"
        )
        or (
            child["tag"] == "input"
            and child["attrs"].get("type") == "submit"
            and child["attrs"].get("value") == "Apply"
        )
        for child in form["children"]
    ), "Expected an Apply submit button"


def test_preset_links_all_point_to_the_profile_route(auth_client):
    links = _preset_links(_get_html(auth_client))

    assert all(
        urlsplit(link["attrs"]["href"]).path == "/profile" for link in links.values()
    )


@pytest.mark.parametrize("params", [{}, MARCH], ids=["unfiltered", "filtered"])
def test_all_time_link_has_no_query_params(auth_client, params):
    links = _preset_links(_get_html(auth_client, params))

    assert links["All Time"]["attrs"]["href"] == "/profile"


def test_this_month_link_covers_the_current_month(auth_client):
    before = date.today()
    links = _preset_links(_get_html(auth_client))
    after = date.today()

    start, end = _preset_range(links["This Month"])

    assert start in (before.replace(day=1), after.replace(day=1))
    month_end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
    assert before <= end <= month_end


@pytest.mark.parametrize(
    "label, shortest, longest",
    [("Last 3 Months", 88, 93), ("Last 6 Months", 179, 185)],
)
def test_rolling_preset_link_is_a_window_ending_today(
    auth_client, label, shortest, longest
):
    before = date.today()
    links = _preset_links(_get_html(auth_client))
    after = date.today()

    start, end = _preset_range(links[label])

    assert end in (before, after)
    # Bounds are in days, to allow for differing calendar month lengths.
    assert shortest <= (end - start).days <= longest


def test_this_month_preset_filters_all_three_sections(empty_client, empty_id):
    today = date.today()
    first = today.replace(day=1)
    next_first = (first + timedelta(days=32)).replace(day=1)
    rows = [
        (first, "Food", 1.0, "Month start"),
        (today, "Bills", 2.0, "Today"),
        (first - timedelta(days=1), "Shopping", 4.0, "Previous month"),
        (next_first, "Health", 8.0, "Next month"),
    ]
    for day, category, amount, description in rows:
        _add_expense(empty_id, day.isoformat(), category, amount, description)
    links = _preset_links(_get_html(empty_client))

    view = _view(_follow(empty_client, links["This Month"]["attrs"]["href"]))

    assert view["stats"] == ["₹3.00", "2", "Bills"]
    assert sorted(view["transactions"]) == ["Month start", "Today"]
    assert view["categories"] == [("Bills", "₹2.00"), ("Food", "₹1.00")]


@pytest.mark.parametrize(
    "label, inside_days, outside_days",
    [("Last 3 Months", 80, 100), ("Last 6 Months", 170, 195)],
)
def test_rolling_preset_filters_all_three_sections(
    empty_client, empty_id, label, inside_days, outside_days
):
    links = _preset_links(_get_html(empty_client))
    start, end = _preset_range(links[label])
    # Amounts are powers of two, so the total identifies the included rows.
    rows = [
        (end, "Food", 1.0, "Window end"),
        (start, "Bills", 2.0, "Window start"),
        (end - timedelta(days=inside_days), "Health", 4.0, "Inside window"),
        (start - timedelta(days=1), "Shopping", 8.0, "Day before window"),
        (end - timedelta(days=outside_days), "Transport", 16.0, "Long before"),
        (end + timedelta(days=1), "Other", 32.0, "Tomorrow"),
    ]
    for day, category, amount, description in rows:
        _add_expense(empty_id, day.isoformat(), category, amount, description)

    view = _view(_follow(empty_client, links[label]["attrs"]["href"]))

    assert view["stats"] == ["₹7.00", "3", "Health"]
    assert view["transactions"] == ["Window end", "Inside window", "Window start"]
    assert view["categories"] == [
        ("Health", "₹4.00"),
        ("Bills", "₹2.00"),
        ("Food", "₹1.00"),
    ]


def test_all_time_link_removes_an_active_filter(auth_client):
    filtered = _get_html(auth_client, MARCH)
    assert _view(filtered) == MARCH_VIEW

    href = _preset_links(filtered)["All Time"]["attrs"]["href"]
    html = _follow(auth_client, href)

    assert _view(html) == ALL_TIME_VIEW
    assert _active_presets(html) == ["All Time"]


# ------------------------------------------------------------------ #
# Active state                                                        #
# ------------------------------------------------------------------ #

def test_all_time_is_active_without_a_filter(auth_client):
    html = _get_html(auth_client)

    assert _active_presets(html) == ["All Time"]
    assert not _custom_range_is_active(html)


@pytest.mark.parametrize("label", PRESET_LABELS)
def test_only_the_chosen_preset_is_active(auth_client, label):
    links = _preset_links(_get_html(auth_client))

    html = _follow(auth_client, links[label]["attrs"]["href"])

    assert _active_presets(html) == [label]


def test_custom_range_is_highlighted_instead_of_a_preset(auth_client):
    html = _get_html(auth_client, MARCH)

    assert _active_presets(html) == []
    assert _custom_range_is_active(html)


def test_custom_range_values_are_shown_in_the_date_inputs(auth_client):
    html = _get_html(auth_client, MARCH)

    assert _date_input_values(html) == MARCH


def test_active_preset_state_has_a_stylesheet_rule(auth_client):
    links = _preset_links(_get_html(auth_client))
    active = links["All Time"]["attrs"]
    inactive = links["This Month"]["attrs"]
    css = "\n".join(path.read_text(encoding="utf-8") for path in STYLESHEETS)

    extra_classes = set(active.get("class", "").split()) - set(
        inactive.get("class", "").split()
    )
    selectors = [rf"\.{re.escape(name)}(?![\w-])" for name in extra_classes]
    selectors += [
        rf"\[{name}\b"
        for name in ("aria-current", "aria-pressed")
        if name in active
    ]

    assert any(re.search(selector, css) for selector in selectors), (
        "The active preset must be visually distinct in CSS"
    )


# ------------------------------------------------------------------ #
# Template and stylesheet rules                                       #
# ------------------------------------------------------------------ #

def test_profile_template_builds_filter_urls_with_url_for():
    source = TEMPLATE.read_text(encoding="utf-8")

    assert not re.search(r"""(href|action)\s*=\s*["']/profile""", source)
    assert re.search(r"""url_for\(\s*["']profile["']""", source)


def test_profile_template_extends_base_and_has_no_inline_styles():
    source = TEMPLATE.read_text(encoding="utf-8")

    assert re.search(r"""{%\s*extends\s+["']base\.html["']\s*%}""", source)
    assert "style=" not in source
    assert "<style" not in source


def test_profile_stylesheet_has_no_hex_colours():
    source = STYLESHEETS[0].read_text(encoding="utf-8")

    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", source)
