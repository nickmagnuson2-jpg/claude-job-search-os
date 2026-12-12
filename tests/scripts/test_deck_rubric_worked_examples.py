"""The rubric's own worked examples must pass the rule they illustrate.

89.F4 (2026-09-17, open until 2026-11-06): C13's example said "the ratio of ratios is 9.2x",
which is 19.4 / 2.1 -- the unrounded figure the previous sentence rejects. From the printed
values it is 24.6 / 1.3 / 2.1 = 9.0. Computed straight from the printed rates, never from the
displayed 18.9 (Codex 938, claim 6).
"""
import re
from pathlib import Path

RUBRIC = Path(__file__).resolve().parents[2] / "framework" / "deck-rubric.md"


def _text():
    return " ".join(RUBRIC.read_text(encoding="utf-8").split())


def test_c13_ratio_of_ratios_recomputes_from_printed_values():
    t = _text()
    m = re.search(r'"(\d+\.\d)% against (\d+\.\d)%, a [\d.]+x gap, of which a (\d+\.\d)x baseline', t)
    assert m, "C13 subtracting-ratios example not found"
    a, b, base = map(float, m.groups())
    printed = re.search(r"The ratio of ratios is (\d+\.\d)x", t)
    assert printed, "C13 ratio-of-ratios sentence not found"
    assert float(printed.group(1)) == round(a / b / base, 1)


def test_c13_rounding_example_gap_recomputes():
    t = _text()
    m = re.search(r'"\$([\d,]+) per customer per month" against a \$([\d,]+) headline: (\d+) x\s*'
                  r'[\d,]+ = ([\d,]+), a \$(\d+) gap', t)
    assert m, "C13 rounding example not found"
    per, total, n, product, gap = (int(x.replace(",", "")) for x in m.groups())
    assert per * n == product
    assert total - product == gap
