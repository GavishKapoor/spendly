"""Tests for Step 8: Edit Expense (GET/POST /expenses/<id>/edit).

Spec: .claude/specs/08-edit-expense.md

Every test runs against a temporary SQLite file. `database.db.DB_PATH` is
patched before `app` is imported, because importing it runs init_db() and
seed_db().
"""

import re
from contextlib import closing
from html.parser import HTMLParser
from urllib.parse import urlsplit

import pytest

from database import db, queries

EMAIL = "editor@example.com"
OTHER_EMAIL = "other@example.com"
PASSWORD = "password123"

# A fixed past timestamp, so that a rewritten created_at cannot go unnoticed
# by landing in the same second as the original.
CREATED_AT = "2020-01-02 03:04:05"

ORIGINAL = {
    "amount": 100.0,
    "category": "Food",
    "date": "2026-03-10",
    "description": "Original lunch",
}

CHANGED = {
    "amount": "10.50",
    "category": "Bills",
    "date": "2026-03-25",
    "description": "Corrected bill",
}

# 2**63 is the first integer SQLite cannot bind.
MISSING_IDS = [0, 999999, 2**63 - 1, 2**63, 99999999999999999999]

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
    return db.create_user("Editor", EMAIL, PASSWORD)


@pytest.fixture
def other_user_id(temp_db):
    return db.create_user("Other", OTHER_EMAIL, PASSWORD)


@pytest.fixture
def auth_client(client, user_id):
    response = client.post("/login", data={"email": EMAIL, "password": PASSWORD})
    assert response.status_code == 302, "Expected a successful sign-in redirect"
    return client


@pytest.fixture
def expense_id(user_id):
    return _insert(user_id, **ORIGINAL)


@pytest.fixture
def other_expense_id(other_user_id):
    return _insert(other_user_id, 777.0, "Health", "2026-02-02",
                   "Private pharmacy")


# ------------------------------------------------------------------ #
# Helpers                                                             #
# ------------------------------------------------------------------ #

def _insert(user_id, amount, category, date, description):
    with closing(db.get_db()) as conn:
        cursor = conn.execute(
            "INSERT INTO expenses "
            "(user_id, amount, category, date, description, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, amount, category, date, description, CREATED_AT),
        )
        conn.commit()
        return cursor.lastrowid


def _row(expense_id):
    with closing(db.get_db()) as conn:
        row = conn.execute(
            "SELECT * FROM expenses WHERE id = ?", (expense_id,)
        ).fetchone()
    return dict(row) if row else None


def _all_rows():
    with closing(db.get_db()) as conn:
        rows = conn.execute("SELECT * FROM expenses ORDER BY id").fetchall()
    return [dict(row) for row in rows]


def _url(expense_id):
    return f"/expenses/{expense_id}/edit"


def _post(client, expense_id, **overrides):
    """POST the CHANGED form; an override of None omits that field."""
    data = dict(CHANGED)
    data.update(overrides)
    data = {k: v for k, v in data.items() if v is not None}
    return client.post(_url(expense_id), data=data)


def _path(response):
    return urlsplit(response.headers["Location"]).path


class _Page(HTMLParser):
    """Collects the forms, fields, links and table rows of a page."""

    def __init__(self, html):
        super().__init__()
        self.forms = []
        self.inputs = {}
        self.options = []       # (value, is_selected) of the category select
        self.links = []         # {"href": ..., "text": ...}
        self.buttons = []
        self.headers = []
        self.rows = []          # body rows: {"cells": [...], "links": [...]}
        self._select = None
        self._link = None
        self._row = None
        self._text_target = None
        self._in_tbody = False
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self.forms.append(attrs)
        elif tag == "input":
            self.inputs[attrs.get("name")] = attrs
        elif tag == "select":
            self._select = attrs.get("name")
        elif tag == "option" and self._select == "category":
            self.options.append((attrs.get("value"), "selected" in attrs))
        elif tag == "a":
            self._link = {"href": attrs.get("href"), "text": ""}
            self.links.append(self._link)
            if self._row is not None:
                self._row["links"].append(self._link)
        elif tag == "button":
            self.buttons.append("")
            self._text_target = "button"
        elif tag == "tbody":
            self._in_tbody = True
        elif tag == "tr" and self._in_tbody:
            self._row = {"cells": [], "links": []}
            self.rows.append(self._row)
        elif tag == "td" and self._row is not None:
            self._row["cells"].append("")
            self._text_target = "td"
        elif tag == "th":
            self.headers.append("")
            self._text_target = "th"

    def handle_endtag(self, tag):
        if tag == "select":
            self._select = None
        elif tag == "a":
            self._link = None
        elif tag == "tbody":
            self._in_tbody = False
        elif tag == "tr":
            self._row = None
        if tag == self._text_target:
            self._text_target = None

    def handle_data(self, data):
        text = data.strip()
        if not text:
            return
        if self._link is not None:
            self._link["text"] += text
        if self._text_target == "button":
            self.buttons[-1] += text
        elif self._text_target == "th":
            self.headers[-1] += text
        elif self._text_target == "td":
            self._row["cells"][-1] += text

    @property
    def selected_categories(self):
        return [value for value, selected in self.options if selected]


