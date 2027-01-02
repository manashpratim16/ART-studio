# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Vellora is a website about art and artists: a landing page, a page for each of twelve artists with their top five works, and user accounts. It uses Flask, Jinja templates, SQLite and plain CSS/JS.

## Commands

Run from the repository root (PowerShell):

```powershell
python -m venv venv
venv\Scripts\python -m pip install -r requirements.txt
venv\Scripts\python app.py        # dev server with reload, http://localhost:5002
```

There are no tests, linter or build step.

## Architecture

- `app.py` holds the configuration, database access and every route.
- Importing `app.py` has side effects: it creates `instance/`, `instance/secret_key` and the `users` table in `instance/vellora.db`. `instance/` is gitignored. The table is made with `CREATE TABLE IF NOT EXISTS`, so changing its columns does not update an existing database.
- `load_user` runs before every request and sets `g.user` (`id` and `name`, or `None`), which `base.html` uses to choose the header links. The header shows the user's photo, or the picture in `templates/_avatar.html`.
- `submissions.status` is `review`, `available`, `reserved` or `sold`, set on `/admin`. All but `review` are public. `/account` and `/profile/<id>` share `profile_page()`; a profile is public only once it has a public artwork, and visitors must never see emails or artworks under review.
- `users.featured_id` is the artwork at the top of a profile, chosen with the Feature button on `/account`. `profile_page()` ignores it unless that artwork is public. It never loads the email; that is shown only on `/account/edit`.
- Uploaded photos are re-encoded and saved in `instance/uploads/`. The rules in `sell_errors()` are repeated in `static/sell.js`, so change both together.
- `interests` holds buyers' "I'm interested" requests, sent from `/artworks/<id>/interest` without needing an account and listed on `/admin`. Only available artworks accept them, and nobody is emailed.
- The repository is public. The owner's name, contact email and UPI ID are in `instance/site.json` (`owner_name`, `contact_email`, `upi_id`), never in the code. Without `upi_id` the Buy button is hidden.
- `orders` follow `ORDER_STATUSES`; `ORDER_ACTIONS` is every step an admin can take on `/admin`. Placing an order sets the artwork to `reserved`, delivery makes it `sold` and cancelling releases it, so `set_status()` refuses an artwork with an open order. Payment is by UPI to `UPI_ID` and checked by hand; nothing confirms it automatically.
- `POLICIES` lists the policy pages linked in the footer; each is `templates/policies/<slug>.html`, extending `policy.html`. They describe what the app stores and shows, so update them (and `POLICIES_UPDATED`) when that changes.
- `CSRFProtect` covers the whole app, so every POST form must include `csrf_token()`.

## Artist content

Artists are not in the database. They are the `ARTISTS` list in `artists.py`, whose order is the page order and the previous/next order. The docstring there describes the fields. Points that span several files:

- `slug` is both the URL (`/artists/<slug>`) and the portrait name (`static/images/artists/<slug>.jpg`).
- `made`, `why`, `story` and all `credit` fields are rendered with `|safe`, so they must contain only trusted HTML. Other fields are escaped.
- A painting with `image` needs that file in `static/images/paintings/`, plus its `width` and `height`. If it also has `large` (`[width, height]`), a file of the same name must exist in `static/images/paintings/large/`.
- A painting without `image` is shown as a framed panel and needs a `link`. This is used for works still in copyright; don't add pictures of those without checking the rights.
- `artist.html` looks only at an artist's first painting to decide whether to load the zoom viewer (`large`) and which picture note to show (`image`), so keep these consistent across an artist's paintings.
- Image credits also appear in `#artists-credits` in `index.html`; update them when changing a portrait.

## Templates and styling

- Pages extend `templates/base.html`, which has the blocks `title`, `content` and `scripts`.
- `templates/_components.html` has the shared button, section title and artwork card macros. Pages set `body_class` to `home` or `paper` for the light brand styles (Anton and DM Sans, served from `static/fonts`).
- The hero headline is sized in CSS to reach the smoke in `hero.png` but never his face, and a soft shade behind the words keeps them readable; check both at several window sizes after changing the text, font or image.
- All styles are in `static/style.css`, with every colour defined as a variable at the top: a palette, then dark, light and yellow sets that sections pick from. Use the role names (`--page`, `--text`, `--line`, `--button`) in rules, not fixed colours.
- `static/smoke.js` animates the smoke on the landing page hero with WebGL, and `static/viewer.js` is the full-screen artwork viewer. Both are optional enhancements: without them the still image shows, or the link opens the large picture. Keep those fallbacks working.
- `first project html.html` and `vellora-all-code.md` are not used by the app. The first is an early static draft and the second is a copy of the code, so make changes in the real source files.
