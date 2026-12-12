"""Entry point for a public site on PythonAnywhere, where a proxy handles HTTPS. See README.md."""
import os

os.environ["HTTPS_ONLY"] = "1"  # must be set before app is imported

from app import app  # noqa: E402


def application(environ, start_response):
    environ["wsgi.url_scheme"] = "https"  # QR codes hold full addresses
    # shortcut: trusts PythonAnywhere's X-Real-IP, change it on a host that lets visitors set that header
    environ["REMOTE_ADDR"] = environ.get("HTTP_X_REAL_IP") or environ["REMOTE_ADDR"]
    return app(environ, start_response)
