import calendar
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

from database.db import create_user, get_user_by_email, init_db, seed_db
from database.queries import (
    get_category_breakdown,
    get_recent_transactions,
    get_summary_stats,
    get_user_by_id,
)

app = Flask(__name__)
# Development-only key, signs the session cookie. Replace before deploying.
app.secret_key = "spendly-dev-secret-key"

with app.app_context():
    init_db()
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
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("login"))
    user = get_user_by_id(user_id)
    if user is None:
        # Stale session: clear it, or /login and /profile redirect forever.
        session.clear()
        return redirect(url_for("login"))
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
    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("login"))
    if get_user_by_id(user_id) is None:
        # Stale session: clear it, or /login and /analytics redirect forever.
        session.clear()
        return redirect(url_for("login"))
    return render_template("analytics.html")


@app.route("/terms")
def terms():
    return render_template("terms.html")


@app.route("/privacy")
def privacy():
    return render_template("privacy.html")


# ------------------------------------------------------------------ #
# Placeholder routes — students will implement these                  #
# ------------------------------------------------------------------ #

@app.route("/expenses/add")
def add_expense():
    return "Add expense — coming in Step 7"


@app.route("/expenses/<int:id>/edit")
def edit_expense(id):
    return "Edit expense — coming in Step 8"


@app.route("/expenses/<int:id>/delete")
def delete_expense(id):
    return "Delete expense — coming in Step 9"


if __name__ == "__main__":
    app.run(debug=True, port=5001)
