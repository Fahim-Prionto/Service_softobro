import secrets

import pyotp
from django.contrib.auth.hashers import check_password, make_password

from .models import TwoFactorSettings


def two_factor_system_enabled():
    enabled = TwoFactorSettings.objects.filter(pk=1).values_list("enabled", flat=True).first()
    return enabled is not False


def required_roles():
    settings = TwoFactorSettings.objects.filter(pk=1).values("enabled", "required_roles").first()
    if settings and not settings["enabled"]:
        return ()
    roles = settings["required_roles"] if settings else None
    return tuple(roles or ("SUPER_ADMIN",))


def new_secret():
    return pyotp.random_base32()


def verify_code(secret, code):
    return bool(secret and pyotp.TOTP(secret).verify((code or "").replace(" ", ""), valid_window=1))


def new_recovery_codes():
    return [secrets.token_hex(4).upper() for _ in range(8)]


def hash_recovery_codes(codes):
    return [make_password(code) for code in codes]


def consume_recovery_code(user, code):
    if not code:
        return False
    hashes = list(user.totp_recovery_codes)
    for index, value in enumerate(hashes):
        if check_password(code.strip().upper(), value):
            del hashes[index]
            user.totp_recovery_codes = hashes
            user.save(update_fields=["totp_recovery_codes"])
            return True
    return False
