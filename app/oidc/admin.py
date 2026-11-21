from django.contrib import admin

from allauth.idp.oidc.models import Client, Token

# allauth registers these as freely editable. Clients are created and changed
# by `manage.py client` only (exact redirect addresses, one grant type), so the
# admin shows them and nothing more; tokens are not shown at all.
for model in (Client, Token):
    if admin.site.is_registered(model):
        admin.site.unregister(model)


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "redirect_uris", "scopes", "created_at")
    exclude = ("secret",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
