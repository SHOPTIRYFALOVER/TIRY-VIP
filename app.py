import os
import ast
import asyncio
import re
import json
import secrets
import sqlite3
import time
from datetime import datetime, timedelta
from contextlib import contextmanager
from pathlib import Path

from flask import Flask, render_template, request, session, redirect, url_for, send_file, abort, jsonify
from werkzeug.security import check_password_hash, generate_password_hash
from rubpy.bot import BotClient

ADMIN_CONFIG_PATH = Path.home() / ".config" / "royal_tiry" / "admin.json"
ADMIN_CONFIG = {
    "username": os.environ.get("ADMIN_USERNAME", ""),
    "password_hash": os.environ.get("ADMIN_PASSWORD_HASH", ""),
    "secret_key": os.environ.get("ROYAL_TIRY_SECRET", "")
}

try:
    _admin_file_config = json.loads(
        ADMIN_CONFIG_PATH.read_text(encoding="utf-8")
    )
    if isinstance(_admin_file_config, dict):
        ADMIN_CONFIG["secret_key"] = (
            ADMIN_CONFIG["secret_key"]
            or str(_admin_file_config.get("secret_key") or "")
        )
except (OSError, json.JSONDecodeError, TypeError, ValueError):
    pass

app = Flask(__name__)
app.secret_key = (
    os.environ.get("ROYAL_TIRY_SECRET")
    or ADMIN_CONFIG["secret_key"]
)

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "database" / "orders.db"

PAYMENT_CONFIG_PATH = Path.home() / ".config" / "royal_tiry" / "payment.json"
PAYMENT_CONFIG = {
    "card_number": os.environ.get("PAYMENT_CARD_NUMBER", ""),
    "card_holder": os.environ.get("PAYMENT_CARD_HOLDER", "")
}
try:
    _payment_file_config = json.loads(
        PAYMENT_CONFIG_PATH.read_text(encoding="utf-8")
    )
    if isinstance(_payment_file_config, dict):
        for _payment_key in ("card_number", "card_holder"):
            PAYMENT_CONFIG[_payment_key] = (
                PAYMENT_CONFIG[_payment_key]
                or str(_payment_file_config.get(_payment_key) or "")
            )
except (OSError, json.JSONDecodeError, TypeError, ValueError):
    pass


UPLOAD_DIR = BASE_DIR / "uploads" / "receipts"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

POPUP_BANNER_DIR = BASE_DIR / "uploads" / "popup_banners"
POPUP_BANNER_DIR.mkdir(parents=True, exist_ok=True)
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024

ALLOWED_RECEIPTS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_POPUP_BANNERS = {".jpg", ".jpeg", ".png", ".webp"}

PLANS = {
    "1m": {
        "title": "ممبر فیک کانال - گارانتی 1 ماه",
        "price": 75000
    },
    "3m": {
        "title": "ممبر فیک کانال - گارانتی 3 ماه",
        "price": 120000
    },
    "forever": {
        "title": "ممبر فیک کانال - گارانتی دائمی",
        "price": 750000
    }
}

ACTIVE_PLANS = {
    "vip": {
        "title": "ممبر VIP فول فعال کانال",
        "price": 980000
    },
    "gold": {
        "title": "ممبر طلایی کانال",
        "price": 430000
    },
    "economy": {
        "title": "ممبر اقتصادی کانال (ریزش‌دار)",
        "price": 125000
    }
}



@contextmanager
def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_code TEXT UNIQUE NOT NULL,
                created_at TEXT NOT NULL,
                customer_name TEXT NOT NULL,
                contact_id TEXT NOT NULL,
                channel_link TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                plan_code TEXT NOT NULL,
                plan_title TEXT NOT NULL,
                unit_price INTEGER NOT NULL,
                total_price INTEGER NOT NULL,
                details TEXT,
                status TEXT NOT NULL DEFAULT 'pending_payment'
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT,
                phone TEXT UNIQUE,
                username TEXT COLLATE NOCASE UNIQUE,
                email TEXT COLLATE NOCASE UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1
            )
        """)

        user_columns = {
            row["name"] for row in
            conn.execute("PRAGMA table_info(users)").fetchall()
        }
        user_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()
        }
        for column in ("username", "email"):
            if column not in user_columns:
                conn.execute(f"ALTER TABLE users ADD COLUMN {column} TEXT")

        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username
            ON users(username COLLATE NOCASE)
        """)
        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email
            ON users(email COLLATE NOCASE)
        """)

        for column, definition in (
            ("wallet_balance", "INTEGER NOT NULL DEFAULT 0"),
            ("wheel_next_spin_at", "REAL NOT NULL DEFAULT 0"),
            ("wheel_extra_spins", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if column not in user_columns:
                conn.execute(f"ALTER TABLE users ADD COLUMN {column} {definition}")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS wheel_spins (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                prize_index INTEGER NOT NULL,
                prize_label TEXT NOT NULL,
                amount INTEGER NOT NULL DEFAULT 0,
                spin_type TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id)
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_wheel_spins_user
            ON wheel_spins(user_id, id DESC)
        """)

        order_columns = {
            row["name"] for row in
            conn.execute("PRAGMA table_info(orders)").fetchall()
        }
        if "customer_id" not in order_columns:
            conn.execute(
                "ALTER TABLE orders ADD COLUMN customer_id INTEGER"
            )

        for column, definition in (
            ("payment_token", "TEXT"),
            ("receipt_filename", "TEXT"),
            ("receipt_uploaded_at", "TEXT"),
            ("popup_banner_filename", "TEXT"),
        ):
            if column not in order_columns:
                conn.execute(
                    f"ALTER TABLE orders ADD COLUMN {column} {definition}"
                )

        # ROYAL TIRY wallet payment fields
        order_columns = {
            row["name"] for row in conn.execute(
                "PRAGMA table_info(orders)"
            ).fetchall()
        }

        for column, definition in (
            ("wallet_used", "INTEGER NOT NULL DEFAULT 0"),
            ("bank_due", "INTEGER NOT NULL DEFAULT 0"),
            ("wallet_refunded", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if column not in order_columns:
                conn.execute(
                    f"ALTER TABLE orders ADD COLUMN {column} {definition}"
                )

        conn.execute("""
            CREATE TABLE IF NOT EXISTS wallet_transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                order_id INTEGER,
                amount INTEGER NOT NULL,
                transaction_type TEXT NOT NULL,
                description TEXT NOT NULL,
                reference_key TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id),
                FOREIGN KEY(order_id) REFERENCES orders(id)
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_wallet_transactions_user
            ON wallet_transactions(user_id, id DESC)
        """)

        # Automatically split every new order between wallet and bank payment.
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_orders_wallet_payment
            AFTER INSERT ON orders
            BEGIN
                UPDATE orders
                SET
                    wallet_used = CASE
                        WHEN NEW.customer_id IS NOT NULL
                        THEN MIN(
                            COALESCE((
                                SELECT wallet_balance FROM users
                                WHERE id = NEW.customer_id
                            ), 0),
                            NEW.total_price
                        )
                        ELSE 0
                    END,
                    bank_due = NEW.total_price - CASE
                        WHEN NEW.customer_id IS NOT NULL
                        THEN MIN(
                            COALESCE((
                                SELECT wallet_balance FROM users
                                WHERE id = NEW.customer_id
                            ), 0),
                            NEW.total_price
                        )
                        ELSE 0
                    END,
                    status = CASE
                        WHEN NEW.customer_id IS NOT NULL
                         AND COALESCE((
                            SELECT wallet_balance FROM users
                            WHERE id = NEW.customer_id
                         ), 0) >= NEW.total_price
                        THEN 'paid'
                        ELSE NEW.status
                    END
                WHERE id = NEW.id;

                UPDATE users
                SET wallet_balance = wallet_balance - (
                    SELECT wallet_used FROM orders WHERE id = NEW.id
                )
                WHERE id = NEW.customer_id
                  AND NEW.customer_id IS NOT NULL;

                INSERT INTO wallet_transactions (
                    user_id, order_id, amount, transaction_type,
                    description, reference_key, created_at
                )
                SELECT
                    customer_id, id, -wallet_used, 'order_debit',
                    'پرداخت سفارش ' || order_code,
                    'order:' || id || ':debit',
                    NEW.created_at
                FROM orders
                WHERE id = NEW.id AND wallet_used > 0;
            END
        """)

        # Record cash wheel prizes in the wallet history.
        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_wheel_wallet_history
            AFTER INSERT ON wheel_spins
            WHEN NEW.amount > 0
            BEGIN
                INSERT INTO wallet_transactions (
                    user_id, order_id, amount, transaction_type,
                    description, reference_key, created_at
                )
                VALUES (
                    NEW.user_id, NULL, NEW.amount, 'wheel_prize',
                    'جایزه گردونه شانس: ' || NEW.prize_label,
                    'wheel:' || NEW.id,
                    NEW.created_at
                );
            END
        """)

        rows = conn.execute(
            "SELECT id FROM orders WHERE payment_token IS NULL OR payment_token = ''"
        ).fetchall()

        for row in rows:
            conn.execute(
                "UPDATE orders SET payment_token = ? WHERE id = ?",
                (secrets.token_urlsafe(32), row["id"])
            )

        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS
            idx_orders_payment_token ON orders(payment_token)
        """)

        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_users_wallet_no_negative_insert
            BEFORE INSERT ON users
            WHEN NEW.wallet_balance < 0
            BEGIN
                SELECT RAISE(ABORT, 'wallet_balance cannot be negative');
            END
        """)

        conn.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_users_wallet_no_negative_update
            BEFORE UPDATE OF wallet_balance ON users
            WHEN NEW.wallet_balance < 0
            BEGIN
                SELECT RAISE(ABORT, 'wallet_balance cannot be negative');
            END
        """)


init_db()

with get_db() as conn:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS receipt_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL UNIQUE,
            receipt_filename TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            message_sent INTEGER NOT NULL DEFAULT 0,
            photo_sent INTEGER NOT NULL DEFAULT 0,
            attempts INTEGER NOT NULL DEFAULT 0,
            next_attempt_at REAL NOT NULL DEFAULT 0,
            last_error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            sent_at TEXT,
            FOREIGN KEY(order_id) REFERENCES orders(id)
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_receipt_notifications_due
        ON receipt_notifications(status, next_attempt_at)
    """)


WHEEL_PRIZES = [
    {"label": "1,000 تومان", "amount": 1000, "emoji": "💰"},
    {"label": "5,000 تومان", "amount": 5000, "emoji": "🎁"},
    {"label": "10,000 تومان", "amount": 10000, "emoji": "🤑"},
    {"label": "پوچ", "amount": 0, "emoji": "🙂"},
    {"label": "500 تومان", "amount": 500, "emoji": "🪙"},
    {"label": "شانس مجدد", "amount": 0, "emoji": "🍀"},
    {"label": "تکرار بازی", "amount": 0, "emoji": "🔁"},
    {"label": "1,000 تومان", "amount": 1000, "emoji": "💰"},
    {"label": "پوچ", "amount": 0, "emoji": "😅"},
    {"label": "35,000 تومان", "amount": 35000, "emoji": "🏆"},
]

