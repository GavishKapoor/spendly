"""Tests for Step 7: Add Expense (GET/POST /expenses/add).

Spec: .claude/specs/07-add-expense.md

Every test runs against a temporary SQLite file. `database.db.DB_PATH` is
patched before `app` is imported, because importing it runs init_db() and
seed_db().
"""

import re
import sqlite3
from contextlib import closing
from datetime import date
from urllib.parse import urlsplit

import pytest

from database import db
from database.db import CATEGORIES

EMAIL = "adder@example.com"
PASSWORD = "password123"

CATEGORIES = list(CATEGORIES)

VALID = {
    "amount": "50.0",
    "category": "Food",
    "date": "2026-03-20",
    "description": "Lunch",
}

# The flashed error message is the only element with this class on the page.
ERROR_PATTERN = re.compile(r'class="auth-error"')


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
    from app import app as flask_app

    monkeypatch.setitem(flask_app.config, "TESTING", True)
    return flask_app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def user_id(temp_db):
    return db.create_user("Adder", EMAIL, PASSWORD)


@pytest.fixture
def other_user_id(temp_db):
    return db.create_user("Other", "other@example.com", PASSWORD)


@pytest.fixture
def auth_client(client, user_id):
    response = client.post("/login", data={"email": EMAIL, "password": PASSWORD})
    assert response.status_code == 302, "Expected a successful sign-in redirect"
    return client


# ------------------------------------------------------------------ #
# Helpers                                                             #
# ------------------------------------------------------------------ #

def _rows(user_id=None):
    with closing(db.get_db()) as conn:
        if user_id is None:
            return conn.execute("SELECT * FROM expenses").fetchall()
        return conn.execute(
            "SELECT * FROM expenses WHERE user_id = ?", (user_id,)
        ).fetchall()


def _count():
    return len(_rows())


def _post(client, **overrides):
    data = dict(VALID)
    data.update(overrides)
    data = {k: v for k, v in data.items() if v is not None}
    return client.post("/expenses/add", data=data)


def _path(response):
    return urlsplit(response.headers["Location"]).path


# ------------------------------------------------------------------ #
# insert_expense unit tests                                           #
# ------------------------------------------------------------------ #

class TestInsertExpense:
    def test_insert_expense_valid_values_inserts_row(self, user_id):
        before = _count()
        db.insert_expense(user_id, 50.0, "Food", "2026-03-20", "Lunch")
        rows = _rows(user_id)
        assert _count() == before + 1, "Expected exactly one new row"
        assert len(rows) == 1
        row = rows[0]
        assert row["amount"] == 50.0
        assert row["category"] == "Food"
        assert row["date"] == "2026-03-20"
        assert row["description"] == "Lunch"

    def test_insert_expense_none_description_stores_null(self, user_id):
        db.insert_expense(user_id, 12.5, "Bills", "2026-03-21", None)
        rows = _rows(user_id)
        assert len(rows) == 1
        assert rows[0]["description"] is None, "Expected NULL description"

    def test_insert_expense_unknown_user_violates_foreign_key(self, temp_db):
        before = _count()  # seed_db() already inserted demo expenses
        with pytest.raises(sqlite3.IntegrityError):
            db.insert_expense(999999, 5.0, "Food", "2026-03-20", "x")
        assert _count() == before

    def test_insert_expense_sql_injection_in_description_is_stored_literally(
            self, user_id):
        evil = "'); DROP TABLE expenses; --"
        db.insert_expense(user_id, 5.0, "Food", "2026-03-20", evil)
        rows = _rows(user_id)
        assert len(rows) == 1
        assert rows[0]["description"] == evil


# ------------------------------------------------------------------ #
# GET /expenses/add                                                   #
# ------------------------------------------------------------------ #

