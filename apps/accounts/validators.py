from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _


class LetterAndDigitValidator:
    def validate(self, password, user=None):
        if not any(character.isalpha() for character in password):
            raise ValidationError(_("Password must contain at least one letter."))
        if not any(character.isdigit() for character in password):
            raise ValidationError(_("Password must contain at least one digit."))

    def get_help_text(self):
        return "Your password must contain at least one letter and one digit."