WHEEL_COOLDOWN = 24 * 60 * 60


def get_order_payment_info(payment_token):
    with get_db() as conn:
        row = conn.execute("""
            SELECT wallet_used, bank_due
            FROM orders
            WHERE payment_token = ?
        """, (payment_token,)).fetchone()

    if not row:
        return {"wallet_used": 0, "bank_due": 0}

    return {
        "wallet_used": int(row["wallet_used"] or 0),
        "bank_due": int(row["bank_due"] or 0)
    }


def safe_next_url(target):
    if (
        isinstance(target, str)
        and target.startswith("/")
        and not target.startswith("//")
        and "\\" not in target
    ):
        return target
    return url_for("customer_dashboard")


@app.route("/dashboard")
def customer_dashboard():
    if not customer_logged_in():
        return redirect(url_for("customer_login", next="/dashboard"))

    with get_db() as conn:
        user = conn.execute(
            "SELECT username, email, full_name, phone, wallet_balance FROM users WHERE id = ? AND is_active = 1",
            (session["customer_id"],)
        ).fetchone()

    if not user:
        session.clear()
        return redirect(url_for("customer_login"))

    return render_template("dashboard.html", user=user)


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/wheel")
def wheel_page():
    wallet_balance = 0
    wheel_remaining = 0
    wheel_extra_spins = 0

    if customer_logged_in():
        with get_db() as conn:
            user = conn.execute("""
                SELECT wallet_balance, wheel_next_spin_at, wheel_extra_spins
                FROM users WHERE id = ?
            """, (session["customer_id"],)).fetchone()

        if user:
            wallet_balance = user["wallet_balance"]
            wheel_remaining = max(0, int(user["wheel_next_spin_at"] - time.time()))
            wheel_extra_spins = user["wheel_extra_spins"]

    return render_template(
        "wheel.html",
        wallet_balance=wallet_balance,
        wheel_remaining=wheel_remaining,
        wheel_extra_spins=wheel_extra_spins,
        wheel_prizes=WHEEL_PRIZES,
    )


@app.route("/wheel/spin", methods=["POST"])
def wheel_spin():
    if not customer_logged_in():
        return jsonify({
            "success": False,
            "login_required": True,
            "register_url": url_for("customer_register", next="/wheel"),
            "login_url": url_for("customer_login", next="/wheel"),
        }), 401

    submitted = request.headers.get("X-CSRF-Token", "")
    saved = session.get("customer_csrf_token", "")
    if not saved or not secrets.compare_digest(submitted, saved):
        return jsonify({"success": False, "message": "درخواست نامعتبر است؛ صفحه را تازه‌سازی کن."}), 400

    now = time.time()
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN IMMEDIATE")
        user = conn.execute("""
            SELECT wallet_balance, wheel_next_spin_at, wheel_extra_spins
            FROM users WHERE id = ? AND is_active = 1
        """, (session["customer_id"],)).fetchone()

        if not user:
            conn.rollback()
            return jsonify({"success": False, "message": "حساب کاربری پیدا نشد."}), 404

        next_spin = float(user["wheel_next_spin_at"] or 0)
        extra_spins = int(user["wheel_extra_spins"] or 0)

        if now >= next_spin:
            spin_type = "daily"
            new_next_spin = now + WHEEL_COOLDOWN
            conn.execute("""
                UPDATE users SET wheel_next_spin_at = ?
                WHERE id = ?
            """, (new_next_spin, session["customer_id"]))
        elif extra_spins > 0:
            spin_type = "extra"
            new_next_spin = next_spin
            conn.execute("""
                UPDATE users SET wheel_extra_spins = wheel_extra_spins - 1
                WHERE id = ? AND wheel_extra_spins > 0
            """, (session["customer_id"],))
        else:
            remaining = max(1, int(next_spin - now))
            conn.rollback()
            return jsonify({
                "success": False,
                "cooldown": True,
                "remaining": remaining,
                "message": "هنوز زمان چرخش بعدی نرسیده است."
            }), 429

        import secrets as secure_random
        prize_index = secure_random.randbelow(len(WHEEL_PRIZES))
        prize = WHEEL_PRIZES[prize_index]
        amount = prize["amount"]
        extra_awarded = 1 if prize_index in (5, 6) else 0

        conn.execute("""
            UPDATE users
            SET wallet_balance = wallet_balance + ?,
                wheel_extra_spins = wheel_extra_spins + ?
            WHERE id = ?
        """, (amount, extra_awarded, session["customer_id"]))

        conn.execute("""
            INSERT INTO wheel_spins
            (user_id, prize_index, prize_label, amount, spin_type, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            session["customer_id"],
            prize_index,
            prize["label"],
            amount,
            spin_type,
            datetime.now().isoformat(timespec="seconds")
        ))

        updated = conn.execute("""
            SELECT wallet_balance, wheel_extra_spins
            FROM users WHERE id = ?
        """, (session["customer_id"],)).fetchone()

        conn.commit()

        return jsonify({
            "success": True,
            "index": prize_index,
            "label": prize["label"],
            "emoji": prize["emoji"],
            "amount": amount,
            "extra_awarded": extra_awarded,
            "wallet_balance": updated["wallet_balance"],
            "extra_spins": updated["wheel_extra_spins"],
            "next_spin_at": new_next_spin,
            "remaining": max(0, int(new_next_spin - time.time())),
            "spin_type": spin_type,
        })
    except Exception:
        conn.rollback()
        app.logger.exception("Wheel spin failed")
        return jsonify({"success": False, "message": "خطایی رخ داد؛ دوباره تلاش کن."}), 500
    finally:
        conn.close()


@app.route("/rubika")
def rubika_services():
    return render_template("rubika.html")


@app.route("/rubika/popup-channel", methods=["GET", "POST"])
def rubika_popup_channel():
    dashboard_mode = request.values.get("from_dashboard") == "1"

    if dashboard_mode and not customer_logged_in():
        return redirect(url_for(
            "customer_login",
            next=request.full_path.rstrip("?")
        ))

    session.setdefault("csrf_token", secrets.token_hex(32))

    draft = session.get("rubika_popup_draft")
    if not isinstance(draft, dict) or draft.get("kind") != "popup":
        draft = None

    # ثبت پیش‌نویس مهمان
    if not dashboard_mode:
        error = None

        if request.method == "POST":
            submitted = request.form.get("csrf_token", "")
            saved = session.get("csrf_token", "")

            channel_link = request.form.get("channel_link", "").strip()
            ad_text = request.form.get("ad_text", "").strip()
            details = request.form.get("details", "").strip()

            guest_draft = {
                "kind": "popup",
                "channel_link": channel_link,
                "ad_text": ad_text,
                "details": details
            }

            if not saved or not secrets.compare_digest(submitted, saved):
                error = "درخواست نامعتبر است؛ صفحه را تازه‌سازی کن."

            if not error and request.form.get("terms") != "yes":
                error = "برای ادامه باید شرایط سفارش را بپذیری."

            if not error and not re.fullmatch(
                r"(?:https?://)?(?:www\.)?rubika\.ir/[A-Za-z0-9_]{3,64}/?",
                channel_link
            ):
                error = "لینک کانال روبیکا معتبر نیست."

            if not error and (not ad_text or len(ad_text) > 2000):
                error = "متن تبلیغاتی الزامی است و نباید بیشتر از 2000 کاراکتر باشد."

            if not error and len(details) > 1000:
                error = "توضیحات تکمیلی نباید بیشتر از 1000 کاراکتر باشد."

            if not error:
                session["rubika_popup_draft"] = guest_draft
                return redirect(url_for(
                    "customer_register",
                    next=url_for(
                        "rubika_popup_channel",
                        from_dashboard=1,
                        resume=1
                    )
                ))

            draft = guest_draft

        return render_template(
            "rubika_popup_channel.html",
            dashboard_mode=False,
            csrf_token=session["csrf_token"],
            draft=draft,
            error=error
        )

    error = None
    order = None

    if request.method == "POST":
        draft = {
            "kind": "popup",
            "channel_link": request.form.get("channel_link", "").strip(),
            "ad_text": request.form.get("ad_text", "").strip(),
            "details": request.form.get("details", "").strip()
        }
        submitted = request.form.get("csrf_token", "")
        saved = session.get("csrf_token", "")

        if not saved or not secrets.compare_digest(submitted, saved):
            error = "درخواست نامعتبر است؛ صفحه را تازه‌سازی کن."

        if not error and request.form.get("terms") != "yes":
            error = "برای ثبت سفارش باید شرایط را بپذیری."

        channel_link = request.form.get("channel_link", "").strip()
        ad_text = request.form.get("ad_text", "").strip()
        details = request.form.get("details", "").strip()
        uploaded = request.files.get("banner")

        if not error and not re.fullmatch(
            r"(?:https?://)?(?:www\.)?rubika\.ir/[A-Za-z0-9_]{3,64}/?",
            channel_link
        ):
            error = "لینک کانال روبیکا معتبر نیست."

        if not error and (not ad_text or len(ad_text) > 2000):
            error = "متن تبلیغاتی الزامی است و نباید بیشتر از 2000 کاراکتر باشد."

        if not error and len(details) > 1000:
            error = "توضیحات تکمیلی نباید بیشتر از 1000 کاراکتر باشد."

        if not error and (not uploaded or not uploaded.filename):
            error = "لطفاً تصویر بنر تبلیغاتی را انتخاب کن."

        content = b""
        extension = ""

        if not error:
            extension = Path(uploaded.filename).suffix.lower()
            if extension not in ALLOWED_POPUP_BANNERS:
                error = "فقط تصویر JPG، PNG یا WEBP پذیرفته می‌شود."
            else:
                content = uploaded.read(5 * 1024 * 1024 + 1)
                if len(content) > 5 * 1024 * 1024:
                    error = "حجم بنر نباید بیشتر از 5 مگابایت باشد."

        if not error:
            valid_image = (
                (extension in (".jpg", ".jpeg") and content.startswith(b"\xff\xd8\xff"))
                or (extension == ".png" and content.startswith(b"\x89PNG\r\n\x1a\n"))
                or (
                    extension == ".webp"
                    and len(content) >= 12
                    and content[:4] == b"RIFF"
                    and content[8:12] == b"WEBP"
                )
            )
            if not valid_image:
                error = "فایل انتخاب‌شده تصویر معتبر نیست."

        if not error:
            with get_db() as conn:
                user = conn.execute(
                    "SELECT username, full_name FROM users WHERE id = ? AND is_active = 1",
                    (session["customer_id"],)
                ).fetchone()

            if not user:
                session.clear()
                return redirect(url_for("customer_login"))

            filename = secrets.token_hex(20) + extension
            destination = POPUP_BANNER_DIR / filename
            destination.write_bytes(content)

            customer_name = (user["username"] or user["full_name"] or "کاربر ROYAL TIRY")
            order_code = (
                "RT-" + datetime.now().strftime("%Y%m%d")
                + "-" + secrets.token_hex(3).upper()
            )
            payment_token = secrets.token_urlsafe(32)
            total_price = 1700000
            order_details = (
                "متن تبلیغاتی: " + ad_text
                + "\nتوضیحات: " + (details or "ندارد")
            )

            try:
                with get_db() as conn:
                    conn.execute("""
                        INSERT INTO orders (
                            order_code, created_at, customer_name,
                            contact_id, channel_link, quantity,
                            plan_code, plan_title, unit_price,
                            total_price, details, status, customer_id,
                            payment_token, popup_banner_filename
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        order_code,
                        datetime.now().isoformat(timespec="seconds"),
                        customer_name,
                        "",
                        channel_link,
                        1,
                        "rubika_popup_channel",
                        "تبلیغات پاپ‌آپ کانال روبیکا",
                        total_price,
                        total_price,
                        order_details,
                        "pending_payment",
                        session["customer_id"],
                        payment_token,
                        filename
                    ))
            except Exception:
                if destination.is_file():
                    destination.unlink()
                raise

            order = {
                "code": order_code,
                "name": customer_name,
                "channel": channel_link,
                "target_label": "لینک کانال",
                "quantity": 1,
                "plan": "تبلیغات پاپ‌آپ کانال روبیکا",
                "total": total_price,
                "payment_token": payment_token
            }
            order.update(get_order_payment_info(payment_token))

            session.pop("rubika_popup_draft", None)
            draft = None

            try:
                send_order_notification(order, order_details)
            except Exception:
                app.logger.exception("Popup order notification failed.")

            session["csrf_token"] = secrets.token_hex(32)

    return render_template(
        "rubika_popup_channel.html",
        dashboard_mode=True,
        csrf_token=session["csrf_token"],
        error=error,
        order=order,
        payment_config=PAYMENT_CONFIG,
        draft=draft
    )