class TestGetAddExpense:
    def test_get_unauthenticated_redirects_to_login(self, client):
        response = client.get("/expenses/add")
        assert response.status_code == 302
        assert _path(response) == "/login"

    def test_get_authenticated_returns_200(self, auth_client):
        assert auth_client.get("/expenses/add").status_code == 200

    def test_get_authenticated_contains_post_form_to_add_route(self, auth_client):
        html = auth_client.get("/expenses/add").get_data(as_text=True)
        form = re.search(r"<form\b[^>]*>", html, re.IGNORECASE)
        assert form, "Expected a <form> tag"
        tag = form.group(0)
        assert re.search(r'method=["\']post["\']', tag, re.IGNORECASE), tag
        assert 'action="/expenses/add"' in tag, tag

    def test_get_authenticated_select_has_all_seven_categories(self, auth_client):
        html = auth_client.get("/expenses/add").get_data(as_text=True)
        select = re.search(
            r'<select\b[^>]*name=["\']category["\'][^>]*>(.*?)</select>',
            html, re.IGNORECASE | re.DOTALL,
        )
        assert select, "Expected a category <select>"
        # Ignore the disabled placeholder option (it has no value).
        options = re.findall(
            r'<option\b(?![^>]*\bdisabled\b)[^>]*>\s*([^<]*?)\s*</option>',
            select.group(1), re.IGNORECASE)
        assert options == CATEGORIES, f"Unexpected options: {options}"

    @pytest.mark.parametrize("field", ["amount", "date", "description"])
    def test_get_authenticated_has_input_for_field(self, auth_client, field):
        html = auth_client.get("/expenses/add").get_data(as_text=True)
        assert re.search(rf'<input\b[^>]*name=["\']{field}["\']', html,
                         re.IGNORECASE), f"Expected an input named {field}"

    def test_get_authenticated_date_input_defaults_to_today(self, auth_client):
        html = auth_client.get("/expenses/add").get_data(as_text=True)
        assert date.today().isoformat() in html, "Expected today's date prefilled"

    def test_get_authenticated_has_cancel_link_to_profile(self, auth_client):
        html = auth_client.get("/expenses/add").get_data(as_text=True)
        assert 'href="/profile"' in html

    def test_get_authenticated_navbar_shows_add_expense_link(self, auth_client):
        html = auth_client.get("/expenses/add").get_data(as_text=True)
        assert 'href="/expenses/add"' in html

    def test_get_unauthenticated_landing_has_no_add_expense_link(self, client):
        html = client.get("/").get_data(as_text=True)
        assert 'href="/expenses/add"' not in html


# ------------------------------------------------------------------ #
# POST /expenses/add: auth                                            #
# ------------------------------------------------------------------ #

class TestPostAuth:
    def test_post_unauthenticated_redirects_to_login(self, client, user_id):
        response = _post(client)
        assert response.status_code == 302
        assert _path(response) == "/login"

    def test_post_unauthenticated_inserts_nothing(self, client, user_id):
        before = _count()
        _post(client)
        assert _count() == before, "Unauthenticated POST must not insert"


# ------------------------------------------------------------------ #
# POST /expenses/add: success                                         #
# ------------------------------------------------------------------ #

class TestPostSuccess:
    def test_post_valid_redirects_to_profile(self, auth_client):
        response = _post(auth_client)
        assert response.status_code == 302
        assert _path(response) == "/profile"

    def test_post_valid_inserts_row_for_signed_in_user(self, auth_client, user_id):
        _post(auth_client)
        rows = _rows(user_id)
        assert len(rows) == 1
        row = rows[0]
        assert row["amount"] == 50.0
        assert row["category"] == "Food"
        assert row["date"] == "2026-03-20"
        assert row["description"] == "Lunch"

    def test_post_valid_flashes_success_message_on_profile(self, auth_client):
        response = auth_client.post("/expenses/add", data=VALID,
                                    follow_redirects=True)
        assert response.status_code == 200
        assert "Expense added." in response.get_data(as_text=True)

    def test_post_valid_expense_appears_in_profile_transactions(self, auth_client):
        response = _post(auth_client, description="Unique lunch marker")
        assert response.status_code == 302
        html = auth_client.get("/profile").get_data(as_text=True)
        assert "Unique lunch marker" in html

    @pytest.mark.parametrize("category", CATEGORIES)
    def test_post_each_valid_category_is_accepted(self, auth_client, user_id,
                                                  category):
        response = _post(auth_client, category=category)
        assert response.status_code == 302
        assert _rows(user_id)[0]["category"] == category

    @pytest.mark.parametrize("description", [None, "", "   "])
    def test_post_blank_description_stores_null(self, auth_client, user_id,
                                                description):
        response = _post(auth_client, description=description)
        assert response.status_code == 302
        assert _path(response) == "/profile"
        rows = _rows(user_id)
        assert len(rows) == 1
        assert rows[0]["description"] is None

    def test_post_description_is_stripped(self, auth_client, user_id):
        _post(auth_client, description="  padded  ")
        assert _rows(user_id)[0]["description"] == "padded"

    def test_post_description_of_exactly_200_chars_is_accepted(
            self, auth_client, user_id):
        response = _post(auth_client, description="a" * 200)
        assert response.status_code == 302
        assert _rows(user_id)[0]["description"] == "a" * 200

    @pytest.mark.parametrize("raw, expected", [
        ("12.346", 12.35),
        ("12.344", 12.34),
        ("100", 100.0),
        ("0.01", 0.01),
    ])
    def test_post_amount_is_rounded_to_two_decimals(self, auth_client, user_id,
                                                    raw, expected):
        response = _post(auth_client, amount=raw)
        assert response.status_code == 302
        assert _rows(user_id)[0]["amount"] == pytest.approx(expected, abs=1e-9)

    def test_post_leap_day_date_is_accepted(self, auth_client, user_id):
        response = _post(auth_client, date="2028-02-29")
        assert response.status_code == 302
        assert _rows(user_id)[0]["date"] == "2028-02-29"

    def test_post_tampered_user_id_field_is_ignored(self, auth_client, user_id,
                                                    other_user_id):
        response = auth_client.post(
            "/expenses/add", data=dict(VALID, user_id=str(other_user_id)))
        assert response.status_code == 302
        assert len(_rows(user_id)) == 1, "Expense must belong to signed-in user"
        assert _rows(other_user_id) == [], "Tampered user_id must be ignored"


