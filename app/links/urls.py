from django.urls import path

from . import api, views

urlpatterns = [
    # The address is /linked/ in mellon-plan 02 and in what the apps were told; the screen is "PC Accounts"
    path("linked/", views.pc_accounts, name="linked_accounts"),
    path("api/v1/links", api.assert_link, name="link_api_assert"),
    path("api/v1/links/<str:external_id>", api.lookup_link, name="link_api_lookup"),
]