def get_rubika_credentials():
    token = os.environ.get("RUBIKA_BOT_TOKEN", "")
    owner_id = os.environ.get("RUBIKA_OWNER_ID", "")
    if token and owner_id:
        return token, owner_id

    bot_file = Path.home() / "shop_tiry_new.py"
    try:
        tree = ast.parse(bot_file.read_text(encoding="utf-8"))
        values = {}
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in {"TOKEN", "OWNER_ID"}:
                        values[target.id] = ast.literal_eval(node.value)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if node.target.id in {"TOKEN", "OWNER_ID"} and node.value is not None:
                    values[node.target.id] = ast.literal_eval(node.value)
        token = token or values.get("TOKEN", "")
        owner_id = owner_id or str(values.get("OWNER_ID", ""))
    except (OSError, SyntaxError, ValueError, TypeError):
        pass

    if not token or not owner_id:
        raise RuntimeError("تنظیمات اعلان روبیکا در دسترس نیست.")
    return str(token), str(owner_id)


def send_order_notification(order, details=""):
    token, owner_id = get_rubika_credentials()

    message = (
        "💎 سفارش جدید سایت ROYAL TIRY\n"
        "━━━━━━━━━━━━━━\n"
        f"🧾 کد سفارش: {order['code']}\n"
        f"👤 نام مشتری: {order['name']}\n"
        f"🔗 {order.get('target_label', 'لینک کانال')}: {order['channel']}\n"
        f"👥 تعداد: {order['quantity']:,}\n"
        f"📦 پلن: {order['plan']}\n"
        f"💰 مبلغ: {order['total']:,} تومان\n"
        f"📝 توضیحات: {details or 'ندارد'}\n"
        "⏳ وضعیت: در انتظار پرداخت\n"
        "━━━━━━━━━━━━━━"
    )

    async def send():
        client = BotClient(
            token,
            timeout=8,
            max_retries=1,
            auto_discover_plugins=False,
            parse_mode=None
        )
        try:
            await client.start()
            await client.send_message(owner_id, message)
        finally:
            await client.close()

    asyncio.run(send())


@app.route("/rubika/fake-members", methods=["GET", "POST"])
def rubika_fake_members():
    dashboard_mode = request.values.get("from_dashboard") == "1"
    if dashboard_mode and not customer_logged_in():
        return redirect(url_for("customer_login", next=request.full_path))

    session.setdefault("csrf_token", secrets.token_hex(32))

    error = None
    order = None
    draft = session.get('pending_rubika_order')
    if (not customer_logged_in() or not isinstance(draft, dict) or draft.get('kind') != 'fake'):
        draft = None

    if request.method == "POST":
        submitted_token = request.form.get("csrf_token", "")
        if not secrets.compare_digest(
            submitted_token, session.get("csrf_token", "")
        ):
            error = "درخواست معتبر نیست. صفحه را تازه‌سازی کن."

        customer_name = (session.get("customer_name") or "مشتری سایت").strip()
        contact_id = ""  # فیلد ارتباطی از فرم حذف شده است
        channel_link = request.form.get("channel_link", "").strip()
        details = request.form.get("details", "").strip()
        plan_code = request.form.get("plan_code", "")
        terms = request.form.get("terms")

        try:
            quantity = int(request.form.get("quantity", "0"))
        except (TypeError, ValueError):
            quantity = 0

        if not error and not (
            re.fullmatch(r"@?[A-Za-z0-9_]{3,64}", channel_link)
            or re.fullmatch(
                r"https?://(www\.)?rubika\.ir/[A-Za-z0-9_]{3,64}/?",
                channel_link
            )
        ):
            error = "لینک کانال را به شکل @username یا لینک روبیکا وارد کن."

        if not error and not 100 <= quantity <= 100000:
            error = "تعداد سفارش باید بین 100 تا 100000 باشد."

        if not error and plan_code not in PLANS:
            error = "لطفاً یکی از پلن‌ها را انتخاب کن."

        if not error and len(details) > 1000:
            error = "توضیحات اضافی نباید بیشتر از 1000 کاراکتر باشد."

        if not error and terms != "yes":
            error = "برای ثبت سفارش باید شرایط محصول را تأیید کنی."

        if not error and not customer_logged_in():
            session['pending_rubika_order'] = {
                'kind': 'fake',
                'plan_code': plan_code,
                'channel_link': channel_link,
                'quantity': quantity,
                'details': details,
            }
            return redirect(url_for(
                'customer_register',
                next=url_for('rubika_fake_members', resume='1')
            ))

        if not error:
            plan = PLANS[plan_code]
            total_price = plan["price"] * quantity // 1000
            order_code = (
                "RT-" + datetime.now().strftime("%Y%m%d")
                + "-" + secrets.token_hex(3).upper()
            )
            payment_token = secrets.token_urlsafe(32)

            with get_db() as conn:
                conn.execute("""
                    INSERT INTO orders (
                        order_code, created_at, customer_name,
                        contact_id, channel_link, quantity,
                        plan_code, plan_title, unit_price,
                        total_price, details, status, customer_id,
                        payment_token
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    order_code,
                    datetime.now().isoformat(timespec="seconds"),
                    customer_name,
                    contact_id,
                    channel_link,
                    quantity,
                    plan_code,
                    plan["title"],
                    plan["price"],
                    total_price,
                    details,
                    "pending_payment",
                    session.get("customer_id")
                    if isinstance(session.get("customer_id"), int)
                    else None,
                    payment_token
                ))

            order = {
                "code": order_code,
                "name": customer_name,
                "channel": channel_link,
                "quantity": quantity,
                "plan": plan["title"],
                "total": total_price,
                "payment_token": payment_token
            }
            order.update(get_order_payment_info(payment_token))
            try:
                send_order_notification(order, details)
                app.logger.info("Order notification sent: %s", order_code)
            except Exception:
                app.logger.exception("Order notification failed.")

            session.pop("pending_rubika_order", None)
            session["csrf_token"] = secrets.token_hex(32)

    return render_template(
        "rubika_fake_members.html",
        plans=PLANS,
        error=error,
        order=order,
        csrf_token=session["csrf_token"],
        payment_config=PAYMENT_CONFIG,
        draft=draft,
        is_logged_in=customer_logged_in(),
        dashboard_mode=dashboard_mode
    )



@app.route("/rubika/active-members", methods=["GET", "POST"])
def rubika_active_members():
    dashboard_mode = request.values.get("from_dashboard") == "1"
    if dashboard_mode and not customer_logged_in():
        return redirect(url_for("customer_login", next=request.full_path))

    session.setdefault("csrf_token", secrets.token_hex(32))

    error = None
    order = None
    draft = session.get('pending_rubika_order')
    if (not customer_logged_in() or not isinstance(draft, dict) or draft.get('kind') != 'active'):
        draft = None

    if request.method == "POST":
        submitted_token = request.form.get("csrf_token", "")
        if not secrets.compare_digest(
            submitted_token, session.get("csrf_token", "")
        ):
            error = "درخواست معتبر نیست. صفحه را تازه‌سازی کن."

        customer_name = (session.get("customer_name") or "مشتری سایت").strip()
        contact_id = ""  # فیلد ارتباطی از فرم حذف شده است
        channel_link = request.form.get("channel_link", "").strip()
        details = request.form.get("details", "").strip()
        plan_code = request.form.get("plan_code", "")
        terms = request.form.get("terms")

        try:
            quantity = int(request.form.get("quantity", "0"))
        except (TypeError, ValueError):
            quantity = 0

        if not error and not (
            re.fullmatch(r"@?[A-Za-z0-9_]{3,64}", channel_link)
            or re.fullmatch(
                r"https?://(www\.)?rubika\.ir/[A-Za-z0-9_]{3,64}/?",
                channel_link
            )
        ):
            error = "لینک کانال را به شکل @username یا لینک روبیکا وارد کن."

        if not error and quantity != 1000:
            error = "تعداد این سرویس دقیقاً باید 1000 ممبر باشد."

        if not error and plan_code not in ACTIVE_PLANS:
            error = "لطفاً یکی از پلن‌ها را انتخاب کن."

        if not error and len(details) > 1000:
            error = "توضیحات اضافی نباید بیشتر از 1000 کاراکتر باشد."

        if not error and terms != "yes":
            error = "برای ثبت سفارش باید شرایط محصول را تأیید کنی."

        if not error and not customer_logged_in():
            session['pending_rubika_order'] = {
                'kind': 'active',
                'plan_code': plan_code,
                'channel_link': channel_link,
                'quantity': quantity,
                'details': details,
            }
            return redirect(url_for(
                'customer_register',
                next=url_for('rubika_active_members', resume='1')
            ))

        if not error:
            plan = ACTIVE_PLANS[plan_code]
            total_price = plan["price"] * quantity // 1000
            order_code = (
                "RT-" + datetime.now().strftime("%Y%m%d")
                + "-" + secrets.token_hex(3).upper()
            )
            payment_token = secrets.token_urlsafe(32)

            with get_db() as conn:
                conn.execute("""
                    INSERT INTO orders (
                        order_code, created_at, customer_name,
                        contact_id, channel_link, quantity,
                        plan_code, plan_title, unit_price,
                        total_price, details, status, customer_id,
                        payment_token
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    order_code,
                    datetime.now().isoformat(timespec="seconds"),
                    customer_name,
                    contact_id,
                    channel_link,
                    quantity,
                    plan_code,
                    plan["title"],
                    plan["price"],
                    total_price,
                    details,
                    "pending_payment",
                    session.get("customer_id")
                    if isinstance(session.get("customer_id"), int)
                    else None,
                    payment_token
                ))

            order = {
                "code": order_code,
                "name": customer_name,
                "channel": channel_link,
                "quantity": quantity,
                "plan": plan["title"],
                "total": total_price,
                "payment_token": payment_token
            }
            order.update(get_order_payment_info(payment_token))
            try:
                send_order_notification(order, details)
                app.logger.info("Order notification sent: %s", order_code)
            except Exception:
                app.logger.exception("Order notification failed.")

            session.pop("pending_rubika_order", None)
            session["csrf_token"] = secrets.token_hex(32)

    return render_template(
        "rubika_active_members.html",
        plans=ACTIVE_PLANS,
        error=error,
        order=order,
        csrf_token=session["csrf_token"],
        payment_config=PAYMENT_CONFIG,
        draft=draft,
        is_logged_in=customer_logged_in(),
        dashboard_mode=dashboard_mode
    )