# ------------------------------------------------------------------ #
# POST /expenses/add: validation errors                               #
# ------------------------------------------------------------------ #

INVALID_AMOUNTS = [
    None,        # missing
    "",
    "   ",
    "0",
    "0.00",
    "0.004",     # rounds to 0
    "-5",
    "-0.01",
    "abc",
    "12abc",
    "nan",
    "NaN",
    "inf",
    "-inf",
    "Infinity",
]

INVALID_DATES = [
    None,
    "",
    "not-a-date",
    "2026-02-30",
    "2026-13-01",
    "2026-00-10",
    "2027-02-29",   # not a leap year
    "20-03-2026",
    "2026/03/20",
    "'; DROP TABLE expenses; --",
]

INVALID_CATEGORIES = [
    None,
    "",
    "Groceries",
    "food",
    "FOOD",
    "'; DROP TABLE expenses; --",
    "<script>alert(1)</script>",
]


class TestPostValidation:
    @pytest.mark.parametrize("amount", INVALID_AMOUNTS)
    def test_post_invalid_amount_rerenders_with_error(self, auth_client, amount):
        before = _count()
        response = _post(auth_client, amount=amount)
        assert response.status_code == 200, f"amount={amount!r}"
        html = response.get_data(as_text=True)
        assert "<form" in html, "Expected the form to be re-rendered"
        assert ERROR_PATTERN.search(html), f"Expected an error for {amount!r}"
        assert _count() == before, f"amount={amount!r} must not insert"

    @pytest.mark.parametrize("category", INVALID_CATEGORIES)
    def test_post_invalid_category_rerenders_with_error(self, auth_client,
                                                        category):
        before = _count()
        response = _post(auth_client, category=category)
        assert response.status_code == 200, f"category={category!r}"
        html = response.get_data(as_text=True)
        assert "<form" in html
        assert ERROR_PATTERN.search(html), f"Expected an error for {category!r}"
        assert _count() == before

    @pytest.mark.parametrize("day", INVALID_DATES)
    def test_post_invalid_date_rerenders_with_error(self, auth_client, day):
        before = _count()
        response = _post(auth_client, date=day)
        assert response.status_code == 200, f"date={day!r}"
        html = response.get_data(as_text=True)
        assert "<form" in html
        assert ERROR_PATTERN.search(html), f"Expected an error for {day!r}"
        assert _count() == before

    def test_post_description_over_200_chars_rerenders_with_error(
            self, auth_client):
        before = _count()
        response = _post(auth_client, description="a" * 201)
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert ERROR_PATTERN.search(html), "Expected a too-long error"
        assert _count() == before

    def test_post_empty_form_rerenders_with_error_and_inserts_nothing(
            self, auth_client):
        before = _count()
        response = auth_client.post("/expenses/add", data={})
        assert response.status_code == 200
        assert ERROR_PATTERN.search(response.get_data(as_text=True))
        assert _count() == before


# ------------------------------------------------------------------ #
# POST /expenses/add: values retained on error                        #
# ------------------------------------------------------------------ #

class TestValuesRetained:
    def test_post_error_retains_entered_values(self, auth_client):
        response = _post(auth_client, amount="0", category="Transport",
                         date="2026-04-05", description="Retained note")
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert "2026-04-05" in html, "Expected date retained"
        assert "Retained note" in html, "Expected description retained"
        selected = re.search(
            r'<option\b[^>]*value=["\']Transport["\'][^>]*selected|'
            r'<option\b[^>]*selected[^>]*value=["\']Transport["\']',
            html, re.IGNORECASE)
        assert selected, "Expected Transport to remain selected"

    def test_post_non_numeric_amount_does_not_crash_and_retains_description(
            self, auth_client):
        response = _post(auth_client, amount="abc")
        html = response.get_data(as_text=True)
        # type=number inputs in browsers never send "abc", but if sent the
        # form must not crash; the description at least must be retained.
        assert response.status_code == 200
        assert "Lunch" in html

    def test_post_error_escapes_html_in_retained_description(self, auth_client):
        response = _post(auth_client, amount="0",
                         description="<script>alert(1)</script>")
        html = response.get_data(as_text=True)
        assert "<script>alert(1)</script>" not in html, "Description not escaped"
