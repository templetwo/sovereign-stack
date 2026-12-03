"""Port survey, bridge-suite half (a TEST INSTRUMENT; see sitecustomize.py here).

The bridge suite already refuses every TCP connect (bridge/conftest.py
_no_inet_sockets) and every upstream SSE open (_no_live_upstream), and both
raise UpstreamBlocked BEFORE any audit event fires, so the audit hook alone
would never see those attempts. This plugin logs each UpstreamBlocked as it is
made, so the survey lists the attempts that suite already stops as well.
Load it with ``-p port_survey_plugin`` (this folder must be on PYTHONPATH).
"""

import sys

import sitecustomize as _survey


def pytest_configure(config):
    for mod in list(sys.modules.values()):
        cls = getattr(mod, "UpstreamBlocked", None)
        if cls is None or getattr(cls, "_port_survey_wrapped", False):
            continue
        original = cls.__init__

        def __init__(self, *args, _original=original, **kwargs):
            _survey._logged(
                {"kind": "UpstreamBlocked", "msg": str(args[0])[:300] if args else ""}
            )
            _original(self, *args, **kwargs)

        cls.__init__ = __init__
        cls._port_survey_wrapped = True
