from django.urls import path

from . import views

app_name = "recommender"

urlpatterns = [
    path("", views.results, name="index"),
    path("results/", views.results, name="results"),
]
