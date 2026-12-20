import getpass
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path

from werkzeug.security import generate_password_hash


def main():
    if not sys.stdin.isatty():
        sys.exit("Open an interactive terminal to configure the administrator.")
    username = input("Administrator username [hiq]: ").strip() or "hiq"
    if len(username) > 80:
        sys.exit("Use a username of up to 80 characters.")
    password = getpass.getpass("Administrator password: ")
    if not 8 <= len(password) <= 256:
        sys.exit("Use a password of 8 to 256 characters.")
    if password != getpass.getpass("Confirm administrator password: "):
        sys.exit("Passwords do not match.")

    path = Path("/etc/tv-display/admin-auth.json")
    config = {"username": username, "password_hash": generate_password_hash(password),
              "session_key": secrets.token_hex(32)}
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as credential:
        temporary_path = Path(credential.name)
        try:
            json.dump(config, credential)
            credential.close()
            os.replace(temporary_path, path)
        finally:
            temporary_path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
