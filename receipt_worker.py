import fcntl
import logging
import time
from pathlib import Path

from app import UPLOAD_DIR, get_db, send_receipt_notification

BASE_DIR = Path(__file__).resolve().parent
LOCK_PATH = BASE_DIR / ".receipt_worker.lock"
POLL_SECONDS = 10
RETRY_MINUTES = (1, 5, 15, 30, 60)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)
log = logging.getLogger("receipt_worker")


def get_next_job():
    with get_db() as conn:
        row = conn.execute("""
            SELECT
                q.id AS notification_id,
                q.order_id,
                q.receipt_filename,
                q.message_sent,
                q.photo_sent,
                q.attempts,
                o.order_code,
                o.customer_name,
                o.total_price,
                o.channel_link
            FROM receipt_notifications q
            JOIN orders o ON o.id = q.order_id
            WHERE q.status = 'pending'
              AND q.next_attempt_at <= ?
            ORDER BY q.created_at ASC
            LIMIT 1
        """, (time.time(),)).fetchone()

        return dict(row) if row else None


def update_progress(job_id, field):
    now = time.strftime("%Y-%m-%dT%H:%M:%S")

    with get_db() as conn:
        if field == "message_sent":
            conn.execute("""
                UPDATE receipt_notifications
                SET message_sent = 1,
                    updated_at = ?,
                    last_error = NULL,
                    next_attempt_at = 0
                WHERE id = ? AND status = 'pending'
            """, (now, job_id))

        elif field == "photo_sent":
            conn.execute("""
                UPDATE receipt_notifications
                SET photo_sent = 1,
                    status = 'sent',
                    sent_at = ?,
                    updated_at = ?,
                    last_error = NULL
                WHERE id = ? AND status = 'pending'
            """, (now, now, job_id))

        else:
            raise ValueError("Invalid progress field")


def record_failure(job, exc):
    attempts = int(job["attempts"]) + 1
    delay = RETRY_MINUTES[
        min(attempts - 1, len(RETRY_MINUTES) - 1)
    ] * 60

    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    error = f"{type(exc).__name__}: {exc}"[:1000]

    with get_db() as conn:
        conn.execute("""
            UPDATE receipt_notifications
            SET attempts = ?,
                next_attempt_at = ?,
                last_error = ?,
                updated_at = ?
            WHERE id = ? AND status = 'pending'
        """, (
            attempts,
            time.time() + delay,
            error,
            now,
            job["notification_id"]
        ))

    log.error(
        "Notification %s failed; retry in %s minutes (%s)",
        job["notification_id"],
        delay // 60,
        type(exc).__name__
    )


def process_job(job):
    receipt_path = (
        UPLOAD_DIR / Path(job["receipt_filename"]).name
    )

    if not receipt_path.is_file():
        raise FileNotFoundError("Receipt image is missing")

    order = {
        "order_code": job["order_code"],
        "customer_name": job["customer_name"],
        "total_price": job["total_price"],
        "channel_link": job["channel_link"],
    }

    if not job["message_sent"]:
        send_receipt_notification(
            order,
            receipt_path,
            send_message=True,
            send_photo=False
        )
        update_progress(job["notification_id"], "message_sent")
        job["message_sent"] = 1

    if not job["photo_sent"]:
        send_receipt_notification(
            order,
            receipt_path,
            send_message=False,
            send_photo=True
        )
        update_progress(job["notification_id"], "photo_sent")
        log.info(
            "Notification %s sent successfully",
            job["notification_id"]
        )


def main():
    with LOCK_PATH.open("a", encoding="utf-8") as lock_file:
        try:
            fcntl.flock(
                lock_file,
                fcntl.LOCK_EX | fcntl.LOCK_NB
            )
        except BlockingIOError:
            log.error("Another receipt worker is already running.")
            return

        log.info("Receipt worker started.")

        while True:
            try:
                job = get_next_job()
            except Exception:
                log.exception("Could not read the receipt queue.")
                time.sleep(POLL_SECONDS)
                continue

            if not job:
                time.sleep(POLL_SECONDS)
                continue

            try:
                process_job(job)
            except Exception as exc:
                try:
                    record_failure(job, exc)
                except Exception:
                    log.exception(
                        "Could not update notification retry state."
                    )
                    time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
