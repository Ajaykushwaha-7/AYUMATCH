from django.urls import path
from django.contrib.auth.views import LogoutView

from . import views

app_name = "core"

urlpatterns = [
    path("", views.home, name="home"),
    path("health/", views.health_check, name="health"),
    path("accounts/register/", views.register, name="register"),
    path("accounts/login/", views.LocalizedLoginView.as_view(), name="login"),
    path(
        "accounts/logout/",
        LogoutView.as_view(next_page="core:home"),
        name="logout",
    ),
    path("accounts/history/", views.history, name="history"),
    path(
        "accounts/history/<uuid:report_id>/",
        views.history_result,
        name="history_result",
    ),
    path("privacy/", views.privacy, name="privacy"),
]
