"""Read-only time estimates from a Takeform project's local build artifacts."""

import json
from datetime import datetime
from pathlib import Path
from statistics import median


def estimate(project):
    rounds = json.loads((project / "analysis/screening.json").read_text())["rounds"]
    rows = []
    for index, review in enumerate(rounds, 1):
        rev = review["revision"]
        if Path(rev).name != rev or rev in ("..", "."):
            raise ValueError("Invalid build name")
        f = project / "builds" / rev
        scope = review.get("delta")
        row = {"round": index, "mode": "local" if scope else "full"}
        rows.append(row)
        if review.get("protocol") == 3:
            row.update(
                mode=review["mode"],
                verify_s=review["verify_s"],
                samples_s=review["samples_s"],
                frames=review["counts"]["frames"],
                boards=review["counts"]["boards"],
                listen_s=review["counts"]["listen_s"],
            )
            if "submitted" in review:
                row["review_s"] = round(review["submitted"] - review["ready"], 2)
            continue
        try:
            total = json.loads((f / "neutral/manifest.json").read_text())["audio"]
            row.update(groups=len(scope["groups"]) if scope else total, total=total)
            t0 = datetime.strptime(rev[:15], "%Y%m%d-%H%M%S").timestamp()
            t1 = (f / "film.mp4").stat().st_mtime
            t2 = max(
                (f / "neutral/manifest.json").stat().st_mtime,
                (f / "overview/timing.json").stat().st_mtime,
            )
            if t0 <= t1 <= t2:
                row.update(encode_s=round(t1 - t0), verify_s=round(t2 - t1))
            # File time is a wall-clock estimate only. Never sum parallel reviewers.
            if not all(
                "final" in review["roles"].get(k, {}) for k in ("viewer", "director")
            ):
                continue
            times = [
                (f / (k + "-challenge.json")).stat().st_mtime
                for k in ("viewer", "director")
            ]
            if min(times) >= t2:
                row.update(review_s=round(max(times) - t2))
        except (KeyError, OSError, ValueError):
            continue
    by_mode = {}
    for mode in ("full", "local", "first", "edit"):
        samples = [r["review_s"] for r in rows if r["mode"] == mode and "review_s" in r]
        if samples:
            by_mode[mode] = dict(
                count=len(samples), median_s=median(samples), total_s=sum(samples)
            )
    return dict(
        rounds=rows,
        review=by_mode,
        note="旧版按较晚的文件时间估算。新版从抽审材料就绪计至提交。含等待与休眠。",
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    print(
        json.dumps(estimate(parser.parse_args().project), ensure_ascii=False, indent=2)
    )
