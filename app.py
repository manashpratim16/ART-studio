import json
import re
import secrets
import sqlite3
from datetime import timedelta
from pathlib import Path

from authlib.common.errors import AuthlibBaseError
from authlib.integrations.flask_client import OAuth
from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from flask_wtf import CSRFProtect
from joserfc.errors import JoseError
from requests import RequestException
from werkzeug.security import check_password_hash, generate_password_hash

from artists import ARTISTS

MIN_PASSWORD_LENGTH = 8
MEDIUMS = ["Acrylic", "Oil", "Watercolour", "Digital", "Sketch", "Mixed media", "Other"]
MAX_PRICE = 1_000_000_000  # rupees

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
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    MAX_CONTENT_LENGTH=64 * 1024,
)
CSRFProtect(app)  # every POST form must include csrf_token()


def load_google_client():
    """Read the client file downloaded from Google Cloud, if it has been added."""
    path = instance / "google_client.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8")).get("web", {})


google_client = load_google_client()
oauth = OAuth(app)
oauth.register(
    "google",
    client_id=google_client.get("client_id"),
    client_secret=google_client.get("client_secret"),
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile", "timeout": 10},
)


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
        db = get_db()
        db.execute(
            """CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        # Google's permanent id for the person. It is empty for password-only accounts.
        if "google_sub" not in [row["name"] for row in db.execute("PRAGMA table_info(users)")]:
            db.execute("ALTER TABLE users ADD COLUMN google_sub TEXT")
        if "is_admin" not in [row["name"] for row in db.execute("PRAGMA table_info(users)")]:
            db.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
        db.execute(
            """CREATE TABLE IF NOT EXISTS logins (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users (id),
                method TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                artist_name TEXT NOT NULL,
                email TEXT NOT NULL,
                portfolio TEXT NOT NULL,
                title TEXT NOT NULL,
                medium TEXT NOT NULL,
                dimensions TEXT NOT NULL,
                price INTEGER NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS users_google_sub ON users (google_sub)")
        db.commit()


init_db()


def valid_email(email):
    return len(email) <= 254 and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)


# ---------- Accounts ----------

@app.before_request
def load_user():
    g.user = None
    if "user_id" in session:
        g.user = get_db().execute(
            "SELECT id, name, is_admin FROM users WHERE id = ?", (session["user_id"],)
        ).fetchone()


def start_session(user_id, method):
    """Log the user in and add it to the login history."""
    with get_db() as db:
        db.execute("INSERT INTO logins (user_id, method) VALUES (?, ?)", (user_id, method))
    session.clear()
    session["user_id"] = user_id
    session.permanent = True  # stay logged in after the browser closes


@app.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for("home"))
    if request.method == "GET":
        return render_template("register.html")

    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    confirm = request.form.get("confirm_password", "")

    error = None
    if not (name and email and password and confirm):
        error = "Fill in every field."
    elif len(name) > 80:
        error = "Use a name with 80 characters or fewer."
    elif not valid_email(email):
        error = "Enter a valid email address."
    elif len(password) < MIN_PASSWORD_LENGTH:
        error = f"Use a password with at least {MIN_PASSWORD_LENGTH} characters."
    elif password != confirm:
        error = "Passwords don't match."
    else:
        db = get_db()
        try:
            with db:
                db.execute(
                    "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
                    (name, email, generate_password_hash(password)),
                )
        except sqlite3.IntegrityError:
            error = "Email already registered"
        else:
            flash("Account created. You can log in now.", "success")
            return redirect(url_for("login"))

    return render_template("register.html", error=error, name=name, email=email), 400


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("home"))
    if request.method == "GET":
        return render_template("login.html")

    # People can type their email or their name. Names aren't unique, so a name
    # only works while one account has it; everyone else needs their email.
    email = request.form.get("email", "").strip()
    column = "email" if "@" in email else "name"
    matches = get_db().execute(
        f"SELECT id, password_hash FROM users WHERE {column} = ? COLLATE NOCASE LIMIT 2",
        (email,),
    ).fetchall()
    user = matches[0] if len(matches) == 1 else None
    if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
        link = session.get("google_link")
        if link and link["user_id"] == user["id"]:
            with get_db() as db:
                db.execute(
                    "UPDATE users SET google_sub = ? WHERE id = ? AND google_sub IS NULL",
                    (link["sub"], user["id"]),
                )
        start_session(user["id"], "Password")
        return redirect(url_for("account"))

    # The same message for both cases, so it doesn't reveal who has an account
    flash("Invalid email or password.", "error")
    return render_template("login.html", email=email), 400


def google_failed(message="Google login didn't work. Please try again."):
    flash(message, "error")
    return redirect(url_for("login"))


@app.route("/login/google")
def google_login():
    if g.user:
        return redirect(url_for("home"))
    if not google_client:
        return google_failed("Google login isn't set up yet.")
    try:
        return oauth.google.authorize_redirect(
            url_for("google_callback", _external=True), prompt="select_account"
        )
    except (AuthlibBaseError, RequestException):
        app.logger.exception("Could not start Google login")
        return google_failed()


