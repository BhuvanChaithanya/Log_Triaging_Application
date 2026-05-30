import json
import time
import sys
from pathlib import Path

import yaml

CONFIG_PATH = Path("config.yaml")


def load_config():
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f)


def main():
    cfg = load_config()["stream"]
    rate = float(cfg.get("rate_per_second", 1.0))
    source = Path(cfg["source_file"])
    output = Path(cfg["output_file"])

    with open(source) as f:
        logs = json.load(f)

    logs.sort(key=lambda x: x["timestamp"])

    output.parent.mkdir(parents=True, exist_ok=True)
    sleep_time = (1.0 / rate) if rate > 0 else 0

    print(f"Streaming {len(logs)} logs → {output}  (rate={rate}/s)")
    print("-" * 60)

    with open(output, "a") as out_f:
        for i, log in enumerate(logs, 1):
            out_f.write(json.dumps(log) + "\n")
            out_f.flush()

            ts = log["timestamp"][11:19]
            print(f"[{ts}] {log['service']:<35} {log['severity']:<8} → {log['error_type']}")

            if sleep_time > 0:
                time.sleep(sleep_time)

    print("-" * 60)
    print(f"Done. Streamed {len(logs)} logs to {output}")


if __name__ == "__main__":
    main()
