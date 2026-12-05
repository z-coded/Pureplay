"""Run the local GPU moderation pipeline and print a timestamped JSON report.

From the repository root:
    .\\.venv\\Scripts\\python.exe backend\\run_inference.py backend\\clips\\test2.mp4
"""
import argparse
import json
from pathlib import Path

from filtered_pipeline import FilteringPipeline


def main():
    parser = argparse.ArgumentParser(description="Run PurePlay inference on a local video.")
    parser.add_argument("video", type=Path, help="Input .mp4 or .webm video")
    parser.add_argument("--output", type=Path, help="Filtered preview path (default: <name>_filtered.mp4)")
    args = parser.parse_args()

    source = args.video.resolve()
    if not source.is_file():
        parser.error(f"Input video not found: {source}")
    output = (args.output or source.with_name(f"{source.stem}_filtered.mp4")).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    result = FilteringPipeline().process(source, output, strict_verification=False)
    result["source_path"] = str(source)
    result["output_path"] = str(output)
    result["status"] = "demo_preview" if result["guardrail_verdict"]["demo_preview"] else "processed_review_required"
    print(json.dumps(result, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
