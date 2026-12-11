"""Where the image is built from. The Dockerfile lives in docker/ beside the compose file,
but is built with the repository's root as its context: these pin the three things that
must agree for `docker compose up --build` to work (the compose file, the Dockerfile's
COPY paths, and the ignore file at the context's root). The site, its jobs and the folder
preparation are three containers of the one image, so the build is said once, in what
they share."""
import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COMPOSE = REPO / "docker" / "docker-compose.yml"


def _build():
    """(the context folder, the Dockerfile) as docker/docker-compose.yml names them."""
    block = re.search(r"\nx-app: &app\n  build:\n(?:\s*#.*\n)*\s*context: (\S+)\n\s*dockerfile: (\S+)\n", COMPOSE.read_text())
    assert block, "docker-compose.yml no longer says where the image is built from"
    context = (COMPOSE.parent / block.group(1)).resolve()
    return context, context / block.group(2)


def _copied(dockerfile):
    """What the Dockerfile takes from the context (not from an earlier stage)."""
    return [m.group(1) for m in re.finditer(r"^COPY (?!--from)(\S+) \S+$", dockerfile.read_text(), flags=re.M)]


def test_the_compose_file_points_at_the_dockerfile_in_the_docker_folder():
    context, dockerfile = _build()
    assert context == REPO
    assert dockerfile == REPO / "docker" / "Dockerfile" and dockerfile.is_file()
    assert not (REPO / "Dockerfile").exists()  # one Dockerfile, in one place


def test_everything_the_dockerfile_copies_is_there_from_the_context_root():
    context, dockerfile = _build()
    copied = _copied(dockerfile)
    assert copied == ["requirements.txt", "app/", "docker/entrypoint.sh"]
    for path in copied:
        assert (context / path).exists(), path


def test_the_ignore_file_at_the_context_root_lets_through_exactly_what_is_copied():
    """It hides everything else from the build: docker/secrets and docker/database above all."""
    context, dockerfile = _build()
    lines = [line for line in (context / ".dockerignore").read_text().split() if not line.startswith("#")]
    assert lines[0] == "*"
    assert sorted(line[1:] for line in lines if line.startswith("!")) == sorted(_copied(dockerfile))
