import base64
import json
import os
import threading
from pathlib import Path

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid
from pywebpush import WebPushException, webpush


ROOT = Path(__file__).resolve().parent
PRIVATE_KEY = Path(os.getenv("VAPID_PRIVATE_KEY") or ROOT / ".vapid_private.pem")
SUBJECT = os.getenv("VAPID_SUBJECT", "mailto:admin@localhost")
_lock = threading.Lock()
_vapid = None


def vapid():
    global _vapid
    with _lock:
        if _vapid is None:
            if not PRIVATE_KEY.exists():
                generated = Vapid()
                generated.generate_keys()
                generated.save_key(str(PRIVATE_KEY))
            _vapid = Vapid.from_file(str(PRIVATE_KEY))
        return _vapid


def public_key():
    instance = vapid()
    value = instance.public_key.public_bytes(
        encoding=Encoding.X962,
        format=PublicFormat.UncompressedPoint,
    )
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def send_notification(subscription, title, body, url="/"):
    payload = json.dumps({"title": title, "body": body, "url": url})
    webpush(
        subscription_info={
            "endpoint": subscription["endpoint"],
            "keys": {
                "p256dh": subscription["p256dh"],
                "auth": subscription["auth"],
            },
        },
        data=payload,
        vapid_private_key=vapid(),
        vapid_claims={"sub": SUBJECT},
        ttl=120,
    )


def send_to_subscriptions(subscriptions, title, body, url="/"):
    expired = []
    for subscription in subscriptions:
        try:
            send_notification(subscription, title, body, url)
        except WebPushException as error:
            response = getattr(error, "response", None)
            if response is not None and response.status_code in (404, 410):
                expired.append(subscription["endpoint"])
    return expired
