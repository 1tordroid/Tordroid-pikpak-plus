"""Cloudflare Turnstile check for the sign-in, sign-up and redeem endpoints."""

import logging
import os
from functools import wraps

import requests
from flask import jsonify, request

from app.core.rate_limit import client_ip

logger = logging.getLogger(__name__)

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


def _secret() -> str:
    return os.getenv("TURNSTILE_SECRET_KEY", "").strip()


def verify_token(token: str) -> bool:
    """Ask Cloudflare whether a widget token is genuine (each token works once)."""
    try:
        res = requests.post(
            SITEVERIFY_URL,
            data={"secret": _secret(), "response": token, "remoteip": client_ip()},
            timeout=10,
        )
        return bool(res.json().get("success"))
    except Exception as e:  # noqa: BLE001
        # Cloudflare unreachable: refuse rather than let bots through
        logger.warning(f"Turnstile verification failed: {e}")
        return False


SITE_KEY = os.getenv("TURNSTILE_SITE_KEY", "0x4AAAAAAG3SNhf_JGPF2t8H").strip()

# Page the Android app opens in a WebView to get a Turnstile token. The widget
# hands the token to the app through the "TordroidApp" bridge; nothing else.
APP_CHECK_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Check</title>
<style>html,body{margin:0;background:transparent}#w{display:flex;justify-content:center;padding:4px}</style>
<script src="https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit" async defer onload="go()"></script>
<script>
function send(t){ if (window.TordroidApp) TordroidApp.onToken(t); }
function go(){ turnstile.render('#w', {sitekey: '%s', theme: 'auto', size: 'flexible',
  callback: send, 'expired-callback': function(){ send(''); }, 'error-callback': function(){ send(''); } }); }
</script></head><body><div id="w"></div></body></html>"""


def require_turnstile(f):
    """Reject the request unless its JSON body has a valid `turnstile_token`.

    Off when TURNSTILE_SECRET_KEY is not set (local development and tests).
    """

    @wraps(f)
    def wrapper(*args, **kwargs):
        if _secret():
            body = request.get_json(silent=True) or {}
            token = body.get("turnstile_token") if isinstance(body, dict) else None
            if not isinstance(token, str) or not token or len(token) > 2048 or not verify_token(token):
                return jsonify(
                    {
                        "error": "Verification failed",
                        "code": "turnstile_failed",
                        "message": "Please complete the check and try again.",
                    }
                ), 403
        return f(*args, **kwargs)

    return wrapper
