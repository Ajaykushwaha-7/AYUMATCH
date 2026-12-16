"""Root URL configuration for AyuMatch."""

from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "AyuMatch Administration"
admin.site.site_title = "AyuMatch Admin"
admin.site.index_title = "Ayurvedic Knowledge Base & Recommendation Admin"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("apps.core.urls")),
    path("", include("apps.materia_medica.urls")),
    path("recommend/", include("apps.recommender.urls")),
]