# ============== ROYAL TIRY CUSTOMER ACCOUNTS ==============

def customer_logged_in():
    return isinstance(session.get("customer_id"), int)


def valid_customer_csrf():
    submitted = request.form.get("csrf_token", "")
    saved = session.get("customer_csrf_token", "")
    return bool(saved) and secrets.compare_digest(submitted, saved)


@app.route("/register", methods=["GET", "POST"])
def customer_register():
    session.setdefault("customer_csrf_token", secrets.token_hex(32))
    error = None
    next_url = safe_next_url(request.values.get("next", ""))

    if request.method == "POST":
        if not valid_customer_csrf():
            error = "درخواست نامعتبر است؛ صفحه را تازه‌سازی کن."
        else:
            username = request.form.get("username", "").strip()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            confirm = request.form.get("confirm_password", "")

            if not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", username):
                error = "نام کاربری باید ۳ تا ۳۰ حرف انگلیسی، عدد یا علامت . _ - باشد."
            elif not re.fullmatch(r"[A-Za-z0-9._%+-]+@gmail\.com", email):
                error = "لطفاً یک آدرس معتبر Gmail وارد کن."
            elif not re.fullmatch(r"[0-9]{4}", password):
                error = "رمز عبور باید دقیقاً ۴ رقم انگلیسی باشد."
            elif password != confirm:
                error = "تکرار رمز عبور مطابقت ندارد."
            else:
                try:
                    with get_db() as conn:
                        cursor = conn.execute("""
                            INSERT INTO users
                            (full_name, phone, username, email, password_hash, created_at)
                            VALUES (?, NULL, ?, ?, ?, ?)
                        """, (
                            username,
                            username,
                            email,
                            generate_password_hash(password),
                            datetime.now().isoformat(timespec="seconds")
                        ))
                        customer_id = cursor.lastrowid

                        bonus_time = datetime.now().isoformat(timespec="seconds")
                        bonus_ref = f"welcome_bonus:user:{customer_id}"

                        bonus = conn.execute("""
                            INSERT OR IGNORE INTO wallet_transactions (
                                user_id, order_id, amount, transaction_type,
                                description, reference_key, created_at
                            ) VALUES (?, NULL, ?, ?, ?, ?, ?)
                        """, (
                            customer_id,
                            50000,
                            "welcome_bonus",
                            "هدیه خوش‌آمدگویی ثبت‌نام",
                            bonus_ref,
                            bonus_time
                        ))

                        if bonus.rowcount != 1:
                            raise sqlite3.IntegrityError(
                                "هدیه خوش‌آمدگویی قبلاً ثبت شده است."
                            )

                        conn.execute("""
                            UPDATE users
                            SET wallet_balance = COALESCE(wallet_balance, 0) + 50000
                            WHERE id = ?
                        """, (customer_id,))

                    session["customer_id"] = customer_id
                    session["customer_name"] = username
                    session["customer_csrf_token"] = secrets.token_hex(32)
                    return redirect(next_url)

                except sqlite3.IntegrityError:
                    with get_db() as conn:
                        same_username = conn.execute(
                            "SELECT 1 FROM users WHERE username = ? COLLATE NOCASE",
                            (username,)
                        ).fetchone()
                        same_email = conn.execute(
                            "SELECT 1 FROM users WHERE email = ? COLLATE NOCASE",
                            (email,)
                        ).fetchone()
                    if same_username:
                        error = "این نام کاربری قبلاً ثبت شده است."
                    elif same_email:
                        error = "این جیمیل قبلاً ثبت‌نام کرده است."
                    else:
                        error = "ثبت‌نام انجام نشد؛ دوباره تلاش کن."

    return render_template(
        "register.html",
        error=error,
        csrf_token=session["customer_csrf_token"],
        next_url=next_url
    )


@app.route("/login", methods=["GET", "POST"])
def customer_login():
    session.setdefault("customer_csrf_token", secrets.token_hex(32))
    error = None
    next_url = safe_next_url(request.values.get("next", ""))

    if request.method == "POST":
        if not valid_customer_csrf():
            error = "درخواست نامعتبر است؛ صفحه را تازه‌سازی کن."
        else:
            identifier = request.form.get("identifier", "").strip()
            password = request.form.get("password", "")

            with get_db() as conn:
                user = conn.execute("""
                    SELECT id, username, email, full_name, password_hash
                    FROM users
                    WHERE (
                        username = ? COLLATE NOCASE
                        OR email = ? COLLATE NOCASE
                        OR phone = ?
                    ) AND is_active = 1
                """, (identifier, identifier, identifier)).fetchone()

            if user and check_password_hash(user["password_hash"], password):
                session["customer_id"] = user["id"]
                session["customer_name"] = (
                    user["username"] or user["full_name"] or "کاربر ROYAL TIRY"
                )
                session["customer_csrf_token"] = secrets.token_hex(32)
                return redirect(next_url)

            error = "نام کاربری یا جیمیل یا رمز عبور اشتباه است."

    return render_template(
        "login.html",
        error=error,
        csrf_token=session["customer_csrf_token"],
        next_url=next_url
    )


@app.route("/logout", methods=["POST"])
def customer_logout():
    if not customer_logged_in():
        return redirect(url_for("home"))

    if not valid_customer_csrf():
        return "درخواست نامعتبر است.", 400

    session.pop("customer_id", None)
    session.pop("customer_name", None)
    session["customer_csrf_token"] = secrets.token_hex(32)
    return redirect(url_for("home"))




@app.route("/my-orders")
def customer_orders():
    if not customer_logged_in():
        return redirect(url_for("customer_login"))

    with get_db() as conn:
        orders = conn.execute("""
            SELECT *
            FROM orders
            WHERE customer_id = ?
            ORDER BY id DESC
        """, (session["customer_id"],)).fetchall()

    with get_db() as conn:
        user = conn.execute(
            "SELECT wallet_balance FROM users WHERE id = ?",
            (session["customer_id"],)
        ).fetchone()

    return render_template(
        "my_orders.html",
        orders=orders,
        statuses=ADMIN_STATUSES,
        wallet_balance=user["wallet_balance"] if user else 0
    )



@app.route("/wallet/history")
def wallet_history():
    if not customer_logged_in():
        return redirect(url_for("customer_login", next="/wallet/history"))

    with get_db() as conn:
        user = conn.execute(
            "SELECT wallet_balance FROM users WHERE id = ? AND is_active = 1",
            (session["customer_id"],)
        ).fetchone()

        if not user:
            session.pop("customer_id", None)
            return redirect(url_for("customer_login"))

        transactions = conn.execute("""
            SELECT amount, transaction_type, description, created_at, order_id
            FROM wallet_transactions
            WHERE user_id = ?
            ORDER BY id DESC
        """, (session["customer_id"],)).fetchall()

    transaction_labels = {
        "wheel_prize": "جایزه گردونه شانس",
        "order_debit": "پرداخت سفارش",
        "order_refund": "بازگشت وجه سفارش",
    }

    return render_template(
        "wallet_history.html",
        wallet_balance=user["wallet_balance"],
        transactions=transactions,
        transaction_labels=transaction_labels
    )


# ============== ROYAL TIRY ADMIN PANEL ==============

ADMIN_STATUSES = {
    "pending_payment": "در انتظار پرداخت",
    "paid": "پرداخت تأیید شد",
    "in_progress": "در حال انجام",
    "completed": "تکمیل شد",
    "rejected": "رد شد"
}


def admin_logged_in():
    return session.get("admin_authenticated") is True


def valid_admin_csrf():
    submitted = request.form.get("csrf_token", "")
    saved = session.get("admin_csrf_token", "")
    return bool(saved) and secrets.compare_digest(submitted, saved)


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if admin_logged_in():
        return redirect(url_for("admin_orders"))

    session.setdefault("admin_csrf_token", secrets.token_hex(32))
    error = None

    if request.method == "POST":
        if not valid_admin_csrf():
            error = "درخواست نامعتبر است؛ صفحه را تازه‌سازی کن."
        else:
            username = request.form.get("username", "")
            password = request.form.get("password", "")

            correct_user = secrets.compare_digest(
                username, str(ADMIN_CONFIG["username"])
            )
            correct_password = check_password_hash(
                ADMIN_CONFIG["password_hash"], password
            )

            if correct_user and correct_password:
                session.pop("admin_authenticated", None)
                session.pop("admin_csrf_token", None)
                session["admin_authenticated"] = True
                session["admin_csrf_token"] = secrets.token_hex(32)
                return redirect(url_for("admin_orders"))

            error = "نام کاربری یا رمز عبور اشتباه است."

    return render_template(
        "admin_login.html",
        error=error,
        csrf_token=session["admin_csrf_token"]
    )


@app.route("/admin/orders")
def admin_orders():
    if not admin_logged_in():
        return redirect(url_for("admin_login"))

    session.setdefault("admin_csrf_token", secrets.token_hex(32))

    with get_db() as conn:
        orders = conn.execute(
            "SELECT * FROM orders ORDER BY id DESC"
        ).fetchall()

    return render_template(
        "admin_orders.html",
        orders=orders,
        statuses=ADMIN_STATUSES,
        csrf_token=session["admin_csrf_token"]
    )


