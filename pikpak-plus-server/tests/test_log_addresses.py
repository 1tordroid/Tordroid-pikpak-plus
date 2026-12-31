"""No log line carries an email address, whichever handler writes it"""
import io
import logging

import pytest
from celery.app.log import TaskFormatter
from celery.utils.log import ColorFormatter

from app import StructuredLogger

ADDRESS = "some.person+tag@mail.example.com"


@pytest.mark.parametrize("formatter", [
    logging.Formatter("%(message)s"),
    StructuredLogger(),
    ColorFormatter("%(message)s", use_color=False),
    TaskFormatter("%(message)s", use_color=False),
])
def test_no_address_in_any_log_line(formatter):
    out = io.StringIO()
    handler = logging.StreamHandler(out)
    handler.setFormatter(formatter)
    log = logging.getLogger("pikpakapi.auth")
    log.addHandler(handler)
    try:
        log.warning("Performing full username/password login for %s.", ADDRESS)
        log.warning(f"Failed to list files for {ADDRESS}: no answer")
        log.warning("%(r)s", {"r": f"GET /api/admin/users/{ADDRESS.replace('@', '%40')}/logs"})
        log.warning("twice %s json %s", ADDRESS.replace("@", "%2540"), ADDRESS.replace("@", "\\u0040"))
        log.warning("Names: राम@example.com, o'neil@example.com")
        try:
            raise ValueError(f"no user {ADDRESS}")
        except ValueError:
            log.exception("Lookup failed")
        log.warning("Done %s of %d", "files", 3)
    finally:
        log.removeHandler(handler)

    text = out.getvalue()
    for part in ("some", "person", "tag", "example", "%40", "%2540", "u0040"):
        assert part not in text
    assert "Failed to list files for [user]: no answer" in text
    assert "Names: [user], [user]" in text
    assert "ValueError: no user [user]" in text
    assert "Done files of 3" in text
