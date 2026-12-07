import re
from contextlib import closing

import pytest

from database import db
from database.queries import (
    get_category_breakdown,
    get_recent_transactions,
    get_summary_stats,
    get_user_by_id,
)

NO_STATS = {"total_spent": 0, "transaction_count": 0, "top_category": "—"}

# The seeded expenses, newest first.
SEED_DESCRIPTIONS = [
    "Stationery",
    "Dinner with friends",
    "New shoes",
    "Movie tickets",
    "Pharmacy",
    "Electricity bill",
    "Metro card recharge",
    "Groceries",
]


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    db.init_db()
    db.seed_db()


@pytest.fixture
def demo_id(temp_db):
    return db.get_user_by_email("demo@spendly.com")["id"]


@pytest.fixture
def empty_id(temp_db):
    return db.create_user("No Spend", "none@example.com", "password123")


@pytest.fixture
def client(temp_db, monkeypatch):
    # Import only after patching: importing app runs init_db() and seed_db().
    from app import app

    monkeypatch.setitem(app.config, "TESTING", True)
    return app.test_client()


def _add_expense(user_id, amount=10.0, category="Food", day="2026-01-15",
                 description="Test expense"):
    with closing(db.get_db()) as conn:
        conn.execute(
            "INSERT INTO expenses (user_id, amount, category, date, description) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, amount, category, day, description),
        )
        conn.commit()


def _sign_in(client, email="demo@spendly.com", password="demo123"):
    response = client.post("/login", data={"email": email, "password": password})
    assert response.status_code == 302


# ------------------------------------------------------------------ #
# get_user_by_id                                                      #
# ------------------------------------------------------------------ #

def test_user_by_id_returns_profile_fields_only(demo_id):
    with closing(db.get_db()) as conn:
        conn.execute(
            "UPDATE users SET created_at = ? WHERE id = ?",
            ("2026-01-15 10:00:00", demo_id),
        )
        conn.commit()

    assert get_user_by_id(demo_id) == {
        "name": "Demo User",
        "email": "demo@spendly.com",
        "member_since": "January 2026",
    }


def test_user_by_id_unknown_id(temp_db):
    assert get_user_by_id(999999) is None


# ------------------------------------------------------------------ #
# get_summary_stats                                                   #
# ------------------------------------------------------------------ #

def test_summary_stats_for_seed_user(demo_id):
    stats = get_summary_stats(demo_id)

    assert stats["total_spent"] == pytest.approx(6348.00)
    assert stats["transaction_count"] == 8
    assert stats["top_category"] == "Shopping"


def test_summary_stats_without_expenses(empty_id):
    assert get_summary_stats(empty_id) == NO_STATS


def test_summary_stats_cover_more_than_the_recent_list(empty_id):
    for _ in range(12):
        _add_expense(empty_id, amount=5.0)

    stats = get_summary_stats(empty_id)

    assert stats["transaction_count"] == 12
    assert stats["total_spent"] == pytest.approx(60.0)


def test_tied_top_category_matches_the_breakdown(empty_id):
    _add_expense(empty_id, amount=50.0, category="Food")
    _add_expense(empty_id, amount=50.0, category="Bills")

    assert get_summary_stats(empty_id)["top_category"] == "Bills"
    assert get_category_breakdown(empty_id)[0]["name"] == "Bills"


# ------------------------------------------------------------------ #
# get_recent_transactions                                             #
# ------------------------------------------------------------------ #

def test_transactions_for_seed_user_are_newest_first(demo_id):
    transactions = get_recent_transactions(demo_id)

    assert [t["description"] for t in transactions] == SEED_DESCRIPTIONS
    assert all(
        set(t) == {"id", "date", "description", "category", "amount"}
        for t in transactions
    )
    dates = [t["date"] for t in transactions]
    assert dates == sorted(dates, reverse=True)


def test_transactions_without_expenses(empty_id):
    assert get_recent_transactions(empty_id) == []


def test_transactions_are_limited_to_the_newest(empty_id):
    for day in (5, 12, 1, 9, 3, 11, 7, 2, 10, 4, 8, 6):
        _add_expense(empty_id, day=f"2026-01-{day:02d}")

    dates = [t["date"] for t in get_recent_transactions(empty_id)]

    assert dates == [f"2026-01-{day:02d}" for day in range(12, 2, -1)]
    assert len(get_recent_transactions(empty_id, limit=3)) == 3


