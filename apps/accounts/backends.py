from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q


class PhoneOrUsernameBackend(ModelBackend):
    """Log in with username or phone number."""
    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or not password:
            return None
        User = get_user_model()
        user = User.objects.filter(Q(username__iexact=username) | Q(phone=username)).first()
        if user and user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
