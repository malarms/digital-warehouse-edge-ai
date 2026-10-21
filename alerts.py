import smtplib
import requests
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from twilio.rest import Client
import datetime
import os

# Load environment variables from .env file if present
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # dotenv not installed, rely on system environment

# ── Twilio Configuration ──────────────────────────────────────────────────────
TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN  = os.getenv("TWILIO_AUTH_TOKEN")
TWILIO_FROM        = os.getenv("TWILIO_FROM", "whatsapp:+1xxxxxxxxxx")
TWILIO_TO          = os.getenv("TWILIO_TO", "whatsapp:+xxxxxxxxxx")
FAST2SMS_API_KEY   = os.getenv("FAST2SMS_API_KEY")

# ── Email Configuration ───────────────────────────────────────────────────────
EMAIL_SENDER       = os.getenv("EMAIL_SENDER", "your_email@gmail.com")
EMAIL_PASSWORD     = os.getenv("EMAIL_PASSWORD")
EMAIL_RECEIVERS_RAW = os.getenv("EMAIL_RECEIVERS", "recipient@example.com")
EMAIL_RECEIVERS    = [e.strip() for e in EMAIL_RECEIVERS_RAW.split(",") if e.strip()]
SMTP_HOST          = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT          = int(os.getenv("SMTP_PORT", "587"))

# ── Alert Thresholds ──────────────────────────────────────────────────────────
STOCK_LOW_THRESHOLD  = 1
STOCK_MAX_CAPACITY   = 6

# ── State Tracking ────────────────────────────────────────────────────────────
# Tracks last known alert state per shelf: "LOW" | "NORMAL" | "FULL"
_shelf_states: dict[str, str] = {}


client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)

def send_sms(message: str) -> bool:
    try:
        url = "https://www.fast2sms.com/dev/bulkV2"

        # Extract phone number from TWILIO_TO (remove whatsapp:+ prefix)
        to_number = TWILIO_TO.replace("whatsapp:+", "").replace("+", "") if TWILIO_TO else "9920929012"
        payload = {
            "route": "q",                # quick route (testing)
            "message": message,
            "language": "english",
            "flash": 0,
            "numbers": to_number
        }

        headers = {
            "authorization": FAST2SMS_API_KEY,
            "Content-Type": "application/json"
        }

        response = requests.post(url, json=payload, headers=headers)

        print("[SMS RESPONSE]", response.json())

        return response.status_code == 200

    except Exception as e:
        print("❌ SMS failed:", e)
        return False
def send_email(subject: str, body: str) -> bool:
    try:
        import smtplib
        from email.mime.text import MIMEText

        msg = MIMEText(body)
        msg['Subject'] = subject
        msg['From'] = EMAIL_SENDER
        msg['To'] = ", ".join(EMAIL_RECEIVERS)   # 👈 multiple recipients

        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(EMAIL_SENDER, EMAIL_PASSWORD)
            server.sendmail(
                EMAIL_SENDER,
                EMAIL_RECEIVERS,   # 👈 send to list
                msg.as_string()
            )

        print(f"✅ Email sent to: {EMAIL_RECEIVERS}")
        return True

    except Exception as e:
        print(f"❌ Email failed: {e}")
        return False

def send_alert(message: str) -> None:
    """
    Multi-channel alert system:
    - Sends SMS (primary)
    - Sends Email (secondary / logging)
    - Provides debug output for reliability tracking
    """

    print("🚨 Sending alert...")

    sms_success = send_sms(message)
    email_success = send_email("Warehouse Inventory Alert", message)

    if sms_success:
        print("✅ SMS sent successfully")
    else:
        print("❌ SMS failed")

    if email_success:
        print("✅ Email sent successfully")
    else:
        print("❌ Email failed")

    if not sms_success and not email_success:
        print("🚨 CRITICAL: All alert channels failed!")

def check_alert(shelf_id: str, count: int) -> None:
    """
    Evaluate inventory count for a shelf and fire an alert only when
    the alert state changes (LOW → NORMAL, NORMAL → FULL, etc.).

    Call this function whenever fresh inventory data is received.
    """
    if count <= STOCK_LOW_THRESHOLD:
        new_state = "LOW"
    elif count >= STOCK_MAX_CAPACITY:
        new_state = "FULL"
    else:
        new_state = "NORMAL"

    previous_state = _shelf_states.get(shelf_id)

    # Only act on a genuine state transition
    if new_state == previous_state:
        return

    _shelf_states[shelf_id] = new_state

    if new_state == "LOW":
        message = (
            f"⚠️ LOW STOCK ALERT\n"
            f"Shelf   : {shelf_id}\n"
            f"Count   : {count} item(s)\n"
            f"Action  : Restock required.\n"
            f"Time: {datetime.datetime.now()}\n"
        )
        send_alert(message)

    elif new_state == "FULL":
        message = (
            f"📦 SHELF FULL ALERT\n"
            f"Shelf   : {shelf_id}\n"
            f"Count   : {count} item(s)\n"
            f"Action  : No more items can be placed.\n"
            f"Time: {datetime.datetime.now()}\n"
        )
        send_alert(message)

    # NORMAL state — no notification needed, state recorded for future transitions
