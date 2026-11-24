"""Email addresses are compared exactly on MariaDB (audit R-07).

MariaDB's default comparison ignores accents and letter case, so to the database
`frodo@gmäil.com` and `frodo@gmail.com` were one address. Whoever verified the first
(by owning the look-alike domain) made the unique index of 0003 refuse the second:
the real owner could never verify their own address. allauth stores every address in
lower case, so nothing is lost by comparing them byte for byte.

The generated column and its index are rebuilt, since they compare the same way as
the column they are made from.
"""
from django.db import migrations

EXACT = "CHARACTER SET utf8mb4 COLLATE utf8mb4_bin"
DROP = "ALTER TABLE account_emailaddress DROP INDEX argonauth_unique_verified_email, DROP COLUMN argonauth_verified_email"
ADD = (
    "ALTER TABLE account_emailaddress "
    "ADD COLUMN argonauth_verified_email varchar(254) {collation} AS (IF(verified, LOWER(email), NULL)) VIRTUAL, "
    "ADD UNIQUE INDEX argonauth_unique_verified_email (argonauth_verified_email)"
)
FORWARD = [
    DROP,
    "UPDATE account_emailaddress SET email = LOWER(email)",
    f"ALTER TABLE account_emailaddress MODIFY email varchar(254) {EXACT} NOT NULL",
    ADD.format(collation=EXACT),
]
BACKWARD = [
    DROP,
    "ALTER TABLE account_emailaddress MODIFY email varchar(254) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci NOT NULL",
    ADD.format(collation=""),
]


def _run(statements):
    def run(apps, schema_editor):
        if schema_editor.connection.vendor != "mysql":
            return  # SQLite (the unit tests) already compares exactly
        for statement in statements:
            schema_editor.execute(statement)

    return run


class Migration(migrations.Migration):
    atomic = False  # MariaDB cannot roll back schema changes

    dependencies = [("accounts", "0008_display_name_plain_text")]

    operations = [migrations.RunPython(_run(FORWARD), _run(BACKWARD))]
