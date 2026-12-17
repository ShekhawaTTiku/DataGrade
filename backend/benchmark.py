"""Local-only API scaling check using Kaggle Hourly Energy Consumption v3.

Run from the root with py -3.11 -m backend.benchmark. The input ZIP is
never modified. The 50 MiB fixture repeats complete records for load only.
"""
from __future__ import annotations

import hashlib
import json
import platform
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from zipfile import ZipFile

import pandas as pd

from backend.verify_backend import PROJECT_ROOT, isolated_client

DATA = PROJECT_ROOT / "datasets"
ARCHIVE = DATA / "hourly-energy-consumption-v3.zip"
LIMIT = 50 * 1024 * 1024


def exercise(client, path: Path, scenario: str):
    start = perf_counter()
    with path.open("rb") as source:
        uploaded = client.post("/api/datasets/upload", files={"file": (path.name, source, "text/csv")})
    elapsed = perf_counter() - start
    assert uploaded.status_code == 200, uploaded.status_code
    info = uploaded.json()
    root = "/api/datasets/" + info["dataset_id"]
    context = {"business_domain": "Other", "business_purpose": "Check regional hourly measurements.",
               "date_column": "Datetime", "freshness": "historical"}
    plan = client.post(root+"/blueprint?use_cloud=false", json=context)
    assert plan.status_code == 200
    bp = plan.json()
    assert bp["provider_used"] == "default_fallback"
    start = perf_counter()
    scored = client.post(root+"/score", json={
        "blueprint_id": bp["blueprint_id"], "weights": bp["weights"],
        "rules": bp["suggested_rules"], "questionnaire": context,
    })
    score_time = perf_counter() - start
    assert scored.status_code == 200, scored.status_code
    result = scored.json()
    assert result == client.get(root + "/runs/" + result["run_id"]).json()
    assert result["dimensions"][0]["checked_count"] == info["row_count"] * info["col_count"]
    item = dict(scenario=scenario, bytes=path.stat().st_size, rows=info["row_count"], columns=info["col_count"],
                upload_profile_s=round(elapsed, 3), score_save_s=round(score_time, 3),
                overall=result["overall_score"], scores={d["dimension"]: d["score"] for d in result["dimensions"]},
                duplicate_rows=result["dimensions"][1]["failed_count"])
    print(item, flush=True)
    return item


def main():
    digest = hashlib.sha256(ARCHIVE.read_bytes()).hexdigest()
    if digest != "76636b1d976287a0fb1f0076a1be7767e053944c7080f3b8ad145d494c81bdea":
        raise ValueError("Unexpected archive. Check Kaggle dataset version 3.")
    data = dict(utc=datetime.now(timezone.utc).isoformat(), python=platform.python_version(),
                pandas=pd.__version__, archive_sha256=digest, runs=[])
    with isolated_client() as client, tempfile.TemporaryDirectory(dir=DATA, prefix=".qa-size-") as tmp:
        with ZipFile(ARCHIVE) as source:
            for name in ["PJME_hourly.csv", "pjm_hourly_est.csv"]:
                csv = Path(tmp, name)
                csv.write_bytes(source.read(name))
                data["runs"].append(exercise(client, csv, name))
        block = csv.read_bytes()
        header, body = block.split(b"\n", 1)
        if not body.endswith(b"\n"):
            body += b"\n"
        path = Path(tmp, "limit.csv")
        with path.open("wb") as out:
            out.write(header + b"\n")
            while out.tell() + len(body) < LIMIT:
                out.write(body)
            remainder = body[:LIMIT - out.tell()]
            out.write(remainder[:remainder.rfind(b"\n") + 1])
            out.write(b"\n" * (LIMIT - out.tell()))
        assert path.stat().st_size == LIMIT
        data["runs"].append(exercise(client, path, "50 MiB repeated combined table"))
        with path.open("ab") as out:
            out.write(b"\n")
        with path.open("rb") as f:
            result = client.post("/api/datasets/upload", files={"file": ("oversize.csv", f, "text/csv")})
        assert result.status_code == 413
        data["one_byte_over_http"] = result.status_code
        print("50 MiB plus one byte rejected with HTTP 413.")
    (PROJECT_ROOT/"docs"/"benchmark_results.json").write_text(json.dumps(data, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
