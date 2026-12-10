r"""Run the PurePlay pipeline on a local video and print the JSON result.

From the repository root:
    .\.venv\Scripts\python.exe backend\run_inference.py backend\clips\test2.mp4 --mode blur
Outputs output.mp4, output.vtt and report.pdf in the --workdir folder.
"""
import argparse
import json
import time
from pathlib import Path

from filtered_pipeline import FilteringPipeline
from policy import resolve_policy


def main():
    parser = argparse.ArgumentParser(description="Run PurePlay inference on a local video.")
    parser.add_argument("video", type=Path, help="Input MP4, WebM, AVI or MKV video")
    parser.add_argument("--workdir", type=Path, help="Output folder (default: <name>_pureplay)")
    parser.add_argument("--mode", choices=["blur", "cut"], default="blur")
    parser.add_argument("--profile", choices=["child", "teen", "guardian"], default="child")
    args = parser.parse_args()

    source = args.video.resolve()
    if not source.is_file():
        parser.error(f"Input video not found: {source}")
    workdir = (args.workdir or source.with_name(f"{source.stem}_pureplay")).resolve()
    policy = resolve_policy({"type": args.profile}, {}, args.mode)
    result = FilteringPipeline().process(source, workdir, policy=policy,
                                         job={"created_at": time.time(), "filename": source.name})
    result.pop("edit_plan", None)
    result["workdir"] = str(workdir)
    print(json.dumps(result, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
