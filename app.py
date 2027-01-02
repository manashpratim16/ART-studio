import json
import re
import secrets
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote, urlencode, urljoin, urlsplit

import segno
from authlib.common.errors import AuthlibBaseError
from authlib.integrations.flask_client import OAuth
from flask import (
    Flask, abort, flash, g, redirect, render_template, request, send_from_directory, session, url_for
)
from flask_wtf import CSRFProtect
from flask_wtf.csrf import CSRFError
from joserfc.errors import JoseError
from PIL import Image, ImageOps
from requests import RequestException
from werkzeug.security import check_password_hash, generate_password_hash

from artists import ARTISTS

MIN_PASSWORD_LENGTH = 8
MEDIUMS = ["Acrylic", "Oil", "Watercolour", "Digital", "Sketch", "Mixed media", "Other"]
MAX_PRICE = 1_000_000_000  # rupees
MAX_PHOTO_MB = 10

# An admin sets the status. Only artworks in PUBLIC_STATUSES are shown to visitors.
STATUSES = {"review": "Under review", "available": "Available", "reserved": "Reserved", "sold": "Sold"}
PUBLIC_STATUSES = ("available", "reserved", "sold")

# What artists are promised on the Sell Your Art pages
COMMISSION_PERCENT = 10
REVIEW_DAYS = 3
PAYOUT_METHOD = "UPI"
MAX_PHOTO_PIXELS = 60_000_000  # a small file can still unpack into a huge picture

# The policy pages, in footer order. Each has a template of the same name in templates/policies.
POLICIES = {
    "privacy": "Privacy Policy",
    "terms": "Terms & Conditions",
    "selling": "Selling Policy",
    "refunds": "Delivery & Refunds",
    "cookies": "Cookie Policy",
    "copyright": "Copyright Policy",
}
POLICIES_UPDATED = "2 January 2027"  # change this when the text of a policy changes

# Buying. Payments go to UPI_ID and an admin checks each one by hand.
REPORT_DAYS = 3  # how long a buyer has to report a damaged artwork
MAX_UNPAID_ORDERS = 2  # each one keeps an artwork reserved
ORDER_LIMITS = {"name": 80, "phone": 30, "address": 500, "pincode": 6}
ORDER_STATUSES = {
    "quote": "Waiting for the courier charge",
    "payment": "Ready to pay",
    "checking": "Checking your payment",
    "paid": "Paid",
    "picked_up": "On its way",
    "delivered": "Delivered",
    "cancelled": "Cancelled",
}
# What an admin can do: the button, the statuses it works from, the new one, and the artwork's new status
ORDER_ACTIONS = {
    "quote": ("Send total to buyer", ("quote",), "payment", None),
    "confirm": ("Payment received", ("checking",), "paid", None),
    "not_found": ("Payment not found", ("checking",), "payment", None),
    "picked_up": ("Picked up, artist paid", ("paid",), "picked_up", None),
    "delivered": ("Delivered", ("picked_up",), "delivered", "sold"),
    "cancel": ("Cancel order", ("quote", "payment", "checking", "paid", "picked_up"), "cancelled", "available"),
}

app = Flask(__name__)
instance = Path(app.instance_path)
instance.mkdir(exist_ok=True)


def load_site_details():
    """The owner's private details, kept out of the code because the repository is public."""
    path = instance / "site.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


site = load_site_details()
OWNER_NAME = site.get("owner_name", "")  # shown on the policy pages, like the contact email
CONTACT_EMAIL = site.get("contact_email", "")
UPI_ID = site.get("upi_id", "")  # nobody can buy until this is set


def load_secret_key():
    """Create the key that signs sessions once, then reuse it."""
    path = instance / "secret_key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
    return path.read_text()


app.config.update(
    SECRET_KEY=load_secret_key(),
    CAN_BUY=bool(UPI_ID),
    DATABASE=str(instance / "vellora.db"),
    UPLOADS=str(instance / "uploads"),
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    MAX_CONTENT_LENGTH=64 * 1024,
    WTF_CSRF_TIME_LIMIT=None,  # tokens last as long as the login, so a slow form still sends
)


PHOTO_FORMS = ("sell_art", "edit_profile")


