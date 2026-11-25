"""Django's database cache, except that it never throws away a row that is still wanted,
and never counts the table.

Lockouts, rate-limit counters, used two-factor codes and resend timers all live in the
cache. Django's backend, once the table holds more than MAX_ENTRIES rows, deletes a
share of them starting from the lowest keys, whether or not they have expired: with the
default of 300 rows, a few hundred requests from a stranger erased the lockout of the
account being guessed (audit R-02). Here only expired rows are ever deleted.

Django's backend also runs SELECT COUNT(*) over the whole table before every write, to
decide whether to cull: 6 ms at 50,000 rows and growing with the table, on every request
that is rate-limited (audit S-08). Here a write does not count anything. Instead, about
one write in CACHE_PURGE_EVERY first deletes up to CACHE_PURGE_BATCH expired rows (by the
`expires` index that createcachetable makes), and the daily `housekeeping` deletes the
rest. So expired rows are removed faster than writes can add rows, and MAX_ENTRIES is
not used.
"""
import base64
import itertools
import pickle
from datetime import datetime, timezone as dt_timezone

from django.conf import settings
from django.core.cache.backends.base import DEFAULT_TIMEOUT
from django.core.cache.backends.db import DatabaseCache
from django.db import DatabaseError, connections, models, router, transaction
from django.utils import timezone

_writes = itertools.count(1)  # in this process; next() on it is atomic in CPython


class KeepingDatabaseCache(DatabaseCache):
    def _cull(self, db, cursor, now, num):
        """Django calls this when it thinks the table is full: only expired rows go."""
        self._delete_expired_batch(db, cursor, now, None)

    def _delete_expired_batch(self, db, cursor, now, limit):
        connection = connections[db]
        table, expires = connection.ops.quote_name(self._table), connection.ops.quote_name("expires")
        now = connection.ops.adapt_datetimefield_value(now)
        if limit is None:
            cursor.execute(f"DELETE FROM {table} WHERE {expires} < %s", [now])
        elif connection.vendor == "mysql":
            cursor.execute(f"DELETE FROM {table} WHERE {expires} < %s LIMIT %s", [now, limit])
        else:
            key = connection.ops.quote_name("cache_key")
            cursor.execute(
                f"DELETE FROM {table} WHERE {key} IN (SELECT {key} FROM {table} WHERE {expires} < %s LIMIT %s)",
                [now, limit],
            )
        return cursor.rowcount

    def delete_expired(self, limit=None):
        """Delete expired rows: all of them (for housekeeping, in batches so that no one
        statement holds the table for long), or at most `limit`. Returns how many went."""
        db = router.db_for_write(self.cache_model_class)
        now = timezone.now().replace(microsecond=0, tzinfo=None)
        batch = settings.CACHE_PURGE_BATCH
        total = 0
        with connections[db].cursor() as cursor:
            while True:
                gone = self._delete_expired_batch(db, cursor, now, batch if limit is None else min(batch, limit - total))
                total += gone
                if gone < batch or (limit is not None and total >= limit):
                    return total

    def _base_set(self, mode, key, value, timeout=DEFAULT_TIMEOUT):
        """Django 5.2's own, less the count of the table and the cull that followed it."""
        if next(_writes) % settings.CACHE_PURGE_EVERY == 0:
            try:
                self.delete_expired(limit=settings.CACHE_PURGE_BATCH)
            except DatabaseError:
                pass  # tidying only: never a reason for the write itself to fail
        timeout = self.get_backend_timeout(timeout)
        db = router.db_for_write(self.cache_model_class)
        connection = connections[db]
        quote_name = connection.ops.quote_name
        table = quote_name(self._table)

        with connection.cursor() as cursor:
            now = timezone.now().replace(microsecond=0)
            if timeout is None:
                exp = datetime.max
            else:
                exp = datetime.fromtimestamp(timeout, tz=dt_timezone.utc if settings.USE_TZ else None)
            exp = exp.replace(microsecond=0)
            b64encoded = base64.b64encode(pickle.dumps(value, self.pickle_protocol)).decode("latin1")
            try:
                with transaction.atomic(using=db):
                    cursor.execute(
                        "SELECT %s, %s FROM %s WHERE %s = %%s"
                        % (quote_name("cache_key"), quote_name("expires"), table, quote_name("cache_key")),
                        [key],
                    )
                    result = cursor.fetchone()
                    if result:
                        current_expires = result[1]
                        expression = models.Expression(output_field=models.DateTimeField())
                        for converter in connection.ops.get_db_converters(expression) + expression.get_db_converters(
                            connection
                        ):
                            current_expires = converter(current_expires, expression, connection)
                    exp = connection.ops.adapt_datetimefield_value(exp)
                    if result and mode == "touch":
                        cursor.execute(
                            "UPDATE %s SET %s = %%s WHERE %s = %%s" % (table, quote_name("expires"), quote_name("cache_key")),
                            [exp, key],
                        )
                    elif result and (mode == "set" or (mode == "add" and current_expires < now)):
                        cursor.execute(
                            "UPDATE %s SET %s = %%s, %s = %%s WHERE %s = %%s"
                            % (table, quote_name("value"), quote_name("expires"), quote_name("cache_key")),
                            [b64encoded, exp, key],
                        )
                    elif mode != "touch":
                        cursor.execute(
                            "INSERT INTO %s (%s, %s, %s) VALUES (%%s, %%s, %%s)"
                            % (table, quote_name("cache_key"), quote_name("value"), quote_name("expires")),
                            [key, b64encoded, exp],
                        )
                    else:
                        return False  # touch failed
            except DatabaseError:
                # As in Django: to be thread-safe, updates and inserts may fail silently
                return False
            return True
