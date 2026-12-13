from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q


def user_for_identifier(identifier):
    if not identifier:
        return None
    User = get_user_model()
    matches = User.objects.filter(
        Q(username__iexact=identifier)
        | Q(phone=identifier)
        | Q(email__iexact=identifier)
    )
    users = list(matches[:2])
    return users[0] if len(users) == 1 else None


class PhoneOrUsernameBackend(ModelBackend):
    """Log in with a unique email address, username, or phone number."""
    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or not password:
            return None
        user = user_for_identifier(username.strip())
        if user and user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
