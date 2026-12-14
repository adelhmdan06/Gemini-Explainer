"""Entry point for running the Explainer worker via `python -m explainer`."""

from .worker import main

if __name__ == "__main__":
    raise SystemExit(main())
