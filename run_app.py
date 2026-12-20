"""
Single-command launcher for the FinMatch AI full-stack web platform.

Usage:
    python run_app.py
    python run_app.py --host 0.0.0.0 --port 8080 --reload
"""

from __future__ import annotations

import argparse
import uvicorn

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch the FinMatch AI Web Platform")
    parser.add_argument("--host", default="127.0.0.1", help="Host interface to bind (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Port to listen on (default: 8000)")
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload for development")
    args = parser.parse_args()

    print("=" * 66)
    print("  FinMatch AI — Wealth Opportunity & Portfolio Platform")
    print("=" * 66)
    print(f"  Dashboard : http://{args.host}:{args.port}")
    print(f"  API Docs  : http://{args.host}:{args.port}/docs")
    print("  Press Ctrl+C to stop.")
    print("=" * 66)

    uvicorn.run("app.main:app", host=args.host, port=args.port, reload=args.reload)


if __name__ == "__main__":
    main()