@app.before_request
def allow_photo_upload():
    """Accept a larger form for photos. This must run before CSRFProtect reads the form."""
    if request.endpoint in PHOTO_FORMS and "user_id" in session:
        # Above the photo limit, so slightly large photos get a helpful message
        request.max_content_length = 3 * MAX_PHOTO_MB * 1024 * 1024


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
        if "user_id" not in [row["name"] for row in db.execute("PRAGMA table_info(submissions)")]:
            db.execute("ALTER TABLE submissions ADD COLUMN user_id INTEGER REFERENCES users (id)")
        columns = [row["name"] for row in db.execute("PRAGMA table_info(submissions)")]
        for column, kind in (("image", "TEXT"), ("year", "INTEGER"), ("description", "TEXT"),
                             ("rights_confirmed", "INTEGER NOT NULL DEFAULT 0"),
                             ("status", "TEXT NOT NULL DEFAULT 'review'"),
                             ("image_width", "INTEGER"), ("image_height", "INTEGER")):
            if column not in columns:
                db.execute(f"ALTER TABLE submissions ADD COLUMN {column} {kind}")
        db.execute(  # buyers who pressed "I'm interested"
            """CREATE TABLE IF NOT EXISTS interests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                submission_id INTEGER NOT NULL REFERENCES submissions (id),
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                phone TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                submission_id INTEGER NOT NULL REFERENCES submissions (id),
                buyer_id INTEGER NOT NULL REFERENCES users (id),
                status TEXT NOT NULL DEFAULT 'quote',
                price INTEGER NOT NULL,
                delivery INTEGER,
                reference TEXT,
                payment_problem INTEGER NOT NULL DEFAULT 0,
                name TEXT NOT NULL,
                phone TEXT NOT NULL,
                address TEXT NOT NULL,
                pincode TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        columns = [row["name"] for row in db.execute("PRAGMA table_info(users)")]
        for column in ("bio", "location", "instagram", "website", "photo"):
            if column not in columns:
                db.execute(f"ALTER TABLE users ADD COLUMN {column} TEXT")
        if "featured_id" not in columns:  # the artwork shown at the top of the profile
            db.execute("ALTER TABLE users ADD COLUMN featured_id INTEGER REFERENCES submissions (id)")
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
            "SELECT id, name, is_admin, photo FROM users WHERE id = ?", (session["user_id"],)
        ).fetchone()


def start_session(user_id, method):
    """Log the user in, add it to the login history and return the page to show next."""
    with get_db() as db:
        db.execute("INSERT INTO logins (user_id, method) VALUES (?, ?)", (user_id, method))
    next_page = url_for("sell_art" if session.get("wants_to_sell") else "account")
    if "buying" in session:
        next_page = url_for("buy", submission_id=session["buying"])
    session.clear()
    session["user_id"] = user_id
    session.permanent = True  # stay logged in after the browser closes
    return redirect(next_page)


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
        return start_session(user["id"], "Password")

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
    # Google only accepts registered addresses, and 127.0.0.1 is not localhost to it.
    # Move to the registered one first, so the login's session cookie is set there too.
    callback = url_for("google_callback", _external=True)
    registered = [
        uri for uri in google_client.get("redirect_uris", [])
        if urlsplit(uri).path == url_for("google_callback")
    ]
    if registered and callback not in registered:
        return redirect(urljoin(registered[0], url_for("google_login")))
    try:
        return oauth.google.authorize_redirect(callback, prompt="select_account")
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
        return start_session(user["id"], "Google")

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
    return start_session(user_id, "Google")


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))


# ---------- Profiles ----------

PROFILE_TABS = {"artworks": "Artworks", "sold": "Sold", "about": "About"}
PROFILE_SORTS = {"newest": "Newest", "price-low": "Price: low to high", "price-high": "Price: high to low"}


def profile_page(user_id, owner):
    """A profile as its owner sees it, or as visitors do. Visitors get public details only."""
    db = get_db()
    person = db.execute(
        """SELECT id, name, bio, location, instagram, website, photo, featured_id,
                  date(created_at, 'localtime') AS joined
           FROM users WHERE id = ?""",
        (user_id,),
    ).fetchone()
    artworks = db.execute(
        "SELECT * FROM submissions WHERE user_id = ? ORDER BY id DESC", (user_id,)
    ).fetchall()
    public = [item for item in artworks if item["status"] in PUBLIC_STATUSES]
    if not owner:
        artworks = public
    if not person or not (owner or public):
        abort(404)  # nobody has a public page until one of their artworks is approved

    counts = {status: sum(item["status"] == status for item in artworks) for status in STATUSES}
    tab = request.args.get("tab")
    if tab not in PROFILE_TABS:
        tab = "artworks"
    showing = "sold" if tab == "sold" else request.args.get("show")
    if tab != "sold" and not counts.get(showing):
        showing = None
    sort = request.args.get("sort")
    if sort not in PROFILE_SORTS:
        sort = "newest"
    shown = [item for item in artworks if showing in (None, item["status"])]
    if sort != "newest":
        shown.sort(key=lambda item: item["price"], reverse=sort == "price-high")
    return render_template(
        "profile.html", person=person, owner=owner, public=bool(public), counts=counts,
        total=len(artworks), showing=showing, statuses=STATUSES, public_statuses=PUBLIC_STATUSES,
        used_statuses=[status for status in STATUSES if counts[status]],
        artworks=shown, tab=tab, tabs=PROFILE_TABS, sort=sort, sorts=PROFILE_SORTS,
        mediums=sorted({item["medium"] for item in public} - {"Other"}),
        featured=next(
            (item for item in public if item["id"] == person["featured_id"] and item["image"]), None
        ),
    )


@app.route("/account")
def account():
    if not g.user:
        return redirect(url_for("login"))
    return profile_page(g.user["id"], owner=True)


@app.post("/account/featured")
def set_featured():
    """Choose the artwork at the top of the profile. An empty choice clears it."""
    if not g.user:
        return redirect(url_for("login"))
    artwork_id = request.form.get("artwork", type=int)
    db = get_db()
    if artwork_id is not None:
        item = db.execute(
            "SELECT status, image FROM submissions WHERE id = ? AND user_id = ?",
            (artwork_id, g.user["id"]),
        ).fetchone()
        if not item or not item["image"] or item["status"] not in PUBLIC_STATUSES:
            abort(404)
    with db:
        db.execute("UPDATE users SET featured_id = ? WHERE id = ?", (artwork_id, g.user["id"]))
    flash("Your featured artwork is updated.", "success")
    return redirect(url_for("account"))


@app.route("/profile/<int:user_id>")
def public_profile(user_id):
    return profile_page(user_id, owner=False)


@app.route("/profile/<int:user_id>/photo")
def profile_photo(user_id):
    person = get_db().execute(
        """SELECT photo, EXISTS (SELECT 1 FROM submissions WHERE user_id = users.id
                                 AND status IN ('available', 'reserved', 'sold')) AS public
           FROM users WHERE id = ?""",
        (user_id,),
    ).fetchone()
    owner = g.user and g.user["id"] == user_id
    if not person or not person["photo"] or not (person["public"] or owner):
        abort(404)
    return send_photo(person["photo"])


PROFILE_LIMITS = {"name": 80, "bio": 300, "location": 80, "instagram": 100, "website": 200}


def edit_profile_page(form, errors):
    account = get_db().execute(
        "SELECT email, google_sub IS NOT NULL AS google FROM users WHERE id = ?", (g.user["id"],)
    ).fetchone()
    return render_template(
        "edit_profile.html", form=form, errors=errors, max_photo_mb=MAX_PHOTO_MB, account=account
    )


@app.route("/account/edit", methods=["GET", "POST"])
def edit_profile():
    if not g.user:
        return redirect(url_for("login"))
    db = get_db()
    if request.method == "GET":
        row = db.execute(
            "SELECT name, bio, location, instagram, website FROM users WHERE id = ?", (g.user["id"],)
        ).fetchone()
        form = {field: row[field] or "" for field in PROFILE_LIMITS}
        return edit_profile_page(form, {})

    form = {field: request.form.get(field, "").strip() for field in PROFILE_LIMITS}
    form["bio"] = form["bio"].replace("\r\n", "\n")
    # Accept a full Instagram link as well as a username
    form["instagram"] = re.sub(
        r"^(https?://)?(www\.)?instagram\.com/|^@|[/?].*$", "", form["instagram"], flags=re.IGNORECASE
    ) if "instagram.com" in form["instagram"].lower() else form["instagram"].removeprefix("@")
    if form["website"] and "://" not in form["website"]:
        form["website"] = f"https://{form['website']}"

    errors = {
        field: f"Use {limit} characters or fewer."
        for field, limit in PROFILE_LIMITS.items() if len(form[field]) > limit
    }
    if not form["name"]:
        errors["name"] = "Enter your name."
    if form["instagram"] and not re.fullmatch(r"[A-Za-z0-9._]{1,30}", form["instagram"]):
        errors["instagram"] = "Enter an Instagram username, such as @yourname."
    if form["website"] and not re.fullmatch(r"https?://[^\s/@]+\.[^\s/@]+(/\S*)?", form["website"]):
        errors["website"] = "Enter a web address, such as https://example.com."
    upload = request.files.get("photo")
    photo = None
    if upload and upload.filename:
        photo, photo_error = check_photo(upload)
        if photo_error:
            errors["photo"] = photo_error
    if errors:
        return edit_profile_page(form, errors), 400

    old = g.user["photo"]
    new = old
    path = None
    if photo:
        path = save_photo(photo)
        new = path.name
    elif request.form.get("remove_photo"):
        new = None
    try:
        with db:
            db.execute(
                """UPDATE users SET name = :name, bio = :bio, location = :location,
                   instagram = :instagram, website = :website, photo = :photo WHERE id = :id""",
                {**form, "photo": new, "id": g.user["id"]},
            )
    except Exception:
        if path:
            path.unlink(missing_ok=True)
        raise
    if old and old != new:
        (Path(app.config["UPLOADS"]) / old).unlink(missing_ok=True)
    flash("Your profile is saved.", "success")
    return redirect(url_for("account"))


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
    interests = db.execute(
        """SELECT interests.*, datetime(interests.created_at, 'localtime') AS at,
                  title, price, status, user_id, artist_name
           FROM interests JOIN submissions ON submissions.id = interests.submission_id
           ORDER BY interests.id DESC"""
    ).fetchall()
    orders = db.execute(
        """SELECT orders.*, datetime(orders.created_at, 'localtime') AS at, title, artist_name,
                  submissions.email AS artist_email, users.email AS buyer_email
           FROM orders JOIN submissions ON submissions.id = orders.submission_id
           JOIN users ON users.id = orders.buyer_id
           ORDER BY orders.id DESC"""
    ).fetchall()
    return render_template(
        "admin.html", users=users, logins=logins, submissions=submissions, statuses=STATUSES,
        interests=interests, orders=orders, order_statuses=ORDER_STATUSES, order_actions=ORDER_ACTIONS,
        open_orders={order["submission_id"]: order["id"] for order in orders
                     if order["status"] not in ("delivered", "cancelled")},
        commission=COMMISSION_PERCENT,
    )


@app.post("/admin/submissions/<int:submission_id>/status")
def set_status(submission_id):
    if not g.user or not g.user["is_admin"]:
        abort(404)
    status = request.form.get("status")
    if status not in STATUSES:
        abort(400)
    with get_db() as db:
        changed = db.execute(
            """UPDATE submissions SET status = ? WHERE id = ? AND NOT EXISTS (
                   SELECT 1 FROM orders WHERE submission_id = submissions.id
                   AND status NOT IN ('delivered', 'cancelled'))""",
            (status, submission_id),
        ).rowcount
    if not changed:
        flash("That artwork has an open order. Update or cancel the order instead.", "error")
    return redirect(url_for("admin", _anchor="submissions"))


# ---------- Pages ----------

@app.route("/")
def home():
    frames = get_db().execute(
        """SELECT submissions.*, users.name AS artist
           FROM submissions JOIN users ON users.id = submissions.user_id
           WHERE status = 'available' AND image IS NOT NULL
           ORDER BY submissions.id DESC LIMIT 3"""
    ).fetchall()
    return render_template(
        "index.html", artists=ARTISTS, frames=frames, statuses=STATUSES,
        commission=COMMISSION_PERCENT, review_days=REVIEW_DAYS, payout=PAYOUT_METHOD,
    )


def read_photo(upload):
    """Return the uploaded photo as a clean picture, or None if it isn't a usable one."""
    try:
        with Image.open(upload.stream, formats=["JPEG", "PNG", "WEBP"]) as photo:
            if photo.width * photo.height > MAX_PHOTO_PIXELS:
                return None
            photo.draft("RGB", (1600, 1600))  # large JPEGs load with less memory
            photo = ImageOps.exif_transpose(photo)  # turn phone photos the right way up
            photo.thumbnail((1600, 1600))
            photo = photo.convert("RGBA")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
    # A new picture leaves out hidden details, such as where a photo was taken
    clean = Image.new("RGB", photo.size, "white")
    clean.paste(photo, mask=photo.getchannel("A"))
    return clean


def wants_json():
    """sell.js asks for JSON, so the page and everything typed in it can stay open."""
    return request.accept_mimetypes.best == "application/json"


@app.errorhandler(413)
def form_too_large(error):
    if request.endpoint not in PHOTO_FORMS:
        return error
    if "user_id" not in session:  # only logged-in people get the larger limit
        return ({"logged_out": True}, 401) if wants_json() else redirect(url_for("login"))
    message = f"Choose a photo smaller than {MAX_PHOTO_MB} MB."
    if wants_json():
        return {"errors": {"photo": message}}, 413
    flash(f"That photo is too large. {message}", "error")
    return redirect(url_for(request.endpoint))


@app.errorhandler(CSRFError)
def form_expired(error):
    """The security token stops matching when someone logs out in another tab."""
    if request.endpoint == "sell_art" and wants_json():
        return {"logged_out": True}, 401
    return error


@app.route("/artworks/<int:submission_id>/photo")
def artwork_photo(submission_id):
    """Show approved photos to everyone, and others only to the sender and admins."""
    item = get_db().execute(
        "SELECT user_id, image, status FROM submissions WHERE id = ?", (submission_id,)
    ).fetchone()
    if not item or not item["image"]:
        abort(404)
    allowed = g.user and (g.user["is_admin"] or g.user["id"] == item["user_id"])
    if item["status"] not in PUBLIC_STATUSES and not allowed:
        abort(404)
    return send_photo(item["image"])


# ---------- Orders ----------

def find_order(order_id):
    """The order with its artwork, for its buyer only."""
    if not g.user:
        abort(404)
    order = get_db().execute(
        """SELECT orders.*, title, medium, dimensions, image, users.name AS artist
           FROM orders JOIN submissions ON submissions.id = orders.submission_id
           JOIN users ON users.id = submissions.user_id
           WHERE orders.id = ? AND orders.buyer_id = ?""",
        (order_id, g.user["id"]),
    ).fetchone()
    return order or abort(404)


def valid_phone(phone):
    return re.fullmatch(r"[0-9+() .-]{7,30}", phone) and len(re.sub(r"[^0-9]", "", phone)) >= 7


@app.route("/artworks/<int:submission_id>/buy", methods=["GET", "POST"])
def buy(submission_id):
    db = get_db()
    item = db.execute(
        """SELECT submissions.*, users.name AS artist
           FROM submissions JOIN users ON users.id = submissions.user_id
           WHERE submissions.id = ?""",
        (submission_id,),
    ).fetchone()
    if not item or item["status"] not in PUBLIC_STATUSES:
        abort(404)
    if not UPI_ID:
        abort(404)
    if not g.user:
        session["buying"] = submission_id  # come back here after logging in
        flash("Log in or sign up to buy this artwork.", "success")
        return redirect(url_for("login"))
    profile = redirect(url_for("public_profile", user_id=item["user_id"]))
    if g.user["id"] == item["user_id"]:
        flash("This is your own artwork.", "error")
        return profile
    if item["status"] != "available":
        flash(f"Sorry, “{item['title']}” is no longer available.", "error")
        return profile
    unpaid = db.execute(
        "SELECT COUNT(*) FROM orders WHERE buyer_id = ? AND status IN ('quote', 'payment')", (g.user["id"],)
    ).fetchone()[0]
    if unpaid >= MAX_UNPAID_ORDERS:
        flash("Pay for or cancel one of your open orders before placing another.", "error")
        return redirect(url_for("orders"))

    if request.method == "GET":
        form = {**dict.fromkeys(ORDER_LIMITS, ""), "name": g.user["name"]}
        return render_template("orders/buy.html", item=item, form=form, errors={})

    form = {field: request.form.get(field, "").strip() for field in ORDER_LIMITS}
    form["address"] = form["address"].replace("\r\n", "\n")
    errors = {
        field: f"Use {limit} characters or fewer."
        for field, limit in ORDER_LIMITS.items() if len(form[field]) > limit
    }
    if not form["name"]:
        errors["name"] = "Enter your name."
    if not valid_phone(form["phone"]):
        errors["phone"] = "Enter a phone number, such as +91 98765 43210."
    if not form["address"]:
        errors["address"] = "Enter your delivery address."
    if not re.fullmatch(r"[1-9][0-9]{5}", form["pincode"]):
        errors["pincode"] = "Enter a 6-digit PIN code."
    if errors:
        return render_template("orders/buy.html", item=item, form=form, errors=errors), 400

    with db:
        # Only one of two buyers can change the status, so an artwork is never sold twice
        reserved = db.execute(
            "UPDATE submissions SET status = 'reserved' WHERE id = ? AND status = 'available'", (submission_id,)
        ).rowcount
        if reserved:
            order_id = db.execute(
                """INSERT INTO orders (submission_id, buyer_id, price, name, phone, address, pincode)
                   VALUES (:submission_id, :buyer_id, :price, :name, :phone, :address, :pincode)""",
                {**form, "submission_id": submission_id, "buyer_id": g.user["id"], "price": item["price"]},
            ).lastrowid
    if not reserved:
        flash(f"Sorry, “{item['title']}” is no longer available.", "error")
        return profile
    return redirect(url_for("order_page", order_id=order_id))


@app.route("/orders")
def orders():
    if not g.user:
        return redirect(url_for("login"))
    rows = get_db().execute(
        """SELECT orders.id, orders.status, title, date(orders.created_at, 'localtime') AS at
           FROM orders JOIN submissions ON submissions.id = orders.submission_id
           WHERE buyer_id = ? ORDER BY orders.id DESC""",
        (g.user["id"],),
    ).fetchall()
    return render_template("orders/list.html", orders=rows, order_statuses=ORDER_STATUSES)


@app.route("/orders/<int:order_id>")
def order_page(order_id):
    if not g.user:
        return redirect(url_for("login"))
    order = find_order(order_id)
    total = order["price"] + (order["delivery"] or 0)
    upi_link = qr = None
    if order["status"] == "payment":
        upi_link = "upi://pay?" + urlencode(
            {"pa": UPI_ID, "pn": OWNER_NAME or "Vellora", "am": f"{total}.00", "cu": "INR", "tn": f"Vellora order {order_id}"},
            safe="@", quote_via=quote,
        )
        qr = segno.make(upi_link, error="m", micro=False).svg_inline(scale=5, border=4, dark="#000", light="#fff")
    return render_template(
        "orders/order.html", order=order, total=total, upi_link=upi_link, qr=qr, upi_id=UPI_ID,
        order_statuses=ORDER_STATUSES, report_days=REPORT_DAYS, contact=CONTACT_EMAIL,
    )


@app.post("/orders/<int:order_id>/reference")
def send_reference(order_id):
    """The buyer says they have paid. An admin still checks it against the bank."""
    find_order(order_id)
    page = redirect(url_for("order_page", order_id=order_id))
    reference = re.sub(r"\s", "", request.form.get("reference", ""))
    if not re.fullmatch(r"[0-9]{12}", reference):
        flash("Enter the 12-digit UPI reference number.", "error")
        return page
    db = get_db()
    if db.execute("SELECT 1 FROM orders WHERE reference = ? AND id != ?", (reference, order_id)).fetchone():
        flash("That reference number belongs to another order. Please check it.", "error")
        return page
    with db:
        db.execute(
            """UPDATE orders SET status = 'checking', reference = ?, payment_problem = 0
               WHERE id = ? AND status = 'payment'""",
            (reference, order_id),
        )
    return page


@app.post("/orders/<int:order_id>/cancel")
def cancel_order(order_id):
    """Buyers can cancel until they say they have paid. Later, an admin does it."""
    order = find_order(order_id)
    with get_db() as db:
        if db.execute(
            """UPDATE orders SET status = 'cancelled'
               WHERE id = ? AND status IN ('quote', 'payment') AND payment_problem = 0""",
            (order_id,),
        ).rowcount:
            db.execute("UPDATE submissions SET status = 'available' WHERE id = ?", (order["submission_id"],))
    return redirect(url_for("order_page", order_id=order_id))


@app.post("/admin/orders/<int:order_id>")
def update_order(order_id):
    if not g.user or not g.user["is_admin"]:
        abort(404)
    action = request.form.get("action")
    if action not in ORDER_ACTIONS:
        abort(400)
    page = redirect(url_for("admin", _anchor="orders"))
    _, before, after, artwork = ORDER_ACTIONS[action]
    db = get_db()
    order = db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone() or abort(404)
    delivery = order["delivery"]
    if action == "quote":
        delivery = request.form.get("delivery", "").strip()
        if not re.fullmatch(r"[0-9]{1,6}", delivery):
            flash("Enter the courier charge in whole rupees, such as 350.", "error")
            return page
    if action == "cancel" and order["status"] == "picked_up":
        artwork = "review"  # it is away from the artist, so check it before offering it again
    with db:
        # The old status is checked again here, in case the buyer changed it meanwhile
        changed = order["status"] in before and db.execute(
            "UPDATE orders SET status = ?, delivery = ?, payment_problem = ? WHERE id = ? AND status = ?",
            (after, delivery, action == "not_found", order_id, order["status"]),
        ).rowcount
        if changed and artwork:
            db.execute("UPDATE submissions SET status = ? WHERE id = ?", (artwork, order["submission_id"]))
    if not changed:
        flash(f"Order {order_id} had already changed, so nothing was updated.", "error")
    return page


INTEREST_LIMITS = {"name": 80, "email": 254, "phone": 30, "message": 1000}


@app.route("/artworks/<int:submission_id>/interest", methods=["GET", "POST"])
def show_interest(submission_id):
    """Let a buyer, logged in or not, ask about an available artwork."""
    db = get_db()
    item = db.execute(
        """SELECT submissions.*, users.name AS artist
           FROM submissions JOIN users ON users.id = submissions.user_id
           WHERE submissions.id = ?""",
        (submission_id,),
    ).fetchone()
    if not item or item["status"] not in PUBLIC_STATUSES:
        abort(404)
    profile = redirect(url_for("public_profile", user_id=item["user_id"]))
    if item["status"] != "available":
        flash(f"Sorry, “{item['title']}” is no longer available.", "error")
        return profile
    if g.user and g.user["id"] == item["user_id"]:
        flash("This is your own artwork.", "error")
        return profile

    if request.method == "GET":
        form = dict.fromkeys(INTEREST_LIMITS, "")
        if g.user:
            form.update(db.execute(
                "SELECT name, email FROM users WHERE id = ?", (g.user["id"],)
            ).fetchone())
        return render_template("interest.html", item=item, form=form, errors={})

    form = {field: request.form.get(field, "").strip() for field in INTEREST_LIMITS}
    form["message"] = form["message"].replace("\r\n", "\n")
    errors = {
        field: f"Use {limit} characters or fewer."
        for field, limit in INTEREST_LIMITS.items() if len(form[field]) > limit
    }
    if not form["name"]:
        errors["name"] = "Enter your name."
    if not valid_email(form["email"]):
        errors["email"] = "Enter a valid email address, such as name@example.com."
    if form["phone"] and "phone" not in errors and not valid_phone(form["phone"]):
        errors["phone"] = "Enter a phone number, such as +91 98765 43210."
    if errors:
        return render_template("interest.html", item=item, form=form, errors=errors), 400

    with db:
        db.execute(
            """INSERT INTO interests (submission_id, name, email, phone, message)
               VALUES (:submission_id, :name, :email, :phone, :message)""",
            {**form, "submission_id": submission_id},
        )
    flash(f"Thank you. We’ve received your request about “{item['title']}” and will contact you.", "success")
    return profile


def send_photo(name):
    response = send_from_directory(app.config["UPLOADS"], name, mimetype="image/jpeg")
    response.headers["Cache-Control"] = "private, no-cache"
    return response


def save_photo(photo):
    """Save a checked picture under our own random name, so the uploaded name is never used."""
    path = Path(app.config["UPLOADS"]) / f"{secrets.token_hex(16)}.jpg"
    path.parent.mkdir(exist_ok=True)
    try:
        photo.save(path, "JPEG", quality=85)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return path


SELL_LIMITS = {
    "title": 150, "medium": 20, "dimensions": 100, "year": 4, "price": 15, "description": 2000,
    "artist_name": 80, "email": 254, "portfolio": 300, "rights": 3,
}
SELL_REQUIRED = {
    "title": "Enter a title.",
    "medium": "Choose a medium.",
    "dimensions": "Enter the size, such as 60 × 90 cm.",
    "description": "Add a short description.",
    "artist_name": "Enter your artist name.",
}


def sell_errors(form):
    """Check the text fields. sell.js has the same rules, so change both together."""
    errors = {field: message for field, message in SELL_REQUIRED.items() if not form[field]}
    if form["medium"] and form["medium"] not in MEDIUMS:
        errors["medium"] = "Choose a medium from the list."
    if not re.fullmatch(r"[0-9]{4}", form["year"]) or not 1000 <= int(form["year"]) <= date.today().year:
        errors["year"] = f"Enter a 4-digit year, up to {date.today().year}."
    if not re.fullmatch(r"[0-9]{1,10}", form["price"]) or not 1 <= int(form["price"]) <= MAX_PRICE:
        errors["price"] = "Enter a whole number of rupees, such as 25000."
    if not valid_email(form["email"]):
        errors["email"] = "Enter a valid email address, such as name@example.com."
    if form["rights"] != "yes":
        errors["rights"] = "Tick this box to confirm the artwork is yours to sell."
    for field, limit in SELL_LIMITS.items():
        if field not in errors and len(form[field]) > limit:
            errors[field] = f"Use {limit} characters or fewer."
    return errors


def check_photo(upload):
    """Return the picture and an error message; one of them is always None."""
    if not upload or not upload.filename:
        return None, "Add a photo of your artwork."
    if upload.stream.seek(0, 2) > MAX_PHOTO_MB * 1024 * 1024:
        return None, f"Choose a photo smaller than {MAX_PHOTO_MB} MB."
    upload.stream.seek(0)
    photo = read_photo(upload)
    if photo is None:
        return None, "That photo couldn't be read. Use a JPG, PNG or WebP photo."
    return photo, None


def sell_page(form, errors):
    return render_template(
        "sell_art.html", form=form, errors=errors, mediums=MEDIUMS, max_price=MAX_PRICE,
        max_photo_mb=MAX_PHOTO_MB, this_year=date.today().year,
        commission=COMMISSION_PERCENT, review_days=REVIEW_DAYS, payout=PAYOUT_METHOD,
    )


@app.route("/sell-art", methods=["GET", "POST"])
def sell_art():
    if not g.user:
        if wants_json():
            return {"logged_out": True}, 401
        session["wants_to_sell"] = True  # come back here after logging in
        return redirect(url_for("login"))
    if request.method == "GET":
        user = get_db().execute(
            "SELECT name AS artist_name, email FROM users WHERE id = ?", (g.user["id"],)
        ).fetchone()
        return sell_page(dict(user), {})

    form = {field: request.form.get(field, "").strip() for field in SELL_LIMITS}
    form["price"] = re.sub(r"[₹,\s]", "", form["price"])
    # Browsers count a line break as one character but send it as two
    form["description"] = form["description"].replace("\r\n", "\n")
    errors = sell_errors(form)
    photo, photo_error = check_photo(request.files.get("photo"))
    if photo_error:
        errors["photo"] = photo_error
    if errors:
        return ({"errors": errors} if wants_json() else sell_page(form, errors)), 400

    path = save_photo(photo)
    try:
        with get_db() as db:
            db.execute(
                """INSERT INTO submissions
                   (artist_name, email, portfolio, title, medium, dimensions, year, price,
                    description, rights_confirmed, user_id, image, image_width, image_height)
                   VALUES (:artist_name, :email, :portfolio, :title, :medium, :dimensions, :year,
                           :price, :description, 1, :user_id, :image, :width, :height)""",
                {**form, "year": int(form["year"]), "price": int(form["price"]),
                 "user_id": g.user["id"], "image": path.name, "width": photo.width,
                 "height": photo.height},
            )
    except Exception:
        path.unlink(missing_ok=True)  # don't keep a photo without its details
        raise
    done = url_for("sell_submitted")
    return {"next": done} if wants_json() else redirect(done)


@app.route("/sell-art/submitted")
def sell_submitted():
    if not g.user:
        return redirect(url_for("login"))
    artwork = get_db().execute(
        """SELECT id, artist_name, email, title, image FROM submissions
           WHERE user_id = ? ORDER BY id DESC LIMIT 1""",
        (g.user["id"],),
    ).fetchone()
    if not artwork:
        return redirect(url_for("sell_art"))
    return render_template(
        "sell_submitted.html", artwork=artwork,
        commission=COMMISSION_PERCENT, review_days=REVIEW_DAYS, payout=PAYOUT_METHOD,
    )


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


@app.context_processor
def footer_links():
    return {"policies": POLICIES}


@app.route("/policies/<slug>")
def policy_page(slug):
    if slug not in POLICIES:
        abort(404)
    return render_template(
        f"policies/{slug}.html", slug=slug, updated=POLICIES_UPDATED, contact=CONTACT_EMAIL, owner=OWNER_NAME,
        commission=COMMISSION_PERCENT, review_days=REVIEW_DAYS, payout=PAYOUT_METHOD,
        report_days=REPORT_DAYS, session_days=app.permanent_session_lifetime.days,
    )


if __name__ == "__main__":
    app.run(debug=True, port=5002)
