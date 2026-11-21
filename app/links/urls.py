from django.urls import path

from . import api, views

urlpatterns = [
    path("linked/", views.linked_accounts, name="linked_accounts"),
    path("api/v1/links", api.assert_link, name="link_api_assert"),
    path("api/v1/links/<str:external_id>", api.lookup_link, name="link_api_lookup"),
]
