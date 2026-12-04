from django.urls import path

from . import views

app_name = "help"

urlpatterns = [
    path("", views.guide_list, name="list"),
    path("whats-new/seen/", views.whats_new_seen, name="whats_new_seen"),
    path("<slug:slug>/", views.guide_detail, name="guide"),
]
