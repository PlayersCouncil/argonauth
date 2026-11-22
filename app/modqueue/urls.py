from django.urls import path

from . import views

urlpatterns = [
    path("moderation/", views.mod_queue, name="mod_queue"),
    path("moderation/<int:pk>/", views.mod_queue_act, name="mod_queue_act"),
]
