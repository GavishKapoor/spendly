# CLAUDE.md

## Project overview

Spendly is a lightweight personal expense tracker built with Flask and SQLite.

---

## Architecture
```
spendly/
├── app.py              # All routes — single file, no blueprints
├── database/
│   ├── db.py           # SQLite helpers: get_db(), init_db(), seed_db()
│   └── queries.py      # Read query helpers for the profile page
├── templates/
│   ├── base.html       # Shared layout — all templates must extend this
│   └── *.html          # One template per page
├── static/
│   ├── css/
│   │   ├── style.css       # Global styles
│   │   └── landing.css     # Landing-page-only styles
│   └── js/
│       └── main.js         # Vanilla JS only
└── requirements.txt
```

**Where things belong:**
- New routes → `app.py` only, no blueprints
- DB logic → `database/` only, never inline in routes: connection, schema, seed and auth helpers in `db.py`; read query helpers in `queries.py`
- New pages → new `.html` file extending `base.html`
- Page-specific styles → new `.css` file, not inline `<style>` tags

---

## Code style

- Python: PEP 8, snake_case for all variables and functions
- Templates: Jinja2 with `url_for()` for every internal link — never hardcode URLs
- Route functions: one responsibility only — fetch data, render template, done
- DB queries: always use parameterized queries (`?` placeholders) — never f-strings in SQL
- Error handling: use `abort()` for HTTP errors, not bare `return "error string"`

---

## Tech constraints

- **Flask only** — no FastAPI, no Django, no other web frameworks
- **SQLite only** — no PostgreSQL, no SQLAlchemy ORM, no external DB
- **Vanilla JS only** — no React, no jQuery, no npm packages
- **No new pip packages** — work within `requirements.txt` as-is unless explicitly told otherwise
- Python 3.10+ assumed — f-strings and `match` statements are fine

---

## Subagent Policy
- Always use a builtin explore subagent for codebase exploration 
  before implementing any new feature
- Always use a subagent to verify test results 
  after any implementation
- When asked to plan, delegate codebase research 
  to a subagent before presenting the plan
- always use a builtin plan subagent in plan mode

---

## Commands
```bash
# Setup
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt

# Run dev server (port 5001)
python app.py

# Run all tests
pytest

# Run a specific test file
pytest tests/test_foo.py

# Run a specific test by name
pytest -k "test_name"

# Run tests with output visible
pytest -s
```

---

## Implemented vs stub routes

| Route | Status |
|---|---|
| `GET /` | Implemented — renders `landing.html` |
| `GET /register` | Implemented — renders `register.html` |
| `GET /login` | Implemented — renders `login.html` |
| `POST /login` | Implemented — signs the user in and redirects to `/profile`; signed-in visitors to `/login` or `/register` are sent there too |
| `GET /logout` | Implemented — clears the session and redirects to `/` |
| `GET /profile` | Implemented — renders `profile.html` with the signed-in user's data; redirects to `/login` when signed out or when the user no longer exists |
| `GET /expenses/add` | Implemented — renders `add_expense.html`; redirects to `/login` when signed out |
| `POST /expenses/add` | Implemented — validates, saves via `insert_expense()` in `db.py`, redirects to `/profile` |
| `GET /expenses/<id>/edit` | Implemented — renders `edit_expense.html` pre-filled; redirects to `/login` when signed out; 404 unless the expense is the user's own |
| `POST /expenses/<id>/edit` | Implemented — validates, saves via `update_expense()` in `db.py`, redirects to `/profile` |
| `GET /expenses/<id>/delete` | Implemented — renders `delete_expense.html` to confirm and changes nothing; redirects to `/login` when signed out; 404 unless the expense is the user's own |
| `POST /expenses/<id>/delete` | Implemented — deletes via `delete_expense_by_id()` in `db.py`, redirects to `/profile`; same sign-in and 404 rules |

**Do not implement a stub route unless the active task explicitly targets that step.**

---

## Warnings and things to avoid

- **Never use raw string returns for stub routes** once a step is implemented — always render a template
- **Never hardcode URLs** in templates — always use `url_for()`
- **Never put DB logic in route functions** — it belongs in `database/` (`db.py` or `queries.py`)
- **Never install new packages** mid-feature without flagging it — keep `requirements.txt` in sync
- **Never use JS frameworks** — the frontend is intentionally vanilla
- **`database/db.py` implements `get_db()`, `init_db()`, `seed_db()`** (Step 1) — DB file is `expense_tracker.db` in the project root (gitignored); demo login `demo@spendly.com` / `demo123`
- **FK enforcement is manual** — SQLite foreign keys are off by default; `get_db()` must run `PRAGMA foreign_keys = ON` on every connection
- The app runs on **port 5001**, not the Flask default 5000 — don't change this