@app.route("/admin/order/<int:order_id>/status", methods=["POST"])
def admin_update_order_status(order_id):
    if not admin_logged_in():
        return redirect(url_for("admin_login"))

    if not valid_admin_csrf():
        return "درخواست نامعتبر است.", 400

    new_status = request.form.get("status", "")
    if new_status not in ADMIN_STATUSES:
        return "وضعیت انتخاب‌شده معتبر نیست.", 400

    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        order = conn.execute(
            "SELECT * FROM orders WHERE id = ?", (order_id,)
        ).fetchone()

        if not order:
            return "سفارش پیدا نشد.", 404

        if order["status"] == "expired" and new_status != "expired":
            return "این سفارش منقضی شده است و امکان تأیید مجدد آن وجود ندارد.", 400

        if order["status"] == "rejected" and new_status != "rejected":
            return (
                "این سفارش قبلاً رد شده است؛ برای ادامه خرید باید سفارش جدید ثبت شود.",
                400
            )

        if new_status == "expired" and order["status"] != "expired":
            return "انقضای سفارش به‌صورت خودکار انجام می‌شود.", 400

        # A refunded order cannot be reactivated without a new payment.
        if order["wallet_refunded"] and new_status != "rejected":
            return (
                "این سفارش قبلاً رد شده و مبلغ کیف پول آن برگشته است؛ "
                "برای ادامه خرید باید سفارش جدید ثبت شود.",
                400
            )

        # Refund the wallet portion only once when an order is rejected.
        if (
            new_status == "rejected"
            and order["status"] != "rejected"
            and order["customer_id"] is not None
            and order["wallet_used"] > 0
            and not order["wallet_refunded"]
        ):
            refund_amount = int(order["wallet_used"])

            inserted = conn.execute("""
                INSERT OR IGNORE INTO wallet_transactions (
                    user_id, order_id, amount, transaction_type,
                    description, reference_key, created_at
                )
                VALUES (?, ?, ?, 'order_refund', ?, ?, ?)
            """, (
                order["customer_id"],
                order_id,
                refund_amount,
                "بازگشت وجه سفارش " + order["order_code"],
                "order:" + str(order_id) + ":refund",
                datetime.now().isoformat(timespec="seconds")
            ))

            if inserted.rowcount == 1:
                conn.execute("""
                    UPDATE users
                    SET wallet_balance = wallet_balance + ?
                    WHERE id = ?
                """, (refund_amount, order["customer_id"]))

            conn.execute("""
                UPDATE orders
                SET wallet_refunded = 1, status = ?
                WHERE id = ?
            """, (new_status, order_id))
        else:
            conn.execute(
                "UPDATE orders SET status = ? WHERE id = ?",
                (new_status, order_id)
            )

    session["admin_csrf_token"] = secrets.token_hex(32)
    return redirect(url_for("admin_orders"))


@app.route("/admin/logout", methods=["POST"])
def admin_logout():
    if not admin_logged_in():
        return redirect(url_for("admin_login"))

    if not valid_admin_csrf():
        return "درخواست نامعتبر است.", 400

    session.pop("admin_authenticated", None)
    session.pop("admin_csrf_token", None)
    return redirect(url_for("admin_login"))





def send_receipt_notification(order, receipt_path, send_message=True, send_photo=True):
    token, owner_id = get_rubika_credentials()
    receipt_path = Path(receipt_path)
    if not receipt_path.is_file():
        raise RuntimeError("فایل تصویر رسید برای ارسال پیدا نشد.")

    message = (
        "🧾 رسید پرداخت جدید در سایت ROYAL TIRY\\n"
        "━━━━━━━━━━━━━━\\n"
        f"کد سفارش: {order['order_code']}\\n"
        f"نام مشتری: {order['customer_name']}\\n"
        f"مبلغ: {order['total_price']:,} تومان\\n"
        f"کانال: {order['channel_link']}\\n"
        "📷 تصویر رسید در پنل مدیریت سایت قابل مشاهده است.\\n"
        "━━━━━━━━━━━━━━"
    )

    async def send():
        client = BotClient(
            token, timeout=8, max_retries=1,
            auto_discover_plugins=False, parse_mode=None
        )
        try:
            await client.start()

            # پیام متنی فقط یک بار ارسال می‌شود.
            if send_message:
                await client.send_message(owner_id, message)

            if send_photo:
                # در صورت خطا، فقط ارسال تصویر تکرار می‌شود.
                last_error = None
                for attempt in range(3):
                    try:
                        await client.send_file(
                            owner_id,
                            file=receipt_path,
                            type="Image"
                        )
                        return
                    except Exception as exc:
                        last_error = exc
                        if attempt < 2:
                            await asyncio.sleep(attempt + 1)
    
                raise RuntimeError(
                    "ارسال تصویر رسید پس از سه تلاش ناموفق بود."
                ) from last_error
        finally:
            await client.close()

    asyncio.run(send())


@app.route("/payment/<payment_token>", methods=["POST"])
def upload_payment_receipt(payment_token):
    submitted = request.form.get("csrf_token", "")
    saved = session.get("csrf_token", "")

    if not saved or not secrets.compare_digest(submitted, saved):
        return "درخواست نامعتبر است؛ صفحه سفارش را تازه‌سازی کن.", 400

    with get_db() as conn:
        order = conn.execute(
            "SELECT * FROM orders WHERE payment_token = ?",
            (payment_token,)
        ).fetchone()

    if not order:
        abort(404)

    # سفارش داشبورد فقط توسط صاحب حساب قابل پرداخت است.
    if order["customer_id"] is not None:
        if not customer_logged_in():
            return redirect(url_for(
                "customer_login",
                next=url_for("upload_payment_receipt", payment_token=payment_token)
            ))
        if int(order["customer_id"]) != int(session["customer_id"]):
            abort(403)

        if order["wallet_refunded"]:
            return "این سفارش رد شده و مبلغ کیف پول برگشته است؛ لطفاً سفارش جدید ثبت کنید.", 400

        if int(order["bank_due"] or 0) <= 0:
            return "این سفارش کامل از کیف پول پرداخت شده و نیازی به رسید ندارد.", 400

    if order["status"] != "pending_payment":
        return "این سفارش در وضعیت ارسال رسید نیست؛ برای سفارش ردشده، سفارش جدید ثبت کنید.", 400

    if order["receipt_filename"]:
        return "برای این سفارش قبلاً رسید ارسال شده است.", 400

    if not PAYMENT_CONFIG.get("card_number") or not PAYMENT_CONFIG.get("card_holder"):
        return "اطلاعات کارت هنوز توسط مدیر تنظیم نشده است.", 503

    uploaded = request.files.get("receipt")
    if not uploaded or not uploaded.filename:
        return "لطفاً تصویر رسید را انتخاب کن.", 400

    extension = Path(uploaded.filename).suffix.lower()
    if extension not in ALLOWED_RECEIPTS:
        return "فقط تصویر JPG، PNG یا WEBP پذیرفته می‌شود.", 400

    content = uploaded.read(5 * 1024 * 1024 + 1)
    if len(content) > 5 * 1024 * 1024:
        return "حجم تصویر نباید بیشتر از 5 مگابایت باشد.", 400

    valid_image = (
        (extension in (".jpg", ".jpeg") and content.startswith(b"\xff\xd8\xff"))
        or (extension == ".png" and content.startswith(b"\x89PNG\r\n\x1a\n"))
        or (
            extension == ".webp"
            and len(content) >= 12
            and content[:4] == b"RIFF"
            and content[8:12] == b"WEBP"
        )
    )
    if not valid_image:
        return "فایل انتخاب‌شده تصویر معتبر نیست.", 400

    filename = secrets.token_hex(20) + extension
    destination = UPLOAD_DIR / filename
    destination.write_bytes(content)

    old_filename = order["receipt_filename"]
    uploaded_at = datetime.now().isoformat(timespec="seconds")
    payment_cutoff = (
        datetime.now() - timedelta(hours=24)
    ).isoformat(timespec="seconds")

    with get_db() as conn:
        result = conn.execute("""
            UPDATE orders
            SET receipt_filename = ?,
                receipt_uploaded_at = ?
            WHERE id = ?
              AND status = 'pending_payment'
              AND COALESCE(receipt_filename, '') = ''
              AND COALESCE(wallet_refunded, 0) = 0
              AND created_at > ?
        """, (
            filename,
            uploaded_at,
            order["id"],
            payment_cutoff
        ))

        receipt_saved = result.rowcount == 1

        if receipt_saved:
            conn.execute("""
                INSERT INTO receipt_notifications (
                    order_id, receipt_filename, status,
                    next_attempt_at, created_at, updated_at
                ) VALUES (?, ?, 'pending', 0, ?, ?)
            """, (
                order["id"], filename, uploaded_at, uploaded_at
            ))

    if not receipt_saved:
        destination.unlink(missing_ok=True)
        return (
            "مهلت پرداخت این سفارش تمام شده یا وضعیت آن تغییر کرده است؛ "
            "لطفاً سفارش جدید ثبت کنید.",
            400
        )

    if old_filename:
        old_path = UPLOAD_DIR / Path(old_filename).name
        if old_path.is_file():
            old_path.unlink()

    app.logger.info(
        "Receipt notification queued: %s", order["order_code"]
    )

    return (
        "<!doctype html><html lang='fa' dir='rtl'><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<body style='font-family:tahoma;text-align:center;padding:35px'>"
        "<h2>✅ رسید شما با موفقیت دریافت شد</h2>"
        "<p>پس از بررسی مدیر، وضعیت سفارش مشخص می‌شود.</p>"
        + (
            "<a href='/dashboard'>بازگشت به داشبورد</a>"
            if order["customer_id"] is not None
            else "<a href='/'>بازگشت به سایت</a>"
        )
        + "</body></html>"
    )


@app.route("/admin/receipt/<int:order_id>")
def admin_view_receipt(order_id):
    if not admin_logged_in():
        return redirect(url_for("admin_login"))

    with get_db() as conn:
        order = conn.execute(
            "SELECT receipt_filename FROM orders WHERE id = ?",
            (order_id,)
        ).fetchone()

    if not order or not order["receipt_filename"]:
        abort(404)

    filename = Path(order["receipt_filename"]).name
    path = UPLOAD_DIR / filename

    if not path.is_file():
        abort(404)

    mime_types = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }

    return send_file(
        path,
        mimetype=mime_types.get(path.suffix.lower(), "application/octet-stream"),
        as_attachment=False,
        download_name=filename
    )



@app.route("/admin/popup-banner/<int:order_id>")
def admin_view_popup_banner(order_id):
    if not admin_logged_in():
        return redirect(url_for("admin_login"))

    with get_db() as conn:
        order = conn.execute(
            "SELECT popup_banner_filename FROM orders WHERE id = ?",
            (order_id,)
        ).fetchone()

    if not order or not order["popup_banner_filename"]:
        abort(404)

    filename = Path(order["popup_banner_filename"]).name
    path = POPUP_BANNER_DIR / filename

    if not path.is_file() or path.suffix.lower() not in ALLOWED_POPUP_BANNERS:
        abort(404)

    mime_types = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }

    return send_file(
        path,
        mimetype=mime_types[path.suffix.lower()],
        as_attachment=False,
        download_name=filename
    )



