"""Run the local UI with ``python -m ui``."""

from __future__ import annotations

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(description="BIM4LCA UC1 inspection and topology explorer")
    parser.add_argument("--port", type=int, default=8050)
    args = parser.parse_args()
    try:
        from .app import create_app
    except ImportError as exc:
        if exc.name in {"dash", "plotly"}:
            parser.exit(2, "Install the optional UI dependencies: pip install -e '.[ui]'\n")
        raise
    create_app().run(host="127.0.0.1", port=args.port, debug=False)


if __name__ == "__main__":
    main()
