# Spec: Delete Expense

## Overview
Step 9 lets a logged-in user remove an expense they no longer want, completing
the add / edit / delete cycle. The `/expenses/<id>/delete` stub becomes a
GET + POST handler: GET shows a confirmation page with the expense's details and
changes nothing, and POST deletes the row and redirects to the profile page. Each
row in the profile transaction table gains a "Delete" link next to "Edit". A
confirmation page is used rather than a JavaScript popup, so a delete can never
happen from simply following a link, and it works with JavaScript off. A user may
only delete their own expenses.

## Depends on
- Step 1: Database setup (`expenses` table, `get_db()`)
- Step 3: Login / Logout (`session["user_id"]`)
- Step 5: Backend connection (transaction table fed by `get_recent_transactions`)
- Step 8: Edit Expense (`get_expense_by_id`, `MAX_EXPENSE_ID`, the "Actions"
  column)

## Routes
No new URL paths. The existing stub is upgraded:
- `GET /expenses/<int:id>/delete` — render the confirmation page — logged-in
- `POST /expenses/<int:id>/delete` — delete the expense — logged-in

## Database changes
No database changes.

New helper:
- `database/db.py`: `delete_expense_by_id(expense_id, user_id)` — deletes that
  user's row and returns the number of rows deleted. The name differs from the
  `delete_expense` route function so the import is not shadowed.

The confirmation page reads the expense with the existing
`get_expense_by_id(expense_id, user_id)` in `database/queries.py`.

## Templates
- **Create:** `templates/delete_expense.html`
  - Same card layout as `edit_expense.html`
  - Shows the expense's date, description, category and amount (₹, two decimals)
  - Says that deleting cannot be undone
  - A POST form to `url_for('delete_expense', id=...)` with a "Delete Expense"
    button
  - A "Cancel" link to `url_for('profile')`
- **Modify:** `templates/profile.html`
  - In the existing "Actions" cell, add a "Delete" link after "Edit" using
    `url_for('delete_expense', id=transaction.id)`
  - Leave the other four columns and their markup unchanged

## Files to change
- `app.py` — implement `delete_expense()`, move it out of the placeholder section
  (remove the section header, as no stubs remain), import
  `delete_expense_by_id`
- `database/db.py` — add `delete_expense_by_id()`
- `templates/profile.html` — add the Delete link
- `static/css/profile.css` — style the Delete link and the confirmation page,
  using `--danger` and `--danger-light`
- `tests/test_edit_expense.py` — two tests expect "Edit" to be the only row
  action; update `test_profile_each_row_has_its_own_edit_link` and
  `test_profile_actions_is_the_last_column` to allow the Delete link
- `CLAUDE.md` — update the route table for `GET` and `POST /expenses/<id>/delete`

## Files to create
- `templates/delete_expense.html`
- `tests/test_delete_expense.py`

## New dependencies
No new dependencies.

## Rules for implementation
- No SQLAlchemy or ORMs
- Parameterised queries only
- Passwords hashed with werkzeug (no changes to auth in this step)
- Use CSS variables — never hardcode hex values
- All templates extend `base.html`
- No inline styles
- No JavaScript is needed for this step
- Use `url_for()` for every internal link
- DB logic stays in `database/`; routes go in `app.py`
- GET must never change the database
- Signed-out visitors are redirected to `/login` for both GET and POST
- The helper must filter on `id` **and** `user_id`
- An expense that does not exist, or belongs to another user, returns
  `abort(404)` for both GET and POST, so ids of other users are not revealed.
  This includes a repeat POST for an already deleted expense
- Bound the id in the route with `int(max=MAX_EXPENSE_ID)`, as `edit_expense`
  does
- Take `user_id` from the session only, never from the form
- On success, flash "Expense deleted." and redirect to `url_for("profile")`
- Currency displays as ₹

## Out of scope
- CSRF tokens. No form in the app has them yet; they should be added to all
  forms in one separate change
- Undo, soft delete and bulk delete
- Keeping the profile date filter after the redirect (add and edit do not either)

## Definition of done
- [ ] Each row in the profile transaction table has "Edit" and "Delete" links
- [ ] Clicking "Delete" shows a confirmation page with that expense's date,
      description, category and amount, and nothing is deleted yet
- [ ] "Cancel" returns to the profile page with the expense still listed
- [ ] Clicking "Delete Expense" redirects to `/profile`, shows
      "Expense deleted." and the row is gone
- [ ] Total spent, transaction count, top category and the category breakdown
      reflect the deletion
- [ ] Other expenses are unchanged
- [ ] Deleting the last expense shows ₹0.00 and 0 transactions without errors
- [ ] An expense with no description can be viewed on the confirmation page and
      deleted
- [ ] Visiting or posting to the delete URL while signed out redirects to
      `/login` and deletes nothing
- [ ] The delete URL of another user's expense, of an id that does not exist, or
      of an already deleted expense returns 404
- [ ] `pytest` passes
