import os
import stat

import pytest
from django.core.management import CommandError, call_command


def test_generate_signing_key_writes_a_private_file_once(tmp_path, settings):
    settings.SIGNING_KEY_FILE = tmp_path / "oidc_signing_key.pem"
    call_command("generate_signing_key")
    pem = settings.SIGNING_KEY_FILE.read_text()
    assert pem.startswith("-----BEGIN PRIVATE KEY-----")
    assert stat.S_IMODE(os.stat(settings.SIGNING_KEY_FILE).st_mode) == 0o400

    # Never replaced: doing so would break every app's logins
    with pytest.raises(CommandError):
        call_command("generate_signing_key")
    call_command("generate_signing_key", "--if-missing")
    assert settings.SIGNING_KEY_FILE.read_text() == pem


def test_generate_signing_key_explains_a_missing_folder(tmp_path, settings):
    settings.SIGNING_KEY_FILE = tmp_path / "absent" / "oidc_signing_key.pem"
    with pytest.raises(CommandError, match="secrets folder"):
        call_command("generate_signing_key")