def _page(response):
    return _Page(response.get_data(as_text=True))


def _stat_values(html):
    """Return [total spent, transaction count, top category]."""
    return [
        value.strip() for value in re.findall(
            r'class="profile-stat-value">(.*?)</span>', html, re.DOTALL)
    ]


def _breakdown(html):
    names = re.findall(r'class="profile-category-name">(.*?)</span>', html)
    totals = re.findall(r'class="profile-category-total">(.*?)</span>', html)
    return dict(zip(names, totals))


# ------------------------------------------------------------------ #
# Helper functions named by the spec                                  #
# ------------------------------------------------------------------ #

class TestGetExpenseById:
    def test_get_expense_by_id_owner_returns_expense_dict(self, user_id,
                                                          expense_id):
        expense = queries.get_expense_by_id(expense_id, user_id)
        assert expense == dict(ORIGINAL, id=expense_id)

    def test_get_expense_by_id_other_user_returns_none(self, user_id,
                                                       other_expense_id):
        assert queries.get_expense_by_id(other_expense_id, user_id) is None

    def test_get_expense_by_id_missing_id_returns_none(self, user_id):
        assert queries.get_expense_by_id(999999, user_id) is None


class TestUpdateExpense:
    def test_update_expense_owner_updates_row_and_returns_one(self, user_id,
                                                              expense_id):
        changed = db.update_expense(
            expense_id, user_id, 10.5, "Bills", "2026-03-25", None)
        assert changed == 1
        assert _row(expense_id) == {
            "id": expense_id,
            "user_id": user_id,
            "amount": 10.5,
            "category": "Bills",
            "date": "2026-03-25",
            "description": None,
            "created_at": CREATED_AT,
        }

    def test_update_expense_other_user_changes_nothing(self, user_id,
                                                       other_expense_id):
        before = _all_rows()
        changed = db.update_expense(
            other_expense_id, user_id, 1.0, "Food", "2026-03-25", "hijack")
        assert changed == 0
        assert _all_rows() == before

    def test_update_expense_missing_id_returns_zero(self, user_id):
        before = _all_rows()
        changed = db.update_expense(
            999999, user_id, 1.0, "Food", "2026-03-25", "nothing")
        assert changed == 0
        assert _all_rows() == before

    def test_get_recent_transactions_includes_expense_id(self, user_id,
                                                         expense_id):
        transactions = queries.get_recent_transactions(user_id)
        assert [t["id"] for t in transactions] == [expense_id]


# ------------------------------------------------------------------ #
# Signed out                                                          #
# ------------------------------------------------------------------ #

class TestSignedOut:
    def test_get_signed_out_redirects_to_login(self, client, expense_id):
        response = client.get(_url(expense_id))
        assert response.status_code == 302
        assert _path(response) == "/login"

    def test_post_signed_out_redirects_to_login_and_changes_nothing(
            self, client, expense_id):
        before = _all_rows()
        response = _post(client, expense_id)
        assert response.status_code == 302
        assert _path(response) == "/login"
        assert _all_rows() == before

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_signed_out_missing_id_redirects_to_login(self, client, method):
        response = getattr(client, method)(_url(999999))
        assert response.status_code == 302
        assert _path(response) == "/login"