@app.route("/login/google/callback")
def google_callback():
    if not google_client:
        return google_failed("Google login isn't set up yet.")
    try:
        info = oauth.google.authorize_access_token().get("userinfo") or {}
    except (AuthlibBaseError, JoseError, RequestException) as error:
        app.logger.warning("Google login failed: %s", error)
        return google_failed()
    if not (info.get("sub") and info.get("email") and info.get("email_verified") is True):
        return google_failed("Google hasn't verified that email address.")

    sub, email = info["sub"], info["email"].strip().lower()
    db = get_db()
    user = db.execute("SELECT id FROM users WHERE google_sub = ?", (sub,)).fetchone()
    if user:
        start_session(user["id"], "Google")
        return redirect(url_for("account"))

    # Sign-up doesn't verify emails, so someone else could have registered this
    # one. Connect the two only after a login with that account's password.
    user = db.execute("SELECT id, google_sub FROM users WHERE email = ?", (email,)).fetchone()
    if user:
        if user["google_sub"]:
            return google_failed("That email is connected to a different Google account.")
        session["google_link"] = {"user_id": user["id"], "sub": sub}
        return google_failed(
            "You already have an account with this email. "
            "Log in with your password once to connect Google."
        )

    name = (info.get("name") or email.split("@")[0]).strip()[:80]
    try:
        with db:
            # An empty hash never matches, so this account has no password login
            user_id = db.execute(
                "INSERT INTO users (name, email, password_hash, google_sub) VALUES (?, ?, '', ?)",
                (name, email, sub),
            ).lastrowid
    except sqlite3.IntegrityError:  # the same person finished twice at once
        return google_failed()
    start_session(user_id, "Google")
    return redirect(url_for("account"))


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))


def account_page(form=None, error=None):
    """The profile, with the form for selling an artwork below it."""
    user = get_db().execute(
        "SELECT name, email, date(created_at) AS joined FROM users WHERE id = ?",
        (g.user["id"],),
    ).fetchone()
    if form is None:
        form = {"artist_name": user["name"], "email": user["email"]}
    return render_template(
        "account.html", user=user, form=form, error=error, mediums=MEDIUMS, max_price=MAX_PRICE
    )


@app.route("/account")
def account():
    if not g.user:
        return redirect(url_for("login"))
    return account_page()


@app.route("/admin")
def admin():
    if not g.user:
        return redirect(url_for("login"))
    if not g.user["is_admin"]:
        abort(404)
    db = get_db()
    users = db.execute(
        """SELECT name, email, datetime(users.created_at, 'localtime') AS joined,
                  google_sub IS NOT NULL AS google, COUNT(logins.id) AS logins,
                  datetime(MAX(logins.created_at), 'localtime') AS last_login
           FROM users LEFT JOIN logins ON logins.user_id = users.id
           GROUP BY users.id ORDER BY users.id DESC"""
    ).fetchall()
    logins = db.execute(
        """SELECT name, email, method, datetime(logins.created_at, 'localtime') AS at
           FROM logins JOIN users ON users.id = logins.user_id
           ORDER BY logins.id DESC LIMIT 100"""
    ).fetchall()
    submissions = db.execute(
        "SELECT *, datetime(created_at, 'localtime') AS at FROM submissions ORDER BY id DESC"
    ).fetchall()
    return render_template("admin.html", users=users, logins=logins, submissions=submissions)


# ---------- Pages ----------

@app.route("/")
def home():
    return render_template("index.html", artists=ARTISTS)


@app.route("/sell-art", methods=["GET", "POST"])
def sell_art():
    if not g.user:
        return redirect(url_for("login"))
    if request.method == "GET":
        return redirect(url_for("account", _anchor="sell-art"))

    limits = {"artist_name": 80, "email": 254, "portfolio": 300, "title": 150,
              "medium": 20, "dimensions": 100, "price": 10}
    form = {field: request.form.get(field, "").strip() for field in limits}

    error = None
    if not all(value for field, value in form.items() if field != "portfolio"):
        error = "Fill in every field except the optional link."
    elif any(len(form[field]) > limit for field, limit in limits.items()):
        error = "One of your answers is too long."
    elif not valid_email(form["email"]):
        error = "Enter a valid email address."
    elif form["medium"] not in MEDIUMS:
        error = "Choose a medium from the list."
    elif not re.fullmatch(r"[0-9]+", form["price"]) or not 1 <= int(form["price"]) <= MAX_PRICE:
        error = "Enter the price as a whole number of rupees, such as 5000."
    if error:
        return account_page(form, error), 400

    with get_db() as db:
        db.execute(
            """INSERT INTO submissions (artist_name, email, portfolio, title, medium, dimensions, price)
               VALUES (:artist_name, :email, :portfolio, :title, :medium, :dimensions, :price)""",
            {**form, "price": int(form["price"])},
        )
    flash("Thank you! We've received your artwork details.", "success")
    return redirect(url_for("account", _anchor="sell-art"))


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