def create_rubino_order(service_code, service_title, fixed_quantity, fixed_price):
    dashboard_mode = request.values.get("from_dashboard") == "1"
    if dashboard_mode and not customer_logged_in():
        return redirect(url_for("customer_login", next=request.full_path))

    session.setdefault("csrf_token", secrets.token_hex(32))
    error = None
    order = None
    draft_key = "rubino_followers_draft"

    draft = session.get(draft_key)
    if not isinstance(draft, dict) or (
        draft.get("kind") != "followers"
        or draft.get("service_code") != service_code
    ):
        draft = None

    if request.method == "POST":
        submitted_token = request.form.get("csrf_token", "")
        if not secrets.compare_digest(
            submitted_token, session.get("csrf_token", "")
        ):
            error = "درخواست معتبر نیست. صفحه را تازه‌سازی کن."

        raw_page_id = request.form.get("page_id", "").strip()
        details = request.form.get("details", "").strip()

        username = None
        if re.fullmatch(r"@[A-Za-z0-9_]{3,64}", raw_page_id):
            username = raw_page_id[1:]
        elif re.fullmatch(r"[A-Za-z0-9_]{3,64}", raw_page_id):
            username = raw_page_id
        else:
            url_match = re.fullmatch(
                r"(?:https?://)?(?:www\.)?rubika\.ir/([A-Za-z0-9_]{3,64})/?",
                raw_page_id,
                re.IGNORECASE
            )
            if url_match:
                username = url_match.group(1)

        normalized_page_id = "@" + username if username else raw_page_id

        draft = {
            "kind": "followers",
            "service_code": service_code,
            "page_id": normalized_page_id,
            "details": details
        }

        if not error and username is None:
            error = "آیدی پیج یا لینک معتبر روبیکا را وارد کن."

        if not error and len(details) > 1000:
            error = "توضیحات اضافی نباید بیشتر از 1000 کاراکتر باشد."

        if not error and request.form.get("terms") != "yes":
            error = "برای ثبت سفارش باید شرایط محصول را تأیید کنی."

        if not error and not dashboard_mode:
            session[draft_key] = draft
            next_url = url_for(
                request.endpoint,
                from_dashboard=1,
                resume=1
            )
            return redirect(url_for("customer_register", next=next_url))

        if not error:
            page_id = normalized_page_id
            customer_name = (session.get("customer_name") or "مشتری سایت").strip()
            order_code = (
                "RT-" + datetime.now().strftime("%Y%m%d")
                + "-" + secrets.token_hex(3).upper()
            )
            payment_token = secrets.token_urlsafe(32)

            with get_db() as conn:
                conn.execute("""
                    INSERT INTO orders (
                        order_code, created_at, customer_name,
                        contact_id, channel_link, quantity,
                        plan_code, plan_title, unit_price,
                        total_price, details, status, customer_id,
                        payment_token
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    order_code,
                    datetime.now().isoformat(timespec="seconds"),
                    customer_name,
                    "",
                    page_id,
                    fixed_quantity,
                    service_code,
                    service_title,
                    fixed_price,
                    fixed_price,
                    details,
                    "pending_payment",
                    session.get("customer_id")
                    if isinstance(session.get("customer_id"), int)
                    else None,
                    payment_token
                ))

            order = {
                "code": order_code,
                "name": customer_name,
                "channel": page_id,
                "quantity": fixed_quantity,
                "plan": service_title,
                "total": fixed_price,
                "payment_token": payment_token,
                "target_label": "آیدی پیج"
            }
            order.update(get_order_payment_info(payment_token))

            try:
                send_order_notification(order, details)
                app.logger.info("Rubino order notification sent: %s", order_code)
            except Exception:
                app.logger.exception("Rubino order notification failed.")

            session.pop(draft_key, None)
            draft = None
            session["csrf_token"] = secrets.token_hex(32)

    return render_template(
        "rubino_order.html",
        service_title=service_title,
        fixed_quantity=fixed_quantity,
        fixed_price=fixed_price,
        error=error,
        order=order,
        draft=draft,
        csrf_token=session["csrf_token"],
        payment_config=PAYMENT_CONFIG,
        dashboard_mode=dashboard_mode
    )


@app.route("/rubika/rubino-100k", methods=["GET", "POST"])
def rubino_100k_followers():
    return create_rubino_order(
        "rubino_100k",
        "پکیج 100K فالوور پیج روبینو",
        100000,
        1900000
    )


@app.route("/rubika/rubino-fake-followers", methods=["GET", "POST"])
def rubino_fake_followers():
    return create_rubino_order(
        "rubino_fake_1000",
        "فالوور فیک پیج روبینو",
        1000,
        35000
    )


@app.route("/rubika/rubino-active-followers", methods=["GET", "POST"])
def rubino_active_followers():
    return create_rubino_order(
        "rubino_active_1000",
        "فالوور فعال پیج روبینو",
        1000,
        75000
    )




@app.route("/rubika/rubino-post-engagement", methods=["GET", "POST"])
def rubino_post_engagement():
    dashboard_mode = request.values.get("from_dashboard") == "1"
    if dashboard_mode and not customer_logged_in():
        return redirect(url_for("customer_login", next=request.full_path))

    session.setdefault("csrf_token", secrets.token_hex(32))
    error = None
    order = None
    draft_key = "rubino_post_engagement_draft"

    draft = session.get(draft_key)
    if not isinstance(draft, dict) or draft.get("kind") != "post_engagement":
        draft = None

    if request.method == "POST":
        submitted_token = request.form.get("csrf_token", "")
        if not secrets.compare_digest(
            submitted_token, session.get("csrf_token", "")
        ):
            error = "درخواست معتبر نیست. صفحه را تازه‌سازی کن."

        post_link = request.form.get("post_link", "").strip()
        details = request.form.get("details", "").strip()
        public_page = request.form.get("public_page") == "yes"

        try:
            quantity = int(request.form.get("quantity", "0"))
        except (TypeError, ValueError):
            quantity = 0

        draft = {
            "kind": "post_engagement",
            "post_link": post_link,
            "quantity": quantity if quantity else request.form.get("quantity", ""),
            "public_page": public_page,
            "details": details
        }

        if not error and not re.fullmatch(
            r"https?://(www\.)?rubika\.ir/post/[A-Za-z0-9_-]+/?",
            post_link,
            re.IGNORECASE
        ):
            error = "لطفاً لینک مستقیم پست روبینو با ساختار صحیح را وارد کن."

        if not error and not 100 <= quantity <= 50000:
            error = "تعداد سفارش باید بین 100 تا 50,000 باشد."

        if not error and not public_page:
            error = "برای ثبت سفارش باید عمومی بودن پیج را تأیید کنی."

        if not error and len(details) > 1000:
            error = "توضیحات اضافی نباید بیشتر از 1000 کاراکتر باشد."

        if not error and request.form.get("terms") != "yes":
            error = "برای ثبت سفارش باید شرایط محصول را تأیید کنی."

        if not error and not dashboard_mode:
            session[draft_key] = draft
            next_url = url_for(
                request.endpoint,
                from_dashboard=1,
                resume=1
            )
            return redirect(url_for("customer_register", next=next_url))

        if not error:
            customer_name = (session.get("customer_name") or "مشتری سایت").strip()
            service_title = "لایک و بازدید پست پیج روبینو"
            unit_price = 25000
            total_price = unit_price * quantity // 1000
            order_code = (
                "RT-" + datetime.now().strftime("%Y%m%d")
                + "-" + secrets.token_hex(3).upper()
            )
            payment_token = secrets.token_urlsafe(32)

            with get_db() as conn:
                conn.execute("""
                    INSERT INTO orders (
                        order_code, created_at, customer_name,
                        contact_id, channel_link, quantity,
                        plan_code, plan_title, unit_price,
                        total_price, details, status, customer_id,
                        payment_token
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    order_code,
                    datetime.now().isoformat(timespec="seconds"),
                    customer_name,
                    "",
                    post_link,
                    quantity,
                    "rubino_post_engagement",
                    service_title,
                    unit_price,
                    total_price,
                    details,
                    "pending_payment",
                    session.get("customer_id")
                    if isinstance(session.get("customer_id"), int)
                    else None,
                    payment_token
                ))

            order = {
                "code": order_code,
                "name": customer_name,
                "channel": post_link,
                "target_label": "لینک پست",
                "quantity": quantity,
                "plan": service_title,
                "total": total_price,
                "payment_token": payment_token
            }
            order.update(get_order_payment_info(payment_token))

            try:
                send_order_notification(order, details)
                app.logger.info("Rubino post order notification sent: %s", order_code)
            except Exception:
                app.logger.exception("Rubino post order notification failed.")

            session.pop(draft_key, None)
            draft = None
            session["csrf_token"] = secrets.token_hex(32)

    return render_template(
        "rubino_post_engagement.html",
        error=error,
        order=order,
        draft=draft,
        csrf_token=session["csrf_token"],
        payment_config=PAYMENT_CONFIG,
        dashboard_mode=dashboard_mode
    )


INSTAGRAM_SERVICES = {
    "blogger": ("فالوور ایرانی بلاگری", 13900000, "مناسب پیج‌های شخصی، تبلیغاتی و برندها."),
    "vip": ("فالوور ایرانی VIP", 5800000, "پلن با کیفیت بالاتر برای ظاهر حرفه‌ای‌تر پیج."),
    "gold": ("فالوور ایرانی طلایی", 850000, "گزینه‌ای متعادل برای افزایش دنبال‌کنندگان."),
    "silver": ("فالوور ایرانی نقره‌ای", 420000, "پلنی اقتصادی‌تر با پروفایل‌های متنوع."),
    "economy": ("فالوور فعال اقتصادی", 140000, "گزینه مقرون‌به‌صرفه با احتمال ریزش بیشتر."),
    "fake": ("فالوور فیک ایرانی", 320000, "افزایش عدد دنبال‌کنندگان؛ ماندگاری ممکن است محدود باشد."),
    "foreign": ("فالوور خارجی", 220000, "افزایش دنبال‌کنندگان با پروفایل‌های خارجی."),
    "european": ("فالوور اروپایی", 540000, "گزینه خارجی با تمرکز بر پروفایل‌های اروپایی."),
    "indian": ("فالوور هندی", 180000, "گزینه اقتصادی برای افزایش دنبال‌کنندگان خارجی."),
    "likes_iran": ("لایک ایرانی پست و ریلز", 45000, "افزایش لایک ایرانی برای محتوای پیج."),
    "likes_foreign": ("لایک خارجی پست و ریلز", 35000, "افزایش لایک خارجی برای پست‌ها و ریلزها."),
    "post_views": ("بازدید پست و ریلز", 25000, "افزایش بازدید محتوای منتشرشده."),
    "shares": ("اشتراک‌گذاری پست", 55000, "افزایش اشتراک‌گذاری محتوای پیج."),
    "story_iran": ("بازدید استوری ایرانی", 95000, "افزایش بازدید استوری با مخاطب ایرانی."),
    "story_foreign": ("بازدید استوری خارجی", 75000, "افزایش بازدید استوری با مخاطب خارجی."),
    "robot_month": ("ربات مدیریت پیج - اشتراک ماهانه", 4000000, "مدیریت محتوا، پست‌گذاری، استوری، اشتراک‌گذاری منظم و کمک به مدیریت پیام‌ها. ورود به اکسپلور تضمین نمی‌شود."),
    "robot_lifetime": ("ربات مدیریت پیج - اشتراک دائمی", 45000000, "اشتراک دائمی ابزارهای مدیریت محتوا، پست‌گذاری، استوری و مدیریت پیام‌ها. رشد پیج و ورود به اکسپلور تضمینی نیست."),
}