# ------------------------------------------------------------------ #
# Profile page links                                                  #
# ------------------------------------------------------------------ #

class TestProfileEditLinks:
    def test_profile_each_row_has_its_own_edit_link(self, auth_client,
                                                    user_id,
                                                    other_expense_id):
        expected = {
            "First item": _insert(user_id, 1.0, "Food", "2026-03-01",
                                  "First item"),
            "Second item": _insert(user_id, 2.0, "Bills", "2026-03-02",
                                   "Second item"),
            "Third item": _insert(user_id, 3.0, "Other", "2026-03-03",
                                  "Third item"),
        }
        page = _page(auth_client.get("/profile"))
        assert len(page.rows) == 3, "Expected one row per own expense"
        for row in page.rows:
            description = row["cells"][1]
            row_id = expected[description]
            assert row["links"] == [
                {"href": _url(row_id), "text": "Edit"},
                {"href": f"/expenses/{row_id}/delete", "text": "Delete"},
            ], f"Wrong action links on row {description!r}"

    def test_profile_actions_is_the_last_column(self, auth_client,
                                                expense_id):
        page = _page(auth_client.get("/profile"))
        assert page.headers == [
            "Date", "Description", "Category", "Amount", "Actions"]
        assert page.rows[0]["cells"][-1] == "EditDelete"


# ------------------------------------------------------------------ #
# GET: pre-filled form                                                #
# ------------------------------------------------------------------ #

class TestGetForm:
    def test_get_own_expense_returns_200(self, auth_client, expense_id):
        assert auth_client.get(_url(expense_id)).status_code == 200

    def test_get_form_posts_to_this_expense(self, auth_client, expense_id):
        page = _page(auth_client.get(_url(expense_id)))
        forms = [f for f in page.forms
                 if (f.get("method") or "").lower() == "post"]
        assert [f.get("action") for f in forms] == [_url(expense_id)]

    def test_get_form_is_prefilled_with_stored_values(self, auth_client,
                                                      expense_id):
        page = _page(auth_client.get(_url(expense_id)))
        assert page.inputs["amount"]["value"] == "100.00"
        assert page.inputs["date"]["value"] == "2026-03-10"
        assert page.inputs["description"]["value"] == "Original lunch"
        assert page.selected_categories == ["Food"]

    def test_get_form_offers_every_category(self, auth_client, expense_id):
        page = _page(auth_client.get(_url(expense_id)))
        values = [value for value, _ in page.options if value]
        assert values == list(db.CATEGORIES)

    @pytest.mark.parametrize("stored, shown", [
        (50.0, "50.00"),
        (12.5, "12.50"),
        (0.01, "0.01"),
        (1234567.8, "1234567.80"),
    ])
    def test_get_form_shows_amount_with_two_decimals(self, auth_client,
                                                     user_id, stored, shown):
        new_id = _insert(user_id, stored, "Food", "2026-03-10", "x")
        page = _page(auth_client.get(_url(new_id)))
        assert page.inputs["amount"]["value"] == shown

    def test_get_null_description_prefills_empty_field(self, auth_client,
                                                       user_id):
        new_id = _insert(user_id, 5.0, "Food", "2026-03-10", None)
        page = _page(auth_client.get(_url(new_id)))
        assert page.inputs["description"].get("value", "") == ""

    def test_get_description_with_markup_is_escaped(self, auth_client,
                                                    user_id):
        evil = '"><script>alert(1)</script>'
        new_id = _insert(user_id, 5.0, "Food", "2026-03-10", evil)
        response = auth_client.get(_url(new_id))
        assert "<script>alert(1)</script>" not in response.get_data(
            as_text=True)
        assert _page(response).inputs["description"]["value"] == evil

    def test_get_form_has_save_button_and_cancel_link(self, auth_client,
                                                      expense_id):
        page = _page(auth_client.get(_url(expense_id)))
        assert "Save Changes" in page.buttons
        assert {"href": "/profile", "text": "Cancel"} in page.links

    def test_cancel_returns_to_profile_without_changes(self, auth_client,
                                                       expense_id):
        before = _all_rows()
        page = _page(auth_client.get(_url(expense_id)))
        cancel = next(link for link in page.links if link["text"] == "Cancel")
        response = auth_client.get(cancel["href"])
        assert response.status_code == 200
        assert "Original lunch" in response.get_data(as_text=True)
        assert _all_rows() == before


