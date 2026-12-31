"""Check the sign-in settings of `.env`; `--send-test-email you@example.com` tries the mail too."""

import typer

from kpitree.auth.check import main

if __name__ == "__main__":
    typer.run(main)
