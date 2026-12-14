"""Start the local pilot without copying setup codes into a file or command history."""
import getpass
import os
import secrets
import sys

import uvicorn

import core


if __name__ == "__main__":
    core.init()
    with core.tx(False) as db:
        first = not db.execute("SELECT 1 FROM users LIMIT 1").fetchone()
    if first and not os.getenv("VOICE_SETUP_CODE"):
        if not sys.stdin.isatty():
            sys.exit("First run requires an interactive terminal or VOICE_SETUP_CODE.")
        setup = getpass.getpass("Choose a temporary setup code (16–100 characters). Use it to register the first account: ")
        if not 16 <= len(setup.strip()) <= 100 or setup.strip() != setup:
            sys.exit("Use 16–100 characters without surrounding spaces.")
        if not secrets.compare_digest(setup.encode(), getpass.getpass("Confirm setup code: ").encode()):
            sys.exit("Setup codes do not match.")
        os.environ["VOICE_SETUP_CODE"] = setup
    uvicorn.run("app:app", host="127.0.0.1", port=8100, access_log=False, proxy_headers=False)