INSTAGRAM_GROUP_PLANS = {
    "iranian": ["blogger", "vip", "gold", "silver", "economy"],
    "fake": ["fake"],
    "foreign": ["foreign", "european", "indian"],
    "engagement": ["likes_iran", "likes_foreign", "post_views", "shares"],
    "story": ["story_iran", "story_foreign"],
    "robot": ["robot_month", "robot_lifetime"],
}

@app.route("/instagram", methods=["GET", "POST"])
def instagram_services():
    if request.method == "POST" and not customer_logged_in():
        selected_group = request.form.get("service_group", "")
        selected_service = request.form.get("service_code", "")
        next_url = url_for("instagram_services", service_group=selected_group, service_code=selected_service)
        return redirect(url_for("customer_login", next=next_url))

    session.setdefault("csrf_token", secrets.token_hex(32))
    error = None
    order = None
    selected_group = request.args.get("service_group", "")
    selected_service = request.args.get("service_code", "")

    if request.method == "POST":
        selected_group = request.form.get("service_group", "")
        selected_service = request.form.get("service_code", "")
        submitted = request.form.get("csrf_token", "")
        if not secrets.compare_digest(submitted, session.get("csrf_token", "")):
            error = "درخواست معتبر نیست. صفحه را تازه‌سازی کن."

        service_code = request.form.get("service_code", "")
        service = INSTAGRAM_SERVICES.get(service_code)

        if not error and not service:
            error = "لطفاً یکی از خدمات معتبر را انتخاب کن."

        group_plans = {
            "iranian": {"blogger", "vip", "gold", "silver", "economy"},
            "fake": {"fake"},
            "foreign": {"foreign", "european", "indian"},
            "engagement": {"likes_iran", "likes_foreign", "post_views", "shares"},
            "story": {"story_iran", "story_foreign"},
            "robot": {"robot_month", "robot_lifetime"},
        }
        if not error and selected_group:
            allowed_plans = group_plans.get(selected_group)
            if allowed_plans is None:
                error = "دسته‌بندی انتخاب‌شده معتبر نیست."
            elif service_code not in allowed_plans:
                error = "پلن انتخاب‌شده متعلق به این دسته‌بندی نیست."

        profile = request.form.get("profile_link", "").strip()
        profile_pattern = (
            r"@?[A-Za-z0-9._]{1,30}"
            r"|https?://(www\.)?instagram\.com/[A-Za-z0-9._]{1,30}/?"
        )
        if not error and not re.fullmatch(profile_pattern, profile, re.IGNORECASE):
            error = "آیدی یا لینک معتبر پروفایل اینستاگرام را وارد کن."

        details = request.form.get("details", "").strip()
        if not error and len(details) > 1000:
            error = "توضیحات نباید بیشتر از 1000 کاراکتر باشد."

        is_robot = service_code in ("robot_month", "robot_lifetime")
        try:
            quantity = 1 if is_robot else int(request.form.get("quantity", "0"))
        except (TypeError, ValueError):
            quantity = 0

        if not error and not is_robot and not 200 <= quantity <= 20000:
            error = "تعداد سفارش باید بین 200 تا 20000 باشد."

        if not error and request.form.get("terms") != "yes":
            error = "برای ثبت سفارش باید شرایط را تأیید کنی."

        if not error:
            title, unit_price, description = service
            total_price = unit_price if is_robot else unit_price * quantity // 1000

            with get_db() as conn:
                user = conn.execute(
                    "SELECT username, full_name FROM users WHERE id = ? AND is_active = 1",
                    (session["customer_id"],)
                ).fetchone()

            if not user:
                session.clear()
                return redirect(url_for("customer_login"))

            order_code = (
                "RT-" + datetime.now().strftime("%Y%m%d")
                + "-" + secrets.token_hex(3).upper()
            )
            payment_token = secrets.token_urlsafe(32)
            full_details = description + (
                "\nتوضیحات مشتری: " + details if details else ""
            )

            with get_db() as conn:
                conn.execute("""
                    INSERT INTO orders (
                        order_code, created_at, customer_name, contact_id,
                        channel_link, quantity, plan_code, plan_title,
                        unit_price, total_price, details, status,
                        customer_id, payment_token
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    order_code,
                    datetime.now().isoformat(timespec="seconds"),
                    (user["username"] or user["full_name"] or "کاربر ROYAL TIRY"),
                    "",
                    profile,
                    quantity,
                    "instagram_" + service_code,
                    title,
                    unit_price,
                    total_price,
                    full_details,
                    "pending_payment",
                    session["customer_id"],
                    payment_token
                ))

            order = {
                "code": order_code,
                "name": (user["username"] or user["full_name"] or "کاربر ROYAL TIRY"),
                "channel": profile,
                "target_label": "پروفایل اینستاگرام",
                "quantity": quantity,
                "plan": title,
                "total": total_price,
                "payment_token": payment_token
            }
            order.update(get_order_payment_info(payment_token))

            try:
                send_order_notification(order, full_details)
                app.logger.info("Instagram order notification sent: %s", order_code)
            except Exception:
                app.logger.exception("Instagram order notification failed.")

            session["csrf_token"] = secrets.token_hex(32)

    return render_template(
        "instagram_services.html",
        services=INSTAGRAM_SERVICES,
        error=error,
        order=order,
        csrf_token=session["csrf_token"],
        payment_config=PAYMENT_CONFIG,
        dashboard_mode=True,
        logged_in=customer_logged_in(),
        groups=INSTAGRAM_GROUP_PLANS,
        selected_service=selected_service,
        selected_group=selected_group
    )


TELEGRAM_SERVICES = {
    "business": ("ممبر کسب‌وکاری", 2750000, "جذب هدفمند مخاطبان مرتبط از مسیر جست‌وجو و معرفی در کانال‌های هم‌حوزه؛ انتخاب مخاطب متناسب با نوع فعالیت و محصولات کانال.", 1000, 40000),
    "proxy": ("ممبر پروکسی‌دار ایرانی", 1200000, "جذب ممبرهای ایرانی از طریق تبلیغات پروکسی. ماندگاری اعضا به کیفیت محتوا و فعالیت کانال وابسته است.", 1000, 40000),
    "uploader": ("ممبر فعال آپلودری", 490000, "جذب اعضای ایرانی از مسیر تبادل و معرفی در کانال‌های محتوایی مانند خبری، داستان و سرگرمی؛ کیفیت محتوا در حفظ اعضا نقش مهمی دارد.", 1000, 40000),

    "premium_12": ("ممبر پریمیوم با ضمانت ۱۲ ماهه", 1450000, "پلن پریمیوم با دوره ضمانت ۱۲ ماهه؛ مناسب کانال‌هایی که ماندگاری طولانی‌مدت برایشان اهمیت دارد.", 100, 5000),
    "premium_1": ("ممبر پریمیوم با ضمانت ۱ ماهه", 670000, "پلن پریمیوم با ضمانت یک‌ماهه؛ انتخابی متعادل برای رشد کانال.", 100, 5000),
    "premium_7": ("ممبر پریمیوم با ضمانت ۱ هفته‌ای", 350000, "پلن پریمیوم اقتصادی با ضمانت یک‌هفته‌ای.", 100, 5000),

    "hidden_suggested": ("ممبر هیدن ایرانی 100K - پلن ویژه", 145000, "افزایش تعداد اعضای نمایشی کانال با پلن هیدن ایرانی؛ مناسب برای تکمیل ظاهر و اعتبار اولیه کانال.", 1000, 40000),
    "hidden": ("ممبر هیدن ایرانی 100K", 99000, "پلن اقتصادی ممبر هیدن ایرانی برای افزایش تعداد اعضای نمایشی کانال.", 1000, 40000),

    "forced": ("ممبر ایرانی اد اجباری", 135000, "افزایش اعضای کانال از طریق روش اد اجباری؛ پیشنهاد می‌شود پیش از سفارش، محتوای خوشامدگویی و پست‌های کانال آماده باشند.", 1000, 40000),

    "fake_lifetime": ("ممبر فیک ایرانی با ضمانت دائمی", 220000, "پلن فیک ایرانی با ضمانت دائمی؛ مناسب سفارش‌هایی که ضمانت طولانی‌مدت در اولویت است.", 1000, 40000),
    "fake_6m": ("ممبر فیک ایرانی با ضمانت ۶ ماهه", 125000, "پلن فیک ایرانی با ضمانت شش‌ماهه و هزینه متعادل.", 1000, 40000),
    "fake_1m": ("ممبر فیک ایرانی با ضمانت ۱ ماهه", 55000, "پلن اقتصادی ممبر فیک ایرانی با ضمانت یک‌ماهه.", 1000, 40000),

    "view_one": ("بازدید پست تکی", 12000, "افزایش بازدید یک پست کانال؛ مناسب معرفی محتوا و اطلاع‌رسانی.", 100, 40000),
    "view_5": ("بازدید ۵ پست آخر", 21000, "ثبت سفارش بازدید برای پنج پست آخر کانال.", 100, 40000),
    "view_10": ("بازدید ۱۰ پست آخر", 35000, "افزایش بازدید ده پست آخر برای نمایش بهتر فعالیت کانال.", 100, 40000),
    "view_20": ("بازدید ۲۰ پست آخر", 55000, "پلن بازدید گروهی برای بیست پست آخر کانال.", 100, 40000),
    "view_50": ("بازدید ۵۰ پست آخر", 110000, "افزایش بازدید پنجاه پست آخر کانال.", 100, 40000),
    "view_100": ("بازدید ۱۰۰ پست آخر", 165000, "پلن گسترده بازدید برای صد پست آخر کانال.", 100, 40000),
}

TELEGRAM_GROUP_PLANS = {
    "iranian": ["business", "proxy", "uploader"],
    "premium": ["premium_12", "premium_1", "premium_7"],
    "hidden": ["hidden_suggested", "hidden"],
    "forced": ["forced"],
    "fake": ["fake_lifetime", "fake_6m", "fake_1m"],
    "views": ["view_one", "view_5", "view_10", "view_20", "view_50", "view_100"],
}

@app.route("/telegram", methods=["GET", "POST"])
def telegram_services():
    if request.method == "POST" and not customer_logged_in():
        selected_group = request.form.get("service_group", "")
        selected_service = request.form.get("service_code", "")
        next_url = url_for("telegram_services", service_group=selected_group, service_code=selected_service)
        return redirect(url_for("customer_login", next=next_url))

    session.setdefault("csrf_token", secrets.token_hex(32))
    error = None
    order = None
    selected_group = request.args.get("service_group", "")
    selected_service = request.args.get("service_code", "")

    if request.method == "POST":
        selected_group = request.form.get("service_group", "")
        selected_service = request.form.get("service_code", "")
        submitted = request.form.get("csrf_token", "")

        if not secrets.compare_digest(submitted, session.get("csrf_token", "")):
            error = "درخواست معتبر نیست. صفحه را تازه‌سازی کن."

        service = TELEGRAM_SERVICES.get(selected_service)
        if not error and not service:
            error = "لطفاً یکی از پلن‌های معتبر را انتخاب کن."

        allowed = TELEGRAM_GROUP_PLANS.get(selected_group)
        if not error and (allowed is None or selected_service not in allowed):
            error = "پلن انتخاب‌شده متعلق به این دسته‌بندی نیست."

        target = request.form.get("target_link", "").strip()
        target_pattern = (
            r"@?[A-Za-z0-9_]{5,32}"
            r"|https?://(t\.me|telegram\.me)/[A-Za-z0-9_+/.-]+/?"
        )
        if not error and not re.fullmatch(target_pattern, target, re.IGNORECASE):
            error = "آیدی کانال یا لینک معتبر تلگرام را وارد کن."

        details = request.form.get("details", "").strip()
        if not error and len(details) > 1000:
            error = "توضیحات نباید بیشتر از 1000 کاراکتر باشد."

        try:
            quantity = int(request.form.get("quantity", "0"))
        except (TypeError, ValueError):
            quantity = 0

        if service and not error:
            title, unit_price, description, minimum, maximum = service
            if not minimum <= quantity <= maximum:
                error = f"تعداد سفارش باید بین {minimum:,} و {maximum:,} باشد."

        if not error and request.form.get("terms") != "yes":
            error = "برای ثبت سفارش باید شرایط را تأیید کنی."

        if not error:
            total_price = unit_price * quantity // 1000

            with get_db() as conn:
                user = conn.execute(
                    "SELECT username, full_name FROM users WHERE id = ? AND is_active = 1",
                    (session["customer_id"],)
                ).fetchone()

            if not user:
                session.clear()
                return redirect(url_for("customer_login"))

            order_code = (
                "RT-" + datetime.now().strftime("%Y%m%d")
                + "-" + secrets.token_hex(3).upper()
            )
            payment_token = secrets.token_urlsafe(32)
            full_details = description + (
                "\nتوضیحات مشتری: " + details if details else ""
            )

            with get_db() as conn:
                conn.execute("""
                    INSERT INTO orders (
                        order_code, created_at, customer_name, contact_id,
                        channel_link, quantity, plan_code, plan_title,
                        unit_price, total_price, details, status,
                        customer_id, payment_token
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    order_code,
                    datetime.now().isoformat(timespec="seconds"),
                    (user["username"] or user["full_name"] or "کاربر ROYAL TIRY"),
                    "",
                    target,
                    quantity,
                    "telegram_" + selected_service,
                    title,
                    unit_price,
                    total_price,
                    full_details,
                    "pending_payment",
                    session["customer_id"],
                    payment_token
                ))

            order = {
                "code": order_code,
                "name": (user["username"] or user["full_name"] or "کاربر ROYAL TIRY"),
                "channel": target,
                "target_label": "کانال یا پست تلگرام",
                "quantity": quantity,
                "plan": title,
                "total": total_price,
                "payment_token": payment_token
            }
            order.update(get_order_payment_info(payment_token))

            try:
                send_order_notification(order, full_details)
                app.logger.info("Telegram order notification sent: %s", order_code)
            except Exception:
                app.logger.exception("Telegram order notification failed.")

            session["csrf_token"] = secrets.token_hex(32)

    return render_template(
        "telegram_services.html",
        services=TELEGRAM_SERVICES,
        error=error,
        order=order,
        csrf_token=session["csrf_token"],
        payment_config=PAYMENT_CONFIG,
        selected_service=selected_service,
        selected_group=selected_group,
        groups=TELEGRAM_GROUP_PLANS,
        logged_in=customer_logged_in()
    )



