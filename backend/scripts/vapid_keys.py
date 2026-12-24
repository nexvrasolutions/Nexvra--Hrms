"""Print a fresh VAPID key pair for browser push, ready to paste into the env file.

    cd backend && .venv/bin/python scripts/vapid_keys.py

The private key must stay on the server: put both lines in the backend env file and restart.
Changing the keys invalidates every existing browser subscription (users re-enable push).
"""

import base64

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid01


def main() -> None:
    vapid = Vapid01()
    vapid.generate_keys()
    # Browsers want base64url of the raw uncompressed EC point, without padding.
    public = vapid.public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    print(f"VAPID_PUBLIC_KEY={base64.urlsafe_b64encode(public).rstrip(b'=').decode()}")
    print("VAPID_PRIVATE_KEY=" + vapid.private_pem().decode().replace("\n", "\\n"))
    print("VAPID_SUBJECT=mailto:hr@your-company.com")


if __name__ == "__main__":
    main()
