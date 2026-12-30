import argparse
import json
import os
from pathlib import Path

import uvicorn

from .api import create_app, make_planner
from .benchmark import evaluate, format_report
from .lab import SQLiteLab, build_lab_app


def main():
    parser = argparse.ArgumentParser(description="SentinelOps local incident lab")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="Run dashboard and agent API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    lab = sub.add_parser("lab", help="Run separate HTTP simulation service")
    lab.add_argument("--host", default="127.0.0.1")
    lab.add_argument("--port", type=int, default=8001)
    lab.add_argument("--db", default="data/lab.sqlite")
    bench = sub.add_parser("benchmark", help="Evaluate the planner against synthetic ground truth")
    bench.add_argument("--planner", choices=("demo", "ollama"), default="demo")
    bench.add_argument("--approve-sandbox", action="store_true",
                       help="Explicit approval for benchmark-only simulated recovery")
    bench.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.command == "serve":
        uvicorn.run(create_app(), host=args.host, port=args.port)
    elif args.command == "lab":
        uvicorn.run(build_lab_app(SQLiteLab(args.db)), host=args.host, port=args.port)
    else:
        report = evaluate(make_planner(args.planner), args.approve_sandbox)
        text = format_report(report)
        print(text)
        if args.output:
            args.output.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