# ------------------------------------------------------------------ #
# POST: successful update                                             #
# ------------------------------------------------------------------ #

class TestPostSuccess:
    def test_post_valid_redirects_to_profile(self, auth_client, expense_id):
        response = _post(auth_client, expense_id)
        assert response.status_code == 302
        assert _path(response) == "/profile"

    def test_post_valid_flashes_expense_updated(self, auth_client,
                                                expense_id):
        response = auth_client.post(
            _url(expense_id), data=CHANGED, follow_redirects=True)
        assert response.status_code == 200
        assert response.request.path == "/profile"
        assert "Expense updated." in response.get_data(as_text=True)

    def test_post_valid_updates_only_the_editable_columns(
            self, auth_client, user_id, expense_id):
        _post(auth_client, expense_id)
        assert _row(expense_id) == {
            "id": expense_id,
            "user_id": user_id,
            "amount": 10.5,
            "category": "Bills",
            "date": "2026-03-25",
            "description": "Corrected bill",
            "created_at": CREATED_AT,
        }

    def test_post_valid_keeps_row_count_and_other_rows(
            self, auth_client, user_id, expense_id, other_expense_id):
        _insert(user_id, 40.0, "Transport", "2026-03-11", "Untouched")
        before = _all_rows()
        _post(auth_client, expense_id)
        after = _all_rows()
        assert len(after) == len(before), "Editing must not add or remove rows"
        assert ([r for r in after if r["id"] != expense_id]
                == [r for r in before if r["id"] != expense_id])

    def test_post_valid_profile_row_shows_new_values(self, auth_client,
                                                     expense_id):
        _post(auth_client, expense_id)
        page = _page(auth_client.get("/profile"))
        assert len(page.rows) == 1
        assert page.rows[0]["cells"][:4] == [
            "2026-03-25", "Corrected bill", "Bills", "₹10.50"]

    def test_post_valid_profile_totals_reflect_change(self, auth_client,
                                                      user_id, expense_id):
        _insert(user_id, 40.0, "Transport", "2026-03-11", "Bus pass")
        before = auth_client.get("/profile").get_data(as_text=True)
        assert _stat_values(before) == ["₹140.00", "2", "Food"]

        _post(auth_client, expense_id)

        after = auth_client.get("/profile").get_data(as_text=True)
        assert _stat_values(after) == ["₹50.50", "2", "Transport"]
        assert _breakdown(after) == {
            "Transport": "₹40.00", "Bills": "₹10.50"}

    def test_post_unchanged_values_succeeds(self, auth_client, expense_id):
        before = _all_rows()
        response = _post(
            auth_client, expense_id, amount="100.00", category="Food",
            date="2026-03-10", description="Original lunch")
        assert response.status_code == 302
        assert _path(response) == "/profile"
        assert _all_rows() == before

    @pytest.mark.parametrize("description", [None, "", "   "])
    def test_post_blank_description_stores_null(self, auth_client,
                                                expense_id, description):
        response = _post(auth_client, expense_id, description=description)
        assert response.status_code == 302
        assert _path(response) == "/profile"
        assert _row(expense_id)["description"] is None

    def test_post_cleared_description_profile_does_not_show_none(
            self, auth_client, expense_id):
        _post(auth_client, expense_id, description="")
        response = auth_client.get("/profile")
        assert response.status_code == 200
        assert _page(response).rows[0]["cells"][1] != "None"

    def test_post_description_of_exactly_200_chars_is_accepted(
            self, auth_client, expense_id):
        response = _post(auth_client, expense_id, description="a" * 200)
        assert response.status_code == 302
        assert _row(expense_id)["description"] == "a" * 200

    def test_post_sql_injection_in_description_is_stored_literally(
            self, auth_client, expense_id):
        evil = "'); DROP TABLE expenses; --"
        count = len(_all_rows())
        response = _post(auth_client, expense_id, description=evil)
        assert response.status_code == 302
        assert _row(expense_id)["description"] == evil
        assert len(_all_rows()) == count

    def test_post_user_id_and_other_protected_fields_are_ignored(
            self, auth_client, user_id, other_user_id, expense_id):
        response = auth_client.post(_url(expense_id), data=dict(
            CHANGED,
            user_id=str(other_user_id),
            id="999999",
            created_at="1999-01-01 00:00:00",
        ))
        assert response.status_code == 302
        row = _row(expense_id)
        assert row is not None, "The id must not change"
        assert row["user_id"] == user_id, "user_id must come from the session"
        assert row["created_at"] == CREATED_AT
        assert row["amount"] == 10.5
        assert _row(999999) is None


