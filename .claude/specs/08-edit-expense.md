# Spec: Edit Expense

## Overview
Step 8 lets a logged-in user correct an expense they have already saved. The
`/expenses/<id>/edit` stub becomes a GET + POST handler: GET shows a form
pre-filled with the stored values, and POST validates the changes with the same
rules as Add Expense, updates the row and redirects to the profile page. Each row
in the profile transaction table gains an "Edit" link. This follows Step 7
(creating expenses) and comes before Step 9 (deleting them). A user may only
view or change their own expenses.

## Depends on
- Step 1: Database setup (`expenses` table, `get_db()`)
- Step 3: Login / Logout (`session["user_id"]`)
- Step 5: Backend connection (transaction table fed by `get_recent_transactions`)
- Step 7: Add Expense (`_validate_expense_form`, `EXPENSE_FIELDS`,
  `CATEGORIES`, `MAX_DESCRIPTION_LENGTH`)

## Routes
No new URL paths. The existing stub is upgraded:
- `GET /expenses/<int:id>/edit` — render the pre-filled edit form — logged-in
- `POST /expenses/<int:id>/edit` — validate and update the expense — logged-in

## Database changes
No database changes. The `expenses` table already has every column needed.

New helpers:
- `database/queries.py`: `get_expense_by_id(expense_id, user_id)` — returns a
  dict (`id`, `amount`, `category`, `date`, `description`), or `None` if no
  expense with that id belongs to that user
- `database/db.py`: `update_expense(expense_id, user_id, amount, category,
  expense_date, description)` — updates that user's row and returns the number
  of rows changed

`get_recent_transactions` must also return each expense's `id`, so the profile
page can build the edit links.

## Templates
- **Create:** `templates/edit_expense.html`
  - Same layout and fields as `add_expense.html`
  - Form posts to `url_for('edit_expense', id=...)`
  - Submit button "Save Changes" and a "Cancel" link to `url_for('profile')`
  - Shows flashed validation errors and keeps the submitted values
- **Modify:** `templates/profile.html`
  - Add an "Actions" column as the **last** column of the transaction table, with
    an "Edit" link per row using `url_for('edit_expense', id=transaction.id)`
  - Leave the existing four columns and their markup unchanged

## Files to change
- `app.py` — implement `edit_expense()`, move it out of the placeholder section,
  import the two new helpers
- `database/db.py` — add `update_expense()`
- `database/queries.py` — add `get_expense_by_id()`; add `id` to
  `get_recent_transactions()`
- `templates/profile.html` — add the Actions column
- `static/css/profile.css` — style the edit link
- `tests/test_backend_connection.py` — it asserts the exact keys of a
  transaction dict; add `id` to the expected set
- `CLAUDE.md` — update the route table for `GET` and `POST /expenses/<id>/edit`

## Files to create
- `templates/edit_expense.html`
- `tests/test_edit_expense.py`

## New dependencies
No new dependencies.

## Rules for implementation
- No SQLAlchemy or ORMs
- Parameterised queries only
- Passwords hashed with werkzeug (no changes to auth in this step)
- Use CSS variables — never hardcode hex values
- All templates extend `base.html`
- No inline styles
- Use `url_for()` for every internal link
- DB logic stays in `database/`; routes go in `app.py`
- Signed-out visitors are redirected to `/login` for both GET and POST
- Both helpers must filter on `id` **and** `user_id`
- An expense that does not exist, or belongs to another user, returns
  `abort(404)` for both GET and POST, so ids of other users are not revealed
- Take `user_id` from the session only, never from the form
- Reuse `_validate_expense_form()`; do not duplicate the validation rules
- On a validation error, re-render the form with the message and the submitted
  values, and leave the row unchanged
- A blank description is stored as `NULL`
- Updating must not change `id`, `user_id` or `created_at`
- On success, flash "Expense updated." and redirect to `url_for("profile")`
- Show the stored amount with two decimal places in the form
- Currency displays as ₹
- Do not implement the delete route (Step 9)

## Definition of done
- [ ] Each row in the profile transaction table has an "Edit" link
- [ ] Clicking it shows a form pre-filled with that expense's amount, category,
      date and description
- [ ] Saving valid changes redirects to `/profile`, shows "Expense updated." and
      the row shows the new values
- [ ] Total spent, top category and the category breakdown reflect the change
- [ ] Editing does not change the number of transactions
- [ ] Clearing the description saves successfully
- [ ] A missing, zero or non-numeric amount, an invalid category, an invalid date
      or a description over 200 characters re-renders the form with an error and
      changes nothing
- [ ] "Cancel" returns to the profile page without changing anything
- [ ] Visiting the edit URL while signed out redirects to `/login`
- [ ] Visiting the edit URL of another user's expense, or of an id that does not
      exist, returns 404
- [ ] `pytest` passes
