import calendar
import math
import os
import sqlite3
from datetime import date, datetime

from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash

from database.db import (
    CATEGORIES,
    create_user,
    delete_expense_by_id,
    get_user_by_email,
    init_db,
    insert_expense,
    seed_db,
    update_expense,
)
from database.queries import (
    get_category_breakdown,
    get_expense_by_id,
    get_recent_transactions,
    get_summary_stats,
    get_user_by_id,
)

app = Flask(__name__)
# Development-only key, signs the session cookie. Replace before deploying.
app.secret_key = os.environ.get("SECRET_KEY", "spendly-dev-secret-key")

with app.app_context():
    init_db()
    # A public deployment sets SEED_DEMO_DATA=0: the demo password is known.
    if os.environ.get("SEED_DEMO_DATA", "1") != "0":
        seed_db()


# ------------------------------------------------------------------ #
# Profile page data                                                  #
# ------------------------------------------------------------------ #

# Transaction history
def _profile_transactions(user_id, date_from=None, date_to=None):
    return get_recent_transactions(user_id, date_from=date_from, date_to=date_to)


# Summary stats
def _profile_stats(user_id, date_from=None, date_to=None):
    return get_summary_stats(user_id, date_from=date_from, date_to=date_to)


# Category breakdown
def _profile_categories(user_id, date_from=None, date_to=None):
    return get_category_breakdown(user_id, date_from=date_from, date_to=date_to)


# Date filter
def _parse_date(value):
    """Return `value` as a zero-padded ISO date, or None if it is not a date."""
    try:
        # strptime accepts "2026-1-5", which would not compare correctly as text.
        return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
    except ValueError:
        return None


def _date_range():
    """Return the requested (date_from, date_to), or (None, None) for no filter."""
    date_from = _parse_date(request.args.get("date_from", ""))
    date_to = _parse_date(request.args.get("date_to", ""))
    if date_from is None or date_to is None:
        return None, None
    if date_from > date_to:
        flash("Start date must be before end date.", "error")
        return None, None
    return date_from, date_to


def _months_ago(day, months):
    """Return the date `months` calendar months before `day`.

    The day of the month is clamped, so 31 May less 3 months is 28 or 29 Feb.
    """
    year, month_index = divmod(day.year * 12 + day.month - 1 - months, 12)
    month = month_index + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last_day))


def _date_presets(today, date_from, date_to):
    """Return the quick-select ranges, marking the one that is applied."""
    month_end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
    ranges = (
        ("This Month", today.replace(day=1), month_end),
        ("Last 3 Months", _months_ago(today, 3), today),
        ("Last 6 Months", _months_ago(today, 6), today),
        ("All Time", None, None),
    )
    presets = []
    for label, start, end in ranges:
        start = start.isoformat() if start else None
        end = end.isoformat() if end else None
        presets.append(
            {
                "label": label,
                "date_from": start,
                "date_to": end,
                "active": (start, end) == (date_from, date_to),
            }
        )
    return presets


# ------------------------------------------------------------------ #
# Signed-in user                                                      #
# ------------------------------------------------------------------ #

def _current_user():
    """Return the signed-in user's profile dict, or None when signed out.

    The dict has no id; read it from session["user_id"].

    A session whose user no longer exists is cleared, or /login and the
    protected pages would redirect to each other forever.
    """
    user_id = session.get("user_id")
    if not user_id:
        return None
    user = get_user_by_id(user_id)
    if user is None:
        session.clear()
    return user


# ------------------------------------------------------------------ #
# Expense form                                                        #
# ------------------------------------------------------------------ #

EXPENSE_FIELDS = ("amount", "category", "date", "description")
MAX_DESCRIPTION_LENGTH = 200
# SQLite cannot bind a larger integer, so larger ids must not reach a query.
MAX_EXPENSE_ID = 2**63 - 1


def _validate_expense_form(form):
    """Return (expense_kwargs, None) for a valid form, else (None, error)."""
    raw_amount = form.get("amount", "").strip()
    if not raw_amount:
        return None, "Amount is required."
    try:
        amount = float(raw_amount)
    except ValueError:
        return None, "Amount must be a number."
    # float() accepts "nan" and "inf", which the database would not reject.
    if not math.isfinite(amount):
        return None, "Amount must be a number."
    # Round first: 0.004 becomes 0.0, which the amount > 0 CHECK would reject.
    amount = round(amount, 2)
    if amount <= 0:
        return None, "Amount must be at least 0.01."

    category = form.get("category", "").strip()
    if category not in CATEGORIES:
        return None, "Please choose a valid category."

    expense_date = _parse_date(form.get("date", "").strip())
    if expense_date is None:
        return None, "Please enter a valid date."

    description = form.get("description", "").strip()
    if len(description) > MAX_DESCRIPTION_LENGTH:
        return None, (
            f"Description must be {MAX_DESCRIPTION_LENGTH} characters or fewer."
        )

    return {
        "amount": amount,
        "category": category,
        "expense_date": expense_date,
        "description": description or None,
    }, None


