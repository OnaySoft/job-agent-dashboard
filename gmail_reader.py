import email
import imaplib
import logging
import re
import time

logger = logging.getLogger(__name__)

IMAP_HOST = "imap.gmail.com"
CODE_PATTERNS = [
    r"\b([0-9]{6})\b",           # 6 haneli kod
    r"\b([0-9]{4})\b",           # 4 haneli kod
    r"code[:\s]+([A-Z0-9]{4,8})",  # "code: ABCD1234"
    r"verification[:\s]+([A-Z0-9]{4,8})",
    r"OTP[:\s]+([0-9]{4,8})",
]

VERIFICATION_SUBJECTS = [
    "verify", "verification", "confirm", "activate",
    "one-time", "otp", "code", "doğrula",
]


class GmailReader:
    def __init__(self, gmail_address: str, app_password: str):
        self.address = gmail_address
        self.app_password = app_password

    def wait_for_code(self, sender_domain: str = "", timeout: int = 120) -> str | None:
        """
        Doğrulama emaili bekler ve kodu çeker.
        sender_domain: örn. "workday.com" — sadece bu domain'den gelen emaile bak
        timeout: maksimum bekleme süresi (saniye)
        """
        logger.info(f"  Gmail bekleniyor (max {timeout}s) — {sender_domain or 'herhangi bir gönderici'}...")
        deadline = time.time() + timeout
        checked_ids: set = set()

        while time.time() < deadline:
            code = self._check_inbox(sender_domain, checked_ids)
            if code:
                logger.info(f"  Doğrulama kodu alındı: {code}")
                return code
            remaining = int(deadline - time.time())
            logger.info(f"  Bekleniyor... ({remaining}s kaldı)")
            time.sleep(8)

        logger.error("  Doğrulama emaili zaman aşımına uğradı.")
        return None

    def _check_inbox(self, sender_domain: str, checked_ids: set) -> str | None:
        try:
            with imaplib.IMAP4_SSL(IMAP_HOST) as mail:
                mail.login(self.address, self.app_password)
                mail.select("INBOX")

                _, msg_ids = mail.search(None, "UNSEEN")
                ids = msg_ids[0].split()

                for uid in reversed(ids):
                    if uid in checked_ids:
                        continue
                    checked_ids.add(uid)

                    _, data = mail.fetch(uid, "(RFC822)")
                    msg = email.message_from_bytes(data[0][1])

                    subject = msg.get("Subject", "").lower()
                    sender = msg.get("From", "").lower()

                    # Doğrulama emaili mi?
                    is_verification = any(kw in subject for kw in VERIFICATION_SUBJECTS)
                    domain_match = not sender_domain or sender_domain.lower() in sender

                    if not (is_verification and domain_match):
                        continue

                    body = self._get_body(msg)
                    code = self._extract_code(body)
                    if code:
                        mail.store(uid, "+FLAGS", "\\Seen")
                        return code
        except Exception as e:
            logger.error(f"  Gmail IMAP hatası: {e}")
        return None

    @staticmethod
    def _get_body(msg) -> str:
        if msg.is_multipart():
            parts = []
            for part in msg.walk():
                ct = part.get_content_type()
                if ct in ("text/plain", "text/html"):
                    try:
                        parts.append(part.get_payload(decode=True).decode("utf-8", errors="ignore"))
                    except Exception:
                        pass
            return " ".join(parts)
        try:
            return msg.get_payload(decode=True).decode("utf-8", errors="ignore")
        except Exception:
            return ""

    @staticmethod
    def _extract_code(text: str) -> str | None:
        for pattern in CODE_PATTERNS:
            m = re.search(pattern, text, re.IGNORECASE)
            if m:
                return m.group(1)
        return None
