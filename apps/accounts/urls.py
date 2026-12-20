from django.contrib.auth import views as auth
from django.urls import path, reverse_lazy
from . import views
from .forms import OnboardingPasswordChangeForm

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("login/", views.ProtectedLoginView.as_view(), name="login"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("profile/", views.profile, name="profile"),
    path("language/", views.language_switch, name="language_switch"),
    path("password/", auth.PasswordChangeView.as_view(template_name="accounts/password.html",
                                                      form_class=OnboardingPasswordChangeForm,
                                                      success_url=reverse_lazy("profile")), name="password_change"),
    path("users/", views.user_list, name="user_list"),
    path("users/new/", views.user_create, name="user_create"),
    path("users/parents/", views.parents, name="user_parents"),
    path("users/<int:pk>/edit/", views.user_edit, name="user_edit"),
    path("users/<int:pk>/toggle/", views.user_toggle, name="user_toggle"),
    path("security/locked-accounts/", views.locked_accounts, name="locked_accounts"),
    path("security/locked-accounts/<int:pk>/unlock/", views.unlock_account, name="unlock_account"),
    path("deletion-requests/", views.deletion_requests, name="deletion_requests"),
    path("deletion-requests/<int:pk>/decide/", views.deletion_request_decide, name="deletion_request_decide"),
    path("security/2fa/setup/", views.two_factor_setup, name="two_factor_setup"),
    path("security/2fa/qr.svg", views.two_factor_qr, name="two_factor_qr"),
    path("security/2fa/verify/", views.two_factor_verify, name="two_factor_verify"),
    path("security/2fa/disable/", views.two_factor_disable, name="two_factor_disable"),
    path("security/2fa/policy/", views.two_factor_settings, name="two_factor_settings"),
    path("security/2fa/reset/<int:pk>/", views.two_factor_reset, name="two_factor_reset"),
]
