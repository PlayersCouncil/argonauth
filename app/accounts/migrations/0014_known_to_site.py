
import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


def from_links(apps, schema_editor):
    """An account's existing links make it known to the sites whose clients speak for the
    link's system, as a link made from now on does (accounts/notices.py, known_through_link).
    Nothing else is filled in: past sign-ins cannot be told from what is kept (tokens expire)."""
    ClientProfile = apps.get_model("links", "ClientProfile")
    Link = apps.get_model("links", "Link")
    KnownToSite = apps.get_model("accounts", "KnownToSite")
    sites_for = {}
    for system, site in ClientProfile.objects.exclude(site="").exclude(system="").values_list("system", "site"):
        sites_for.setdefault(system, set()).add(site)
    made = set()
    for user_id, system, linked_at in Link.objects.order_by("linked_at").values_list("user_id", "system", "linked_at"):
        for site in sites_for.get(system, ()):
            if (user_id, site) not in made:
                made.add((user_id, site))
                KnownToSite.objects.create(user_id=user_id, site=site, how="link", first=linked_at)


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0013_app_notices"),
        ("links", "0005_client_site"),
    ]

    operations = [
        migrations.CreateModel(
            name="KnownToSite",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("site", models.CharField(max_length=20)),
                ("first", models.DateTimeField(default=django.utils.timezone.now)),
                ("how", models.CharField(max_length=10)),
                ("last_sign_in", models.DateTimeField(blank=True, null=True)),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="known_to_sites",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("user", "site"), name="one_record_per_account_and_site"
                    )
                ],
            },
        ),
        migrations.RunPython(from_links, migrations.RunPython.noop),
    ]
