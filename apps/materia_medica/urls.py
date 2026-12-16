from django.urls import path

from . import views

app_name = "materia_medica"

urlpatterns = [
    path("search/", views.search_page, name="search"),
    path("search/results/", views.search_results, name="search_results"),
    path("herbs/<int:pk>/", views.herb_detail, name="herb_detail"),
    path("formulations/<int:pk>/", views.formulation_detail, name="formulation_detail"),
]
