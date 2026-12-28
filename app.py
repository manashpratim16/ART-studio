import re
import secrets
import sqlite3
from pathlib import Path

from flask import Flask, abort, g, redirect, render_template, request, session, url_for
from flask_wtf import CSRFProtect
from werkzeug.security import check_password_hash, generate_password_hash

from artists import ARTISTS

MIN_PASSWORD_LENGTH = 8

app = Flask(__name__)
instance = Path(app.instance_path)
instance.mkdir(exist_ok=True)


def load_secret_key():
    """Create the key that signs sessions once, then reuse it."""
    path = instance / "secret_key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    return path.read_text()


app.config.update(
    SECRET_KEY=load_secret_key(),
    DATABASE=str(instance / "vellora.db"),
    SESSION_COOKIE_SAMESITE="Lax",
    MAX_CONTENT_LENGTH=64 * 1024,
)
CSRFProtect(app)  # every POST form must include csrf_token()


# ---------- Database ----------

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    with app.app_context():
        get_db().execute(
            """CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )


init_db()


# ---------- Accounts ----------

@app.before_request
def load_user():
    g.user = None
    if "user_id" in session:
        g.user = get_db().execute(
            "SELECT id, name FROM users WHERE id = ?", (session["user_id"],)
        ).fetchone()


def start_session(user_id):
    session.clear()
    session["user_id"] = user_id


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if g.user:
        return redirect(url_for("home"))
    if request.method == "GET":
        return render_template("signup.html")

    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")

    error = None
    if not name or len(name) > 80:
        error = "Enter your name, using 80 characters or fewer."
    elif len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        error = "Enter a valid email address."
    elif len(password) < MIN_PASSWORD_LENGTH:
        error = f"Use a password with at least {MIN_PASSWORD_LENGTH} characters."
    else:
        db = get_db()
        try:
            with db:
                user_id = db.execute(
                    "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
                    (name, email, generate_password_hash(password)),
                ).lastrowid
        except sqlite3.IntegrityError:
            error = "That email already has an account. Log in instead."
        else:
            start_session(user_id)
            return redirect(url_for("home"))

    return render_template("signup.html", error=error, name=name, email=email), 400


@app.route("/signin", methods=["GET", "POST"])
def signin():
    if g.user:
        return redirect(url_for("home"))
    if request.method == "GET":
        return render_template("signin.html")

    email = request.form.get("email", "").strip().lower()
    user = get_db().execute(
        "SELECT id, password_hash FROM users WHERE email = ?", (email,)
    ).fetchone()
    if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
        start_session(user["id"])
        return redirect(url_for("home"))

    # The same message for both cases, so it doesn't reveal who has an account
    error = "That email and password don't match."
    return render_template("signin.html", error=error, email=email), 400


@app.post("/signout")
def signout():
    session.clear()
    return redirect(url_for("home"))


# ---------- Pages ----------

@app.route("/")
def home():
    return render_template("index.html", artists=ARTISTS)


@app.route("/artists/<slug>")
def artist_page(slug):
    for i, artist in enumerate(ARTISTS):
        if artist["slug"] == slug:
            return render_template(
                "artist.html",
                artist=artist,
                previous=ARTISTS[i - 1],
                next=ARTISTS[(i + 1) % len(ARTISTS)],
            )
    abort(404)


if __name__ == "__main__":
    app.run(debug=True, port=5002)