# ------------------------------------------------------------------ #
# POST: validation errors                                             #
# ------------------------------------------------------------------ #

INVALID_FIELDS = [
    ("amount", None),
    ("amount", ""),
    ("amount", "   "),
    ("amount", "0"),
    ("amount", "0.00"),
    ("amount", "-5"),
    ("amount", "abc"),
    ("amount", "nan"),
    ("amount", "inf"),
    ("category", None),
    ("category", ""),
    ("category", "Groceries"),
    ("category", "food"),
    ("date", None),
    ("date", ""),
    ("date", "not-a-date"),
    ("date", "2026-02-30"),
    ("date", "2026-13-01"),
    ("date", "20-03-2026"),
    ("description", "a" * 201),
]


class TestPostValidation:
    @pytest.mark.parametrize("field, value", INVALID_FIELDS)
    def test_post_invalid_field_rerenders_with_error_and_changes_nothing(
            self, auth_client, expense_id, field, value):
        before = _all_rows()
        response = _post(auth_client, expense_id, **{field: value})
        assert response.status_code == 200, f"{field}={value!r}"
        html = response.get_data(as_text=True)
        assert ERROR_PATTERN.search(html), f"No error for {field}={value!r}"
        assert "Expense updated." not in html
        actions = [f.get("action") for f in _page(response).forms]
        assert _url(expense_id) in actions, "Expected the edit form again"
        assert _all_rows() == before, f"{field}={value!r} changed the data"

    def test_post_error_keeps_submitted_values(self, auth_client, expense_id):
        response = _post(
            auth_client, expense_id, amount="0", category="Transport",
            date="2026-04-05", description="Retained note")
        page = _page(response)
        assert page.inputs["amount"]["value"] == "0"
        assert page.selected_categories == ["Transport"]
        assert page.inputs["date"]["value"] == "2026-04-05"
        assert page.inputs["description"]["value"] == "Retained note"

    def test_post_error_does_not_restore_cleared_description(
            self, auth_client, expense_id):
        response = _post(auth_client, expense_id, amount="0", description="")
        page = _page(response)
        assert page.inputs["description"].get("value", "") == ""


# ------------------------------------------------------------------ #
# 404: not found or not owned                                         #
# ------------------------------------------------------------------ #

class TestNotFound:
    def test_get_other_users_expense_returns_404_without_leaking(
            self, auth_client, other_expense_id):
        response = auth_client.get(_url(other_expense_id))
        assert response.status_code == 404
        assert "Private pharmacy" not in response.get_data(as_text=True)

    @pytest.mark.parametrize("overrides", [{}, {"amount": "abc"}],
                             ids=["valid-form", "invalid-form"])
    def test_post_other_users_expense_returns_404_and_changes_nothing(
            self, auth_client, other_expense_id, overrides):
        before = _all_rows()
        response = _post(auth_client, other_expense_id, **overrides)
        assert response.status_code == 404
        assert _all_rows() == before

    def test_post_other_users_expense_with_owner_user_id_returns_404(
            self, auth_client, other_user_id, other_expense_id):
        before = _all_rows()
        response = auth_client.post(
            _url(other_expense_id),
            data=dict(CHANGED, user_id=str(other_user_id)))
        assert response.status_code == 404
        assert _all_rows() == before

    @pytest.mark.parametrize("missing_id", MISSING_IDS)
    def test_get_missing_id_returns_404(self, auth_client, missing_id):
        assert auth_client.get(_url(missing_id)).status_code == 404

    @pytest.mark.parametrize("missing_id", MISSING_IDS)
    def test_post_missing_id_returns_404_and_changes_nothing(
            self, auth_client, expense_id, missing_id):
        before = _all_rows()
        response = _post(auth_client, missing_id)
        assert response.status_code == 404
        assert _all_rows() == before
