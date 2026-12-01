"""Entry point for the platform desktop bundles."""

from multiprocessing import freeze_support

if __name__ == "__main__":
    freeze_support()
    from omarg.app import main

    raise SystemExit(main())
