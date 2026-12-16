from django.urls import path

from . import views

app_name = "recommender"

urlpatterns = [
    path("analytics/", views.analytics_dashboard, name="analytics_dashboard"),
    path(
        "analytics/reports/<uuid:report_id>/",
        views.analytics_report_detail,
        name="analytics_report_detail",
    ),
    path(
        "reports/<uuid:report_id>/pdf/",
        views.download_report_pdf,
        name="download_report_pdf",
    ),
    path("", views.results, name="index"),
    path("results/", views.results, name="results"),
]
