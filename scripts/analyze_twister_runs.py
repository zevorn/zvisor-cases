import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("twister_jsons", nargs="+", type=Path)
    args = parser.parse_args()

    by_suite: dict[str, Counter] = defaultdict(Counter)
    totals: Counter = Counter()
    failures: list[tuple[str, str, str, str, str]] = []

    for jp in args.twister_jsons:
        if not jp.is_file():
            continue
        data = json.loads(jp.read_text(encoding="utf-8"))
        for ts in data.get("testsuites", []):
            status = ts.get("status", "")
            if status == "filtered":
                continue
            suite = Path(ts.get("path", "")).name
            plat = ts.get("platform", "").split("/")[-1]
            name = ts.get("name", "")
            reason = ts.get("reason", "")
            by_suite[suite][status] += 1
            totals[status] += 1
            if status in ("failed", "error"):
                failures.append((suite, status, plat, name, reason))

    print("=== Summary by Suite ===")
    for suite, cnt in sorted(by_suite.items()):
        p = cnt["passed"]
        f = cnt["failed"]
        e = cnt["error"]
        s = cnt["skipped"]
        n = cnt["not run"]
        tot = p + f + e + s + n
        rate = (100.0 * p / tot) if tot else 0.0
        print(f"  {suite:14s}: total={tot:4d}  passed={p:4d} ({rate:5.1f}%)  failed={f:3d}  error={e:3d}  not_run={n:2d}  skipped={s:2d}")

    tot_all = sum(totals.values())
    rate_all = (100.0 * totals["passed"] / tot_all) if tot_all else 0.0
    print(f"\nTOTAL: {tot_all}  passed={totals['passed']} ({rate_all:.1f}%)  failed={totals['failed']}  error={totals['error']}  not_run={totals['not run']}  skipped={totals['skipped']}")

    if failures:
        print(f"\n=== Failures & Errors ({len(failures)}) ===")
        for suite, status, plat, name, reason in sorted(failures):
            print(f"  [{suite:10s}][{status:6s}][{plat:7s}] {name:56s} :: {reason}")


if __name__ == "__main__":
    main()
