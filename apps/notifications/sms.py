import logging
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from django.conf import settings

logger = logging.getLogger(__name__)


class SMSBackendError(Exception):
    """Raised when an SMS provider is unavailable or rejects a message."""


def _masked_phone(phone):
    value = str(phone)
    return value[-4:].rjust(len(value), "*")


class ConsoleSMSBackend:
    def send(self, phone, message):
        logger.info("SMS notification to %s: %s", _masked_phone(phone), message)


class SSLWirelessSMSBackend:
    def send(self, phone, message):
        api_url = getattr(settings, "SMS_GATEWAY_URL", "")
        username = getattr(settings, "SMS_API_USERNAME", "")
        password = getattr(settings, "SMS_API_PASSWORD", "")
        sender_id = getattr(settings, "SMS_SENDER_ID", "")
        if not api_url or not username or not password or not sender_id:
            raise SMSBackendError("SSL Wireless SMS configuration is incomplete")
        parsed = urlsplit(api_url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise SMSBackendError("SSL Wireless endpoint must use HTTPS")

        payload = urlencode({
            "user": username,
            "pass": password,
            "sid": sender_id,
            "sms[0][0]": phone,
            "sms[0][1]": message,
            "sms[0][2]": "service-management",
        }).encode("utf-8")
        request = Request(api_url, data=payload, headers={
            "Content-Type": "application/x-www-form-urlencoded",
        }, method="POST")
        timeout = getattr(settings, "SMS_TIMEOUT", 10)
        try:
            with urlopen(request, timeout=timeout) as response:
                body = response.read(4096).decode("utf-8", errors="replace").strip()
                if not 200 <= response.status < 300:
                    raise SMSBackendError("SMS provider returned an unsuccessful status")
        except SMSBackendError:
            raise
        except (HTTPError, URLError, TimeoutError, OSError):
            raise SMSBackendError("SMS provider request failed") from None

        if not body or not re.search(r"\b(success|successfully|accepted|queued|ok)\b", body, re.I):
            raise SMSBackendError("SMS provider rejected the message")


def get_backend():
    backend = getattr(settings, "SMS_BACKEND", "console").strip().lower()
    if backend == "console":
        return ConsoleSMSBackend()
    if backend in ("sslwireless", "ssl_wireless"):
        return SSLWirelessSMSBackend()
    raise SMSBackendError("Unknown SMS backend")


def send_sms(phone, message):
    get_backend().send(phone, message)
