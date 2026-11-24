"""Password hashing sized for the container it runs in (audit R-01).

Django's Argon2 default takes 100 MiB for each hash. The app container has 256 MiB and
four request threads, so two sign-ins at the same moment were enough to have the kernel
kill the worker. These are OWASP's minimum Argon2id parameters (19 MiB, two passes, one
lane): four at once take 76 MiB.

docker/docker-compose.yml (mem_limit), docker/entrypoint.sh (--threads) and this file
belong together; tests/test_capacity.py does the sum and fails if they stop fitting.
A hash made with other parameters still verifies, and is re-made with these the next
time its owner signs in. Until then, checking it costs what it was made with: a database
of hashes made at Django's 100 MiB (a dev database from before this file, or accounts
imported from elsewhere) can still exhaust the container. There are none in production,
which has had no accounts under any other setting.
"""
from django.contrib.auth.hashers import Argon2PasswordHasher


class Argon2Hasher(Argon2PasswordHasher):
    memory_cost = 19456  # KiB
    time_cost = 2
    parallelism = 1
