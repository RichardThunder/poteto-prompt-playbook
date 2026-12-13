"""Summarize V4 complete cells without retuning the frozen method."""

import hashlib
import json
from pathlib import Path
from typing import Any


def main() -> None:
    """Write acceptance decisions, explicitly conditional on generator and baseline."""
    root = Path("reports/m6-calibration-v4")
    cells: dict[str, Any] = {}
    for path in sorted(root.glob("*-*-*-*-*.json")):
        cells[path.stem] = json.loads(path.read_text())
    if len(cells) != 144:
        raise ValueError(f"Incomplete grid: {len(cells)}/144")
    rows = []
    for track in ("A", "B"):
        for baseline in (0.65, 0.85):
            for heavy in (False, True):
                for copies in (1, 2, 4):
                    group = [
                        cells[f"{track}-{copies}-{baseline}-{heavy}-{s}"]
                        for s in ("null", "partial", "boundary", "strong")
                    ]
                    coverage = min(c["summary"]["coverage"]["mc95"][0] for c in group)
                    fwer = max(
                        c["summary"]["fwer"]["mc95"][1]
                        for c in group
                        if c["summary"]["fwer"]["denominator"]
                    )
                    strong = group[-1]
                    eligible = [i for i, effect in enumerate(strong["truth"]) if effect > 0.05]
                    power = min(
                        (strong["summary"]["power"][i]["mc95"][0] for i in eligible), default=0
                    )
                    rows.append(
                        dict(
                            track=track,
                            baseline=baseline,
                            heavy=heavy,
                            copies=copies,
                            families=strong["families"],
                            new_families=strong["families"] - (51 if track == "A" else 20),
                            min_coverage_lower=coverage,
                            max_fwer_upper=fwer,
                            eligible_edges=eligible,
                            min_power_lower=power,
                            accepted=coverage >= 0.95 and fwer <= 0.05 and power >= 0.80,
                        )
                    )
    (root / "decisions.json").write_text(json.dumps(rows, indent=2) + "\n")
    lines = [
        "# V4 completed calibration",
        "",
        "All results are synthetic and assumption dependent.",
        "",
        "|Track|Baseline|Pareto resources|Families (new)|Coverage lower|FWER upper|"
        "Min eligible power lower|Accepted|",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"|{r['track']}|{r['baseline']}|{r['heavy']}|{r['families']} ({r['new_families']})|"
            f"{r['min_coverage_lower']:.4f}|{r['max_fwer_upper']:.4f}|"
            f"{r['min_power_lower']:.4f}|{r['accepted']}|"
        )
    lines += [
        "",
        "Eligibility requires actual integrated strong gain >5pp. Deterministic ceiling",
        "and smaller accumulated effects are excluded from the 80% requirement.",
        "Every cell retains every edge's power, including excluded edges. No blanket",
        "recommendation follows from one passing baseline/mechanism. Formal next step:",
        "review all assumptions and per-edge effect requirements before collecting",
        "new independent families or freezing a real inference plan. This does not",
        "authorize a live matrix or establish real gains.",
        "",
    ]
    (root / "README.md").write_text("\n".join(lines))
    files = [
        Path(__file__).with_name(n)
        for n in (
            "calibration_studentized.py",
            "calibration_graph.py",
            "calibration_population.py",
            "calibration.py",
        )
    ] + [Path("datasets/m6") / n for n in ("formal.json", "delegation-formal.json")]
    manifest = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    manifest["note"] = (
        "executed-source.py matches protocol source; final source differs only by "
        "protocol type annotation and defensive ratios initialization before a nonempty loop"
    )
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
