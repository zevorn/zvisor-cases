import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reports-dir", type=Path, required=True)
    parser.add_argument("--out-md", type=Path, required=True)
    args = parser.parse_args()

    json_paths = sorted(args.reports_dir.rglob("twister.json"))
    by_suite: dict[str, Counter] = defaultdict(Counter)
    dedup: dict[tuple[str, str], tuple[str, str]] = {}

    for jp in json_paths:
        data = json.loads(jp.read_text(encoding="utf-8"))
        for ts in data.get("testsuites", []):
            st = ts.get("status", "")
            if st == "filtered":
                continue
            suite = Path(ts.get("path", "")).name
            plat = ts.get("platform", "").split("/")[-1]
            name = ts.get("name", "")
            dedup[(name, plat)] = (suite, st)

    totals: Counter = Counter()
    for suite, st in dedup.values():
        by_suite[suite][st] += 1
        totals[st] += 1

    lines = [
        "## ZVisor Cases Twister 汇总",
        "",
        "| 测试套 | 总数 | 通过 | 失败 | 编译错误 | 未运行 | 通过率 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for suite, cnt in sorted(by_suite.items()):
        p = cnt["passed"]
        f = cnt["failed"]
        e = cnt["error"]
        nr = cnt["not run"] + cnt["skipped"]
        tot = p + f + e + nr
        rate = (100.0 * p / tot) if tot else 0.0
        lines.append(f"| `{suite}` | {tot} | {p} | {f} | {e} | {nr} | {rate:.1f}% |")

    tot_all = sum(totals.values())
    p_all = totals["passed"]
    f_all = totals["failed"]
    e_all = totals["error"]
    nr_all = totals["not run"] + totals["skipped"]
    rate_all = (100.0 * p_all / tot_all) if tot_all else 0.0
    lines.append(
        f"| **总计** | **{tot_all}** | **{p_all}** | **{f_all}** | **{e_all}** | **{nr_all}** | **{rate_all:.1f}%** |"
    )
    lines.append("")

    with args.out_md.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
