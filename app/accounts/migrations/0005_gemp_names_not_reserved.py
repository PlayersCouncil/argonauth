from django.db import migrations


def drop_system_names(apps, schema_editor):
    """Names of Gemp players are no longer reserved (Ketura, 2026-11-22): remove any that were loaded."""
    ReservedName = apps.get_model("accounts", "ReservedName")
    ReservedName.objects.exclude(source__in=["fixed", "held"]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0004_account_event"),
    ]

    operations = [
        migrations.RunPython(drop_system_names, migrations.RunPython.noop),
        migrations.RemoveField(model_name="reservedname", name="external_id"),
    ]
