"""Tests for Step 9: Delete Expense (GET/POST /expenses/<id>/delete).

Spec: .claude/specs/09-delete-expense.md

Every test runs against a temporary SQLite file. `database.db.DB_PATH` is
patched before `app` is imported, because importing it runs init_db() and
seed_db().
"""

import re
from contextlib import closing
from html.parser import HTMLParser
from urllib.parse import urlsplit

import pytest

from database import db

EMAIL = "deleter@example.com"
OTHER_EMAIL = "other@example.com"
PASSWORD = "password123"

CREATED_AT = "2020-01-02 03:04:05"

ORIGINAL = {
    "amount": 1234.5,
    "category": "Health",
    "date": "2026-03-10",
    "description": "Dentist visit",
}

# 2**63 is the first integer SQLite cannot bind.
MISSING_IDS = [0, 999999, 2**63]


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
    return db.create_user("Deleter", EMAIL, PASSWORD)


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
    return _insert(other_user_id, 777.0, "Entertainment", "2026-02-02",
                   "Private concert")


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


def _all_rows():
    with closing(db.get_db()) as conn:
        rows = conn.execute("SELECT * FROM expenses ORDER BY id").fetchall()
    return [dict(row) for row in rows]


def _url(expense_id):
    return f"/expenses/{expense_id}/delete"


def _path(response):
    return urlsplit(response.headers["Location"]).path


class _Page(HTMLParser):
    """Collects the text, forms, buttons, links and table rows of a page."""

    def __init__(self, html):
        super().__init__()
        self.text = []          # every non-blank text node, stripped
        self.forms = []
        self.links = []         # {"href": ..., "text": ...}
        self.buttons = []
        self.rows = []          # body rows: {"cells": [...], "links": [...]}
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

    def handle_endtag(self, tag):
        if tag == "a":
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
        self.text.append(text)
        if self._link is not None:
            self._link["text"] += text
        if self._text_target == "button":
            self.buttons[-1] += text
        elif self._text_target == "td":
            self._row["cells"][-1] += text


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
# Helper: delete_expense_by_id                                        #
# ------------------------------------------------------------------ #

class TestDeleteExpenseById:
    def test_delete_by_owner_removes_only_that_row_and_returns_one(
            self, user_id, expense_id, other_expense_id):
        _insert(user_id, 40.0, "Transport", "2026-03-11", "Bus pass")
        before = _all_rows()

        assert db.delete_expense_by_id(expense_id, user_id) == 1
        assert _all_rows() == [r for r in before if r["id"] != expense_id]

    def test_delete_other_users_expense_returns_zero(
            self, user_id, other_expense_id):
        before = _all_rows()
        assert db.delete_expense_by_id(other_expense_id, user_id) == 0
        assert _all_rows() == before

    def test_delete_missing_id_returns_zero(self, user_id, expense_id):
        before = _all_rows()
        assert db.delete_expense_by_id(999999, user_id) == 0
        assert _all_rows() == before

    def test_delete_repeated_returns_zero(self, user_id, expense_id):
        assert db.delete_expense_by_id(expense_id, user_id) == 1
        before = _all_rows()
        assert db.delete_expense_by_id(expense_id, user_id) == 0
        assert _all_rows() == before


# ------------------------------------------------------------------ #
# Signed out                                                          #
# ------------------------------------------------------------------ #

class TestSignedOut:
    @pytest.mark.parametrize("method", ["get", "post"])
    def test_signed_out_redirects_to_login_and_deletes_nothing(
            self, client, expense_id, method):
        before = _all_rows()
        response = getattr(client, method)(_url(expense_id))
        assert response.status_code == 302
        assert _path(response) == "/login"
        assert _all_rows() == before


# ------------------------------------------------------------------ #
# Profile page links                                                  #
# ------------------------------------------------------------------ #

class TestProfileDeleteLinks:
    def test_profile_each_row_has_its_own_delete_link_after_edit(
            self, auth_client, user_id, other_expense_id):
        expected = {
            "First item": _insert(user_id, 1.0, "Food", "2026-03-01",
                                  "First item"),
            "Second item": _insert(user_id, 2.0, "Bills", "2026-03-02",
                                   "Second item"),
        }
        page = _page(auth_client.get("/profile"))
        assert len(page.rows) == 2, "Expected one row per own expense"
        for row in page.rows:
            description = row["cells"][1]
            row_id = expected[description]
            assert row["links"] == [
                {"href": f"/expenses/{row_id}/edit", "text": "Edit"},
                {"href": _url(row_id), "text": "Delete"},
            ], f"Wrong action links on row {description!r}"


# ------------------------------------------------------------------ #
# GET: confirmation page                                              #
# ------------------------------------------------------------------ #