def test_same_day_transactions_show_latest_insert_first(empty_id):
    _add_expense(empty_id, description="First")
    _add_expense(empty_id, description="Second")

    transactions = get_recent_transactions(empty_id)

    assert [t["description"] for t in transactions] == ["Second", "First"]


def test_missing_description_becomes_empty_text(empty_id):
    _add_expense(empty_id, description=None)

    assert get_recent_transactions(empty_id)[0]["description"] == ""


# ------------------------------------------------------------------ #
# get_category_breakdown                                              #
# ------------------------------------------------------------------ #

def test_breakdown_for_seed_user(demo_id):
    breakdown = get_category_breakdown(demo_id)

    assert [(c["name"], c["pct"]) for c in breakdown] == [
        ("Shopping", 37),
        ("Bills", 30),
        ("Food", 11),
        ("Health", 10),
        ("Entertainment", 8),
        ("Other", 2),
        ("Transport", 2),
    ]
    assert [c["amount"] for c in breakdown] == pytest.approx(
        [2300, 1899, 730, 650, 499, 150, 120]
    )
    assert all(type(c["pct"]) is int for c in breakdown)


def test_breakdown_without_expenses(empty_id):
    assert get_category_breakdown(empty_id) == []


@pytest.mark.parametrize(
    "amounts, expected",
    [
        ((1, 1, 1), [34, 33, 33]),  # rounds to 99: largest gains 1
        ((1, 1, 1, 1, 1, 1), [15, 17, 17, 17, 17, 17]),  # 102: largest loses 2
    ],
)
def test_breakdown_percentages_sum_to_100(empty_id, amounts, expected):
    for amount, category in zip(amounts, db.CATEGORIES):
        _add_expense(empty_id, amount=amount, category=category)

    percentages = [c["pct"] for c in get_category_breakdown(empty_id)]

    assert percentages == expected
    assert sum(percentages) == 100


def test_other_users_expenses_are_excluded(demo_id, empty_id):
    _add_expense(empty_id, amount=99999.0, category="Health",
                 description="Not yours")

    assert get_summary_stats(demo_id)["total_spent"] == pytest.approx(6348.00)
    assert "Not yours" not in [
        t["description"] for t in get_recent_transactions(demo_id)
    ]
    assert get_category_breakdown(demo_id)[0]["name"] == "Shopping"
    assert get_summary_stats(empty_id)["transaction_count"] == 1


# ------------------------------------------------------------------ #
# GET /profile                                                        #
# ------------------------------------------------------------------ #

def test_profile_signed_out_redirects_to_login(client):
    response = client.get("/profile")

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_profile_shows_seed_user_data(client):
    _sign_in(client)

    response = client.get("/profile")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert re.search(r'class="profile-name">Demo User<', html)
    assert re.search(r'class="profile-email">demo@spendly\.com<', html)
    assert re.findall(r'class="profile-stat-value">([^<]*)<', html) == [
        "₹6,348.00", "8", "Shopping"
    ]
    assert re.findall(
        r'<time datetime="[^"]+">[^<]*</time>\s*</td>\s*<td>([^<]*)</td>', html
    ) == SEED_DESCRIPTIONS
    assert re.findall(r'class="profile-category-name">([^<]*)<', html) == [
        "Shopping", "Bills", "Food", "Health", "Entertainment", "Other",
        "Transport",
    ]


def test_profile_for_new_user_is_empty(client, empty_id):
    _sign_in(client, "none@example.com", "password123")

    response = client.get("/profile")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert re.search(r'class="profile-avatar"[^>]*>NS<', html)
    assert re.findall(r'class="profile-stat-value">([^<]*)<', html) == [
        "₹0.00", "0", "—"
    ]
    assert 'class="profile-row"' not in html
    assert 'class="profile-category-name"' not in html
    assert "Demo User" not in html


def test_profile_clears_session_for_a_deleted_user(client):
    with client.session_transaction() as session:
        session["user_id"] = 999999

    response = client.get("/profile", follow_redirects=True)

    assert response.status_code == 200
    assert response.request.path == "/login"
    with client.session_transaction() as session:
        assert "user_id" not in session
