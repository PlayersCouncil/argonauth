"""allauth's two email rules, enforced by the database on MariaDB too.

allauth declares them as conditional unique constraints:
  - a verified address belongs to one account          (unique email WHERE verified)
  - an account has one primary address                 (unique user WHERE primary)
PostgreSQL and SQLite create those. MariaDB has no conditional unique
index, so Django skips them there (warning models.W036) and only allauth's
application-level checks remain: two requests racing could both pass.

MariaDB does allow a unique index on a generated column, and NULLs never
collide in one. So: a column that is the address when verified and NULL
otherwise, uniquely indexed; and the same for user-when-primary.
"""
from django.db import migrations

FORWARD = [
    "ALTER TABLE account_emailaddress "
    "ADD COLUMN argonauth_verified_email varchar(254) AS (IF(verified, LOWER(email), NULL)) VIRTUAL, "
    "ADD UNIQUE INDEX argonauth_unique_verified_email (argonauth_verified_email)",
    "ALTER TABLE account_emailaddress "
    "ADD COLUMN argonauth_primary_user uuid AS (IF(`primary`, user_id, NULL)) VIRTUAL, "
    "ADD UNIQUE INDEX argonauth_unique_primary_email (argonauth_primary_user)",
]
BACKWARD = [
    "ALTER TABLE account_emailaddress DROP INDEX argonauth_unique_primary_email, DROP COLUMN argonauth_primary_user",
    "ALTER TABLE account_emailaddress DROP INDEX argonauth_unique_verified_email, DROP COLUMN argonauth_verified_email",
]


def _run(statements):
    def run(apps, schema_editor):
        if schema_editor.connection.vendor != "mysql":
            return  # the database already enforces allauth's own constraints
        for statement in statements:
            schema_editor.execute(statement)

    return run


class Migration(migrations.Migration):
    # MariaDB cannot roll back schema changes, so Django will not run them inside a transaction
    atomic = False

    dependencies = [
        ("accounts", "0002_reserved_names_and_account_state"),
        ("account", "0009_emailaddress_unique_primary_email"),
    ]

    operations = [migrations.RunPython(_run(FORWARD), _run(BACKWARD))]