BALE_SERVICES = {
    "business": ("ممبر کسب‌وکاری", 2350000, "مناسب کانال‌های فروشگاهی و خدماتی؛ برای تقویت تعداد اعضا و معرفی بهتر کسب‌وکار.", 1000, 5000),
    "vip": ("ممبر فعال VIP", 1250000, "پلن ویژه برای کانال‌هایی که به دنبال تقویت جامعه مخاطبان خود هستند.", 100, 20000),
    "gold": ("ممبر فعال طلایی", 540000, "انتخابی متعادل برای توسعه تعداد اعضای کانال.", 500, 15000),
    "economy": ("ممبر اقتصادی", 210000, "گزینه اقتصادی برای افزایش تعداد اعضا؛ احتمال ریزش بالاتر را در نظر بگیر.", 200, 60000),
    "fake_1m": ("ممبر فیک با ضمانت ۱ ماهه", 125000, "پلن ممبر فیک با دوره ضمانت یک‌ماهه.", 500, 100000),
    "fake_6m": ("ممبر فیک با ضمانت ۶ ماهه", 240000, "پلن ممبر فیک با دوره ضمانت شش‌ماهه.", 1000, 100000),
    "fake_lifetime": ("ممبر فیک با ضمانت دائمی", 1200000, "پلن ممبر فیک با ضمانت دائمی.", 100, 100000),
    "group_active": ("ممبر فعال گروه بله", 450000, "مناسب افزایش اعضای گروه و تقویت جمعیت اولیه آن.", 500, 5000),
    "view_one": ("بازدید پست تکی", 11000, "افزایش بازدید یک پست کانال.", 100, 100000),
    "view_5": ("بازدید ۵ پست آخر", 25000, "ثبت سفارش بازدید برای پنج پست آخر کانال.", 100, 100000),
    "view_10": ("بازدید ۱۰ پست آخر", 35000, "افزایش بازدید ده پست آخر کانال.", 100, 100000),
    "view_20": ("بازدید ۲۰ پست آخر", 55000, "پلن بازدید برای بیست پست آخر کانال.", 100, 100000),
    "view_50": ("بازدید ۵۰ پست آخر", 75000, "پلن بازدید برای پنجاه پست آخر کانال.", 100, 100000),
    "reaction_positive": ("واکنش مثبت", 55000, "افزایش واکنش‌های مثبت پست.", 100, 100000),
    "reaction_varied": ("واکنش متنوع", 75000, "ثبت واکنش‌های متنوع برای جذاب‌تر شدن تعامل پست.", 100, 100000),
    "engagement": ("افزایش تعامل پست", 95000, "ترکیبی برای تقویت تعامل و واکنش مخاطبان به پست.", 100, 100000),
}

BALE_GROUP_PLANS = {
    "active_channel": ["business", "vip", "gold", "economy"],
    "fake": ["fake_1m", "fake_6m", "fake_lifetime"],
    "group": ["group_active"],
    "views": ["view_one", "view_5", "view_10", "view_20", "view_50"],
    "reactions": ["reaction_positive", "reaction_varied", "engagement"],
}


@app.route("/bale", methods=["GET", "POST"])
def bale_services():
    if request.method == "POST" and not customer_logged_in():
        selected_group = request.form.get("service_group", "")
        selected_service = request.form.get("service_code", "")
        next_url = url_for("bale_services", service_group=selected_group, service_code=selected_service)
        return redirect(url_for("customer_login", next=next_url))

    session.setdefault("csrf_token", secrets.token_hex(32))
    error = None
    order = None
    selected_group = request.args.get("service_group", "")
    selected_service = request.args.get("service_code", "")

    if request.method == "POST":
        selected_group = request.form.get("service_group", "")
        selected_service = request.form.get("service_code", "")
        submitted = request.form.get("csrf_token", "")

        if not secrets.compare_digest(
            submitted, session.get("csrf_token", "")
        ):
            error = "درخواست معتبر نیست. صفحه را تازه‌سازی کن."

        service = BALE_SERVICES.get(selected_service)

        if not error and not service:
            error = "لطفاً یکی از خدمات معتبر را انتخاب کن."

        allowed = BALE_GROUP_PLANS.get(selected_group)
        if not error and (
            allowed is None or selected_service not in allowed
        ):
            error = "پلن انتخاب‌شده متعلق به این دسته‌بندی نیست."

        target = request.form.get("target_link", "").strip()
        target_pattern = (
            r"@?[A-Za-z0-9_]{3,64}"
            r"|https?://(www\.)?(ble\.ir|bale\.ai)/[A-Za-z0-9_./?=&%-]+/?"
        )

        if not error and not re.fullmatch(
            target_pattern, target, re.IGNORECASE
        ):
            error = "آیدی یا لینک معتبر کانال، گروه یا پست بله را وارد کن."

        details = request.form.get("details", "").strip()
        if not error and len(details) > 1000:
            error = "توضیحات نباید بیشتر از 1000 کاراکتر باشد."

        try:
            quantity = int(request.form.get("quantity", "0"))
        except (TypeError, ValueError):
            quantity = 0

        if service and not error:
            title, unit_price, description, minimum, maximum = service
            if not minimum <= quantity <= maximum:
                error = (
                    f"تعداد سفارش باید بین {minimum:,} و "
                    f"{maximum:,} باشد."
                )

        if not error and request.form.get("terms") != "yes":
            error = "برای ثبت سفارش باید شرایط را تأیید کنی."

        if not error:
            total_price = unit_price * quantity // 1000

            with get_db() as conn:
                user = conn.execute(
                    "SELECT username, full_name FROM users "
                    "WHERE id = ? AND is_active = 1",
                    (session["customer_id"],)
                ).fetchone()

            if not user:
                session.clear()
                return redirect(url_for("customer_login"))

            order_code = (
                "RT-" + datetime.now().strftime("%Y%m%d")
                + "-" + secrets.token_hex(3).upper()
            )
            payment_token = secrets.token_urlsafe(32)
            full_details = description + (
                "\nتوضیحات مشتری: " + details if details else ""
            )

            with get_db() as conn:
                conn.execute("""
                    INSERT INTO orders (
                        order_code, created_at, customer_name, contact_id,
                        channel_link, quantity, plan_code, plan_title,
                        unit_price, total_price, details, status,
                        customer_id, payment_token
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    order_code,
                    datetime.now().isoformat(timespec="seconds"),
                    (user["username"] or user["full_name"] or "کاربر ROYAL TIRY"),
                    "",
                    target,
                    quantity,
                    "bale_" + selected_service,
                    title,
                    unit_price,
                    total_price,
                    full_details,
                    "pending_payment",
                    session["customer_id"],
                    payment_token
                ))

            order = {
                "code": order_code,
                "name": (user["username"] or user["full_name"] or "کاربر ROYAL TIRY"),
                "channel": target,
                "target_label": "لینک یا آیدی مقصد بله",
                "quantity": quantity,
                "plan": title,
                "total": total_price,
                "payment_token": payment_token
            }
            order.update(get_order_payment_info(payment_token))

            try:
                send_order_notification(order, full_details)
                app.logger.info(
                    "Bale order notification sent: %s", order_code
                )
            except Exception:
                app.logger.exception("Bale order notification failed.")

            session["csrf_token"] = secrets.token_hex(32)

    return render_template(
        "bale_services.html",
        services=BALE_SERVICES,
        error=error,
        order=order,
        csrf_token=session["csrf_token"],
        payment_config=PAYMENT_CONFIG,
        selected_service=selected_service,
        selected_group=selected_group,
        groups=BALE_GROUP_PLANS,
        logged_in=customer_logged_in()
    )

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