class TestConfirmationPage:
    def test_get_own_expense_shows_its_details_and_warning(
            self, auth_client, expense_id):
        response = auth_client.get(_url(expense_id))
        assert response.status_code == 200
        text = " ".join(_page(response).text)
        for shown in ("2026-03-10", "Dentist visit", "Health", "₹1,234.50"):
            assert shown in text, f"Confirmation page is missing {shown!r}"
        assert re.search(r"(cannot|can't|can’t) be undone",
                         " ".join(text.split()), re.IGNORECASE)

    def test_get_has_one_post_form_for_this_expense_with_delete_button(
            self, auth_client, expense_id):
        page = _page(auth_client.get(_url(expense_id)))
        post_forms = [f for f in page.forms
                      if (f.get("method") or "").lower() == "post"]
        assert [f.get("action") for f in post_forms] == [_url(expense_id)]
        assert "Delete Expense" in page.buttons

    def test_get_then_cancel_returns_to_profile_and_changes_nothing(
            self, auth_client, expense_id):
        before = _all_rows()
        page = _page(auth_client.get(_url(expense_id)))
        assert {"href": "/profile", "text": "Cancel"} in page.links

        response = auth_client.get("/profile")
        assert response.status_code == 200
        assert "Dentist visit" in response.get_data(as_text=True)
        assert _all_rows() == before

    def test_get_description_with_markup_is_escaped(self, auth_client,
                                                    user_id):
        evil = "<script>alert(1)</script>"
        new_id = _insert(user_id, 5.0, "Food", "2026-03-10", evil)
        response = auth_client.get(_url(new_id))
        assert response.status_code == 200
        assert evil not in response.get_data(as_text=True)
        assert evil in " ".join(_page(response).text)

    def test_null_description_shows_dash_and_can_be_deleted(
            self, auth_client, user_id):
        new_id = _insert(user_id, 5.0, "Food", "2026-03-10", None)
        response = auth_client.get(_url(new_id))
        assert response.status_code == 200
        text = _page(response).text
        assert "—" in text, "Expected a dash for the missing description"
        assert "None" not in text

        response = auth_client.post(_url(new_id))
        assert response.status_code == 302
        assert _path(response) == "/profile"
        assert new_id not in [row["id"] for row in _all_rows()]


# ------------------------------------------------------------------ #
# POST: successful delete                                             #
# ------------------------------------------------------------------ #

class TestPostSuccess:
    def test_post_redirects_to_profile(self, auth_client, expense_id):
        response = auth_client.post(_url(expense_id))
        assert response.status_code == 302
        assert _path(response) == "/profile"

    def test_post_flashes_expense_deleted_and_row_is_gone(
            self, auth_client, expense_id):
        response = auth_client.post(_url(expense_id), follow_redirects=True)
        assert response.status_code == 200
        assert response.request.path == "/profile"
        html = response.get_data(as_text=True)
        assert "Expense deleted." in html
        assert "Dentist visit" not in html

    def test_post_removes_only_that_row(
            self, auth_client, user_id, expense_id, other_expense_id):
        _insert(user_id, 40.0, "Transport", "2026-03-11", "Bus pass")
        before = _all_rows()
        auth_client.post(_url(expense_id))
        assert _all_rows() == [r for r in before if r["id"] != expense_id]

    def test_post_updates_profile_summary_and_breakdown(
            self, auth_client, user_id, expense_id):
        _insert(user_id, 40.0, "Transport", "2026-03-11", "Bus pass")
        before = auth_client.get("/profile").get_data(as_text=True)
        assert _stat_values(before) == ["₹1,274.50", "2", "Health"]

        auth_client.post(_url(expense_id))

        after = auth_client.get("/profile").get_data(as_text=True)
        assert _stat_values(after) == ["₹40.00", "1", "Transport"]
        assert _breakdown(after) == {"Transport": "₹40.00"}

    def test_post_last_expense_leaves_profile_empty(self, auth_client,
                                                    expense_id):
        auth_client.post(_url(expense_id))
        response = auth_client.get("/profile")
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert _stat_values(html)[:2] == ["₹0.00", "0"]
        assert _breakdown(html) == {}
        assert _url(expense_id) not in [
            link["href"] for link in _page(response).links]

    def test_post_forged_id_and_user_id_fields_are_ignored(
            self, auth_client, user_id, other_user_id, expense_id,
            other_expense_id):
        keep_id = _insert(user_id, 40.0, "Transport", "2026-03-11", "Keep")
        before = _all_rows()
        response = auth_client.post(_url(expense_id), data={
            "id": str(keep_id),
            "expense_id": str(keep_id),
            "user_id": str(other_user_id),
        })
        assert response.status_code == 302
        assert _path(response) == "/profile"
        assert _all_rows() == [r for r in before if r["id"] != expense_id]


# ------------------------------------------------------------------ #
# 404: not found or not owned                                         #
# ------------------------------------------------------------------ #

class TestNotFound:
    def test_get_other_users_expense_returns_404_without_leaking(
            self, auth_client, other_expense_id):
        before = _all_rows()
        response = auth_client.get(_url(other_expense_id))
        assert response.status_code == 404
        html = response.get_data(as_text=True)
        for private in ("Private concert", "Entertainment", "777.00",
                        "2026-02-02"):
            assert private not in html, f"Leaked {private!r}"
        assert _all_rows() == before

    def test_post_other_users_expense_returns_404_even_with_owner_user_id(
            self, auth_client, other_user_id, other_expense_id):
        before = _all_rows()
        response = auth_client.post(
            _url(other_expense_id), data={"user_id": str(other_user_id)})
        assert response.status_code == 404
        assert "Private concert" not in response.get_data(as_text=True)
        assert _all_rows() == before

    @pytest.mark.parametrize("method", ["get", "post"])
    @pytest.mark.parametrize("missing_id", MISSING_IDS)
    def test_missing_id_returns_404_and_deletes_nothing(
            self, auth_client, expense_id, method, missing_id):
        before = _all_rows()
        response = getattr(auth_client, method)(_url(missing_id))
        assert response.status_code == 404
        assert _all_rows() == before

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_already_deleted_expense_returns_404(
            self, auth_client, expense_id, method):
        assert auth_client.post(_url(expense_id)).status_code == 302
        before = _all_rows()
        response = getattr(auth_client, method)(_url(expense_id))
        assert response.status_code == 404
        assert _all_rows() == before
