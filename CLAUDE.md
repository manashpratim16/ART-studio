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
- `load_user` runs before every request and sets `g.user` (`id` and `name`, or `None`), which `base.html` uses to choose the header links. Every user has the same profile picture, drawn by `templates/_avatar.html`.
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
- All styles are in `static/style.css`, with the site colours and width as variables in `:root`.
- `static/smoke.js` animates the smoke on the landing page hero with WebGL, and `static/viewer.js` is the full-screen artwork viewer. Both are optional enhancements: without them the still image shows, or the link opens the large picture. Keep those fallbacks working.
- `first project html.html` and `vellora-all-code.md` are not used by the app. The first is an early static draft and the second is a copy of the code, so make changes in the real source files.
