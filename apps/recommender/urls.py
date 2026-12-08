from django.http import HttpResponse
from django.urls import path

app_name = "recommender"


def _placeholder(request):
    return HttpResponse("Recommender endpoints will be implemented in the next phase.")


urlpatterns = [
    path("", _placeholder, name="index"),
]
