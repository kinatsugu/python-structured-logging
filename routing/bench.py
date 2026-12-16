"""Fluent Bit と Vector が、たまったログをどれだけの速さで処理できるかを測る。

uv run python routing/bench.py --repeat 200000

generate.py で 6 行 x repeat 件のログを先に書き出し、各ツールを1つずつ起動して、
保管用の出力ファイルにすべての行が届くまでの時間と、そのあいだのメモリ・CPU を記録する。
Loki は使わず、出力はすべてファイルにする（Loki の取り込みの速さが結果に混ざらないようにするため）。
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROUTING = Path(__file__).parent
TOOLS = {
    "fluent-bit": {
        "image": "fluent/fluent-bit:5.2.2",
        "config_mount": (ROUTING / "fluent-bit", "/fluent-bit/etc"),
        "args": ["-c", "/fluent-bit/etc/bench.yaml"],
    },
    "vector": {
        "image": "timberio/vector:0.64.0-debian",
        "config_mount": (ROUTING / "vector", "/etc/vector"),
        "args": [
            "--config=/etc/vector/pipeline.yaml",
            "--config=/etc/vector/sinks-files.yaml",
            "--config=/etc/vector/sinks-bench.yaml",
        ],
    },
}
LINES_PER_SCENARIO_AFTER_DEBUG_DROP = 5


def count_lines(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open("rb") as f:
        return sum(chunk.count(b"\n") for chunk in iter(lambda: f.read(1 << 20), b""))


def stats(container: str) -> tuple[float, float]:
    out = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{json .}}", container],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    data = json.loads(out)
    mem = data["MemUsage"].split("/")[0].strip()
    value, unit = float(mem[:-3]), mem[-3:]
    mib = value * {"KiB": 1 / 1024, "MiB": 1, "GiB": 1024}[unit]
    return mib, float(data["CPUPerc"].rstrip("%"))


def run(tool: str, log_dir: Path, expected: int) -> dict[str, float]:
    spec = TOOLS[tool]
    out_dir = Path(tempfile.mkdtemp(prefix=f"bench-{tool}-"))
    out_dir.chmod(0o777)
    host_conf, container_conf = spec["config_mount"]
    name = f"routing-bench-{tool}"
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    subprocess.run(
        [
            "docker", "run", "--detach", "--name", name,
            "--cpus", "1",
            "-v", f"{host_conf}:{container_conf}:ro",
            "-v", f"{log_dir}:/var/log/app:ro",
            "-v", f"{out_dir}:/out",
            spec["image"], *spec["args"],
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    started = time.monotonic()
    peak_mib, cpu_samples = 0.0, []
    archive = out_dir / "archive.jsonl"
    try:
        while count_lines(archive) < expected:
            mib, cpu = stats(name)
            peak_mib = max(peak_mib, mib)
            cpu_samples.append(cpu)
            if time.monotonic() - started > 600:
                raise TimeoutError(f"{tool}: 600 秒で {count_lines(archive)}/{expected} 行")
        elapsed = time.monotonic() - started
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        shutil.rmtree(out_dir, ignore_errors=True)
    return {
        "seconds": elapsed,
        "lines_per_sec": expected / elapsed,
        "peak_mib": peak_mib,
        "avg_cpu": sum(cpu_samples) / max(len(cpu_samples), 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=200_000)
    args = parser.parse_args()

    log_dir = Path(tempfile.mkdtemp(prefix="bench-log-"))
    subprocess.run(
        [sys.executable, str(ROUTING / "generate.py"), "--out", str(log_dir / "app.log"),
         "--repeat", str(args.repeat)],
        check=True,
    )  # fmt: skip
    expected = args.repeat * LINES_PER_SCENARIO_AFTER_DEBUG_DROP
    size_mib = (log_dir / "app.log").stat().st_size / 1024 / 1024

    print(f"入力: {args.repeat * 6} 行（{size_mib:.0f} MiB）、debug を捨てたあと {expected} 行")
    print("各ツールは CPU 1 コアに制限して実行している\n")
    print("| ツール | かかった時間 (秒) | 1秒あたりの行数 | 最大メモリ (MiB) | 平均 CPU (%) |")
    print("|---|---:|---:|---:|---:|")
    for tool in TOOLS:
        r = run(tool, log_dir, expected)
        print(
            f"| {tool} | {r['seconds']:.1f} | {r['lines_per_sec']:,.0f} | "
            f"{r['peak_mib']:.0f} | {r['avg_cpu']:.0f} |"
        )
    shutil.rmtree(log_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
