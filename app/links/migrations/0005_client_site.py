from django.db import migrations, models

# The sites as they were when this migration was written (settings.NOTIFY_SITES)
SITES = ("gemp", "redbook", "wiki", "forum")


def site_for(client_id):
    """The rule of oidc.clients.site_for_client_id, as it was then: a client whose ID is a
    site's name, or starts with it and a hyphen (`gemp`, `gemp-dev`), is that site's. Its
    system is not used: the reference client asserts links for GEMP and is not GEMP."""
    lowered = client_id.lower()
    for site in SITES:
        if lowered == site or lowered.startswith(site + "-"):
            return site
    return ""


def fill(apps, schema_editor):
    ClientProfile = apps.get_model("links", "ClientProfile")
    for profile in ClientProfile.objects.all():
        site = site_for(profile.client_id)
        if site:
            ClientProfile.objects.filter(pk=profile.pk).update(site=site)


class Migration(migrations.Migration):

    dependencies = [
        ("links", "0004_system_names"),
    ]

    operations = [
        migrations.AddField(
            model_name="clientprofile",
            name="site",
            field=models.CharField(blank=True, max_length=20),
        ),
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
