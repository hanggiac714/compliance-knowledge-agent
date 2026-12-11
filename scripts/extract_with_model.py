"""Explicit external model call; reads this project's .env, never prints credentials."""
import argparse
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from compliance_agent.model_extraction import extract_with_model
from compliance_agent.extraction_review import save_review, replay_review


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path, help="Markdown/text source, or saved record for --replay")
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    if args.replay:
        result = replay_review(args.source)
        print("REPLAY", result["status"], "errors=", len(result["errors"]))
        return
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            if line.strip() and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('\"').strip("'"))
    result = extract_with_model(args.source.read_text(encoding="utf-8"))
    path = save_review(ROOT / "reports/extraction", result)
    print("EXTRACTION", result["status"], "record=", path.name, "errors=", len(result["errors"]))


if __name__ == "__main__":
    main()
