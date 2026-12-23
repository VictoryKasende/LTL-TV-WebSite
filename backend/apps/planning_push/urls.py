from django.urls import path

from . import views

# Sous /v1/push/ (config/urls.py), sans barre finale comme le reste de /v1.
urlpatterns = [
    path("key", views.key),
    path("subscribe", views.subscribe),
    path("unsubscribe", views.unsubscribe),
    path("test", views.test),
]
