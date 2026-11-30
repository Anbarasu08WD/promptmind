import logging
import smtplib
from email.message import EmailMessage

log = logging.getLogger("promptmind.mail")


def send_mail(s, to, subject, text):
    """Sends through SMTP when configured. Returns True if sent. Without SMTP the message is only logged (development)."""
    if not s.smtp_host:
        log.warning("SMTP not configured. Email to %s not sent. Subject: %s\n%s", to, subject, text)
        return False
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.smtp_from or s.smtp_user, to, subject
    msg.set_content(text)
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
            smtp.starttls()
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password)
            smtp.send_message(msg)
        return True
    except Exception:
        log.exception("Could not send email")
        return False
