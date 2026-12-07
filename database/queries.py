"""Read helpers for the profile page. No Flask imports."""

from datetime import datetime

from database.db import get_db


def get_user_by_id(user_id):
    """Return a dict (name, email, member_since) for the user, or None."""
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT name, email, created_at FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    created = datetime.fromisoformat(row["created_at"])
    return {
        "name": row["name"],
        "email": row["email"],
        "member_since": created.strftime("%B %Y"),
    }


def _date_filter(date_from, date_to):
    """Return (sql, params) for an inclusive range; empty unless both are given."""
    if date_from and date_to:
        return " AND date BETWEEN ? AND ?", (date_from, date_to)
    return "", ()


# Transaction history
def get_recent_transactions(user_id, limit=10, date_from=None, date_to=None):
    """Return up to `limit` dicts (id, date, description, category, amount)."""
    date_sql, date_params = _date_filter(date_from, date_to)
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT id, date, COALESCE(description, '') AS description, "
            "category, amount FROM expenses WHERE user_id = ?"
            + date_sql
            + " ORDER BY date DESC, id DESC LIMIT ?",
            (user_id, *date_params, limit),
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


# Single expense
def get_expense_by_id(expense_id, user_id):
    """Return the user's expense as a dict, or None if they have no such id.

    The keys are id, amount, category, date and description.
    """
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT id, amount, category, date, description FROM expenses "
            "WHERE id = ? AND user_id = ?",
            (expense_id, user_id),
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


# Summary stats
def get_summary_stats(user_id, date_from=None, date_to=None):
    """Return a dict (total_spent, transaction_count, top_category)."""
    date_sql, date_params = _date_filter(date_from, date_to)
    conn = get_db()
    try:
        totals = conn.execute(
            "SELECT COALESCE(SUM(amount), 0) AS total_spent, "
            "COUNT(*) AS transaction_count FROM expenses WHERE user_id = ?"
            + date_sql,
            (user_id, *date_params),
        ).fetchone()
        top = conn.execute(
            "SELECT category FROM expenses WHERE user_id = ?"
            + date_sql
            + " GROUP BY category ORDER BY SUM(amount) DESC, category ASC LIMIT 1",
            (user_id, *date_params),
        ).fetchone()
    finally:
        conn.close()
    return {
        "total_spent": totals["total_spent"],
        "transaction_count": totals["transaction_count"],
        "top_category": top["category"] if top else "—",
    }


# Category breakdown
def get_category_breakdown(user_id, date_from=None, date_to=None):
    """Return a list of dicts (name, amount, pct), largest first."""
    date_sql, date_params = _date_filter(date_from, date_to)
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT category, SUM(amount) AS amount FROM expenses "
            "WHERE user_id = ?"
            + date_sql
            + " GROUP BY category ORDER BY SUM(amount) DESC, category ASC",
            (user_id, *date_params),
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        return []
    total = sum(row["amount"] for row in rows)
    breakdown = [
        {
            "name": row["category"],
            "amount": row["amount"],
            "pct": round(row["amount"] * 100 / total),
        }
        for row in rows
    ]
    # The largest category absorbs the rounding remainder.
    breakdown[0]["pct"] += 100 - sum(item["pct"] for item in breakdown)
    return breakdown
