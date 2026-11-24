"""Password hashing, and the memory it needs (audit R-01).

Argon2id with Django's parameters: 100 MiB, two passes, eight lanes. Each password check
takes that 100 MiB for a fraction of a second and gives it back. The app has four request
threads, so four checks can run at once: 400 MiB on top of the 100 to 150 the app uses
anyway. The container is given 1 GB (Ketura, 2026-11-24). The audit found it at 256 MB,
where two sign-ins at the same moment had the kernel kill the worker.

The parameters are written out here, not inherited, so that a Django upgrade cannot raise
them unnoticed. docker/docker-compose.yml (mem_limit), docker/entrypoint.sh (--threads)
and this file belong together: tests/test_audit_limits.py does the sum and fails if they
stop fitting. Change one, check the others.

A hash made with other parameters still verifies, at the cost it was made with, and is
re-made with these the next time its owner signs in.
"""
from django.contrib.auth.hashers import Argon2PasswordHasher


class Argon2Hasher(Argon2PasswordHasher):
    memory_cost = 102400  # KiB
    time_cost = 2
    parallelism = 8  # lanes share the memory: this does not multiply it
