"""Django's database cache, except that it never throws away a row that is still wanted.

Lockouts, rate-limit counters, used two-factor codes and resend timers all live in the
cache. Django's backend, once the table holds more than MAX_ENTRIES rows, deletes a
share of them starting from the lowest keys, whether or not they have expired: with the
default of 300 rows, a few hundred requests from a stranger erased the lockout of the
account being guessed (audit R-02). Here only expired rows are ever deleted. The table
is bounded by how fast rows can be made and how long they live, which the per-address
limits (nginx's and the app's) and the daily `housekeeping` take care of.
"""
from django.core.cache.backends.db import DatabaseCache
from django.db import connections, router
from django.utils import timezone


class KeepingDatabaseCache(DatabaseCache):
    def _cull(self, db, cursor, now, num):
        connection = connections[db]
        cursor.execute(
            "DELETE FROM %s WHERE %s < %%s" % (connection.ops.quote_name(self._table), connection.ops.quote_name("expires")),
            [connection.ops.adapt_datetimefield_value(now)],
        )

    def delete_expired(self):
        """For housekeeping: returns how many rows went."""
        db = router.db_for_write(self.cache_model_class)
        now = timezone.now().replace(microsecond=0, tzinfo=None)
        with connections[db].cursor() as cursor:
            self._cull(db, cursor, now, 0)
            return cursor.rowcount
