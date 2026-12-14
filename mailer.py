import json
import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

log = logging.getLogger('app')

VERIFY_MAX_AGE = 7 * 24 * 3600
RESET_MAX_AGE = 3600


def configured():
    return bool(os.getenv('SMTP_USER') and os.getenv('SMTP_PASSWORD'))


def send(to, subject, text, html=None):
    if not configured():
        log.warning(json.dumps({'event': 'mail_not_configured', 'subject': subject}))
        if os.getenv('MAIL_DEBUG', '').lower() == 'true':
            log.warning('MAIL_DEBUG to=%s\n%s', to, text)
        return False
    user = os.environ['SMTP_USER']
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = os.getenv('MAIL_FROM') or f'Mobatai Vault <{user}>'
    msg['To'] = to
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype='html')
    try:
        with smtplib.SMTP(os.getenv('SMTP_HOST', 'smtp.gmail.com'), int(os.getenv('SMTP_PORT', '587')), timeout=15) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(user, os.environ['SMTP_PASSWORD'])
            smtp.send_message(msg)
        log.info(json.dumps({'event': 'mail_sent', 'subject': subject}))
        return True
    except (smtplib.SMTPException, OSError) as e:
        log.error(json.dumps({'event': 'mail_error', 'subject': subject, 'error': type(e).__name__}))
        return False


def _serializer(secret, salt):
    return URLSafeTimedSerializer(secret, salt=salt)


def make_verify_token(secret, user):
    return _serializer(secret, 'verify-email').dumps({'uid': user.id, 'email': user.email})


def read_verify_token(secret, token):
    try:
        return _serializer(secret, 'verify-email').loads(token, max_age=VERIFY_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None


def make_reset_token(secret, user):
    return _serializer(secret, 'reset-password').dumps({'uid': user.id, 'ph': user.password_hash[-16:]})


def read_reset_token(secret, token):
    try:
        return _serializer(secret, 'reset-password').loads(token, max_age=RESET_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
