"""Entry point: `uvicorn main:app`. Everything lives in app/ and jobs/."""
import sys

if sys.version_info < (3, 9):
    sys.exit("LogicMate job service needs Python 3.9 or newer (3.11 recommended, as in production). "
             "On a Mac: brew install python@3.11, then run ./run-local.sh")
from app.server import app  # noqa: F401
