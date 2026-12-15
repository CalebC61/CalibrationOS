"""Live-server integration tests are skipped unless RUN_INTEGRATION=1 and
REACT_APP_BACKEND_URL points at a running CalibrationOS API.

pytest.ini puts backend/ on sys.path. server.py reads MONGO_URL and DB_NAME
when it is imported, so the defaults are set here, before any test module."""
import os

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "ci")

INTEGRATION_MODULES = [
    "test_assist.py",
    "test_calibrationos.py",
    "test_growth.py",
    "test_iteration3.py",
    "test_iteration4.py",
]

_enabled = os.environ.get("RUN_INTEGRATION") == "1" and os.environ.get("REACT_APP_BACKEND_URL")
collect_ignore = [] if _enabled else INTEGRATION_MODULES