# ------------------------------------------------------------------ #
# Routes                                                              #
# ------------------------------------------------------------------ #

@app.route("/")
def landing():
    return render_template("landing.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if session.get("user_id"):
        return redirect(url_for("profile"))
    if request.method in ("GET", "HEAD"):
        return render_template("register.html")
    if request.method != "POST":
        abort(405)

    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    confirm_password = request.form.get("confirm_password", "")

    if not all((name, email, password, confirm_password)):
        error = "All fields are required"
    elif password != confirm_password:
        error = "Passwords do not match"
    elif len(password) < 8:
        error = "Password must be at least 8 characters"
    else:
        try:
            create_user(name, email, password)
        except sqlite3.IntegrityError:
            error = "Email already registered"
        else:
            flash("Account created. Please sign in.", "success")
            return redirect(url_for("login"))

    flash(error, "error")
    return render_template("register.html", name=name, email=email)


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user_id"):
        return redirect(url_for("profile"))
    if request.method in ("GET", "HEAD"):
        return render_template("login.html")
    if request.method != "POST":
        abort(405)

    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")

    if not email or not password:
        error = "All fields are required"
    else:
        user = get_user_by_email(email)
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            return redirect(url_for("profile"))
        error = "Invalid email or password"

    flash(error, "error")
    return render_template("login.html", email=email)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("landing"))


@app.route("/profile")
def profile():
    user = _current_user()
    if user is None:
        return redirect(url_for("login"))
    user_id = session["user_id"]
    user["initials"] = "".join(w[0] for w in user["name"].split()[:2]).upper()
    # Read after the auth checks, so a redirect never carries a filter error.
    date_from, date_to = _date_range()
    presets = _date_presets(date.today(), date_from, date_to)
    return render_template(
        "profile.html",
        user=user,
        stats=_profile_stats(user_id, date_from, date_to),
        transactions=_profile_transactions(user_id, date_from, date_to),
        categories=_profile_categories(user_id, date_from, date_to),
        date_from=date_from,
        date_to=date_to,
        filter_presets=presets,
        custom_active=bool(date_from) and not any(p["active"] for p in presets),
    )


@app.route("/analytics")
def analytics():
    if _current_user() is None:
        return redirect(url_for("login"))
    return render_template("analytics.html")


@app.route("/expenses/add", methods=["GET", "POST"])
def add_expense():
    user = _current_user()
    if user is None:
        return redirect(url_for("login"))
    if request.method == "POST":
        expense, error = _validate_expense_form(request.form)
        if error is None:
            insert_expense(session["user_id"], **expense)
            flash("Expense added.", "success")
            return redirect(url_for("profile"))
        flash(error, "error")
        values = {
            field: request.form.get(field, "").strip()
            for field in EXPENSE_FIELDS
        }
    else:
        values = {"date": date.today().isoformat()}
    return render_template(
        "add_expense.html",
        categories=CATEGORIES,
        values=values,
        max_description=MAX_DESCRIPTION_LENGTH,
    )


@app.route(
    f"/expenses/<int(max={MAX_EXPENSE_ID}):id>/edit", methods=["GET", "POST"]
)
def edit_expense(id):
    if _current_user() is None:
        return redirect(url_for("login"))
    user_id = session["user_id"]
    stored = get_expense_by_id(id, user_id)
    if stored is None:
        abort(404)
    if request.method == "POST":
        expense, error = _validate_expense_form(request.form)
        if error is None:
            if not update_expense(id, user_id, **expense):
                abort(404)
            flash("Expense updated.", "success")
            return redirect(url_for("profile"))
        flash(error, "error")
        values = {
            field: request.form.get(field, "").strip()
            for field in EXPENSE_FIELDS
        }
    else:
        values = {
            "amount": f"{stored['amount']:.2f}",
            "category": stored["category"],
            "date": stored["date"],
            "description": stored["description"] or "",
        }
    return render_template(
        "edit_expense.html",
        expense_id=id,
        categories=CATEGORIES,
        values=values,
        max_description=MAX_DESCRIPTION_LENGTH,
    )


@app.route(
    f"/expenses/<int(max={MAX_EXPENSE_ID}):id>/delete", methods=["GET", "POST"]
)
def delete_expense(id):
    if _current_user() is None:
        return redirect(url_for("login"))
    user_id = session["user_id"]
    expense = get_expense_by_id(id, user_id)
    if expense is None:
        abort(404)
    if request.method == "POST":
        if not delete_expense_by_id(id, user_id):
            abort(404)
        flash("Expense deleted.", "success")
        return redirect(url_for("profile"))
    return render_template("delete_expense.html", expense=expense)


@app.route("/terms")
def terms():
    return render_template("terms.html")


@app.route("/privacy")
def privacy():
    return render_template("privacy.html")


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", port=5001)
