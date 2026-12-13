"""
Exact, deterministic analytics over authorised section records (faculty attendance tables).

"Which students have attendance above 80%?" must be answered by filtering the verified rows,
never by asking the language model to compare numbers. Parsing only selects a computation; the
rows themselves are the ones the policy engine already released (the faculty member's own
sections), so analytics can never widen the scope.
"""
import re
from typing import Any, Dict, List, Optional

_NUM = r"(\d+(?:\.\d+)?)\s*(?:%|percent)?"


def parse(query: str) -> Optional[Dict[str, Any]]:
    q = (query or "").lower()
    if not re.search(r"\battend", q):
        return None
    m = re.search(rf"between\s+{_NUM}\s*(?:%|percent)?\s*(?:and|to|-)\s*{_NUM}", q)
    if m:
        a, b = sorted((float(m.group(1)), float(m.group(2))))
        return {"op": "between", "a": a, "b": b, "label": f"between {a:g}% and {b:g}% (inclusive)"}
    pats = [
        (rf"(?:greater than or equal to|at least|>=|no less than|minimum of)\s*{_NUM}", "ge", "at least {}%"),
        (rf"(?:less than or equal to|at most|<=|no more than|maximum of)\s*{_NUM}", "le", "at most {}%"),
        (rf"(?:exactly|equal to|equals|=)\s*{_NUM}", "eq", "exactly {}%"),
        (rf"(?:greater than|more than|above|over|higher than|>)\s*{_NUM}", "gt", "above {}%"),
        (rf"(?:less than|below|under|lower than|<)\s*{_NUM}", "lt", "below {}%"),
        (rf"\b(?:with|has|have|of)\s+{_NUM}\s*(?:attendance)?\b(?!\s*(?:or|and)\s*(?:more|above|less|below))", "eq", "exactly {}%"),
    ]
    for pat, op, label in pats:
        m = re.search(pat, q)
        if m:
            v = float(m.group(1))
            return {"op": op, "a": v, "label": label.format(f"{v:g}")}
    words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
    m = re.search(r"\b(top|bottom|lowest|highest|first|last)\s+(\d+|" + "|".join(words) + r")\b", q)
    if m:
        n = int(m.group(2)) if m.group(2).isdigit() else words[m.group(2)]
        desc = m.group(1) in ("top", "highest", "first")
        return {"op": "rank", "n": n, "desc": desc,
                "label": f"{'top' if desc else 'bottom'} {n} by attendance (ties at the cut-off are all shown)"}
    if re.search(r"\b(highest|maximum|max|best|top)\b", q):
        return {"op": "highest", "label": "highest attendance"}
    if re.search(r"\b(lowest|minimum|min|worst|least)\b", q):
        return {"op": "lowest", "label": "lowest attendance"}
    if re.search(r"\b(average|mean)\b", q):
        return {"op": "average", "label": "average attendance"}
    if re.search(r"\bmissing\b|\bno attendance (record|data)|\bwithout (any )?attendance", q):
        return {"op": "missing", "label": "students with no attendance records"}
    if re.search(r"\bcompar|\bacross (my|all|the|both)|\bwhich (course|section) (has|is)", q):
        return {"op": "compare", "label": "comparison across your assigned courses"}
    return None


def _pct(cell: str) -> float:
    return float(str(cell).rstrip("%"))


def apply(spec: Dict[str, Any], tables: List[Dict[str, Any]]) -> List[str]:
    """tables: [{"course", "tag", "rows": [[id, name, 'a/t', 'p%'], ...], "missing": [[id, name], ...]}]
    Returns markdown lines. Every figure is computed from the rows."""
    out: List[str] = []
    op = spec["op"]
    if op == "compare":
        out += ["| Course | Students with records | Class average | Highest | Lowest | Below 75% |", "|---|---|---|---|---|---|"]
        for t in tables:
            p = [_pct(r[3]) for r in t["rows"]]
            if p:
                out.append(f"| {t['course']} {t['tag']} | {len(p)} | {round(sum(p) / len(p), 1)}% | {max(p):g}% | "
                           f"{min(p):g}% | {sum(1 for x in p if x < 75)} |")
            else:
                out.append(f"| {t['course']} {t['tag']} | 0 | - | - | - | - |")
        return out
    for t in tables:
        rows = t["rows"]
        p = [_pct(r[3]) for r in rows]
        head = f"**{t['course']}** {t['tag']}"
        if op == "missing":
            miss = t.get("missing") or []
            out.append(f"{head}: {len(miss)} of {len(rows) + len(miss)} enrolled students have no attendance records"
                       + ("." if not miss else ":"))
            out += [f"- {m[0]} {m[1]}" for m in miss]
            out.append("")
            continue
        if not rows:
            out += [f"{head}: no attendance records in your section.", ""]
            continue
        if op == "average":
            out += [f"{head}: average attendance {round(sum(p) / len(p), 1)}% across {len(p)} students.", ""]
            continue
        if op == "rank":
            order = sorted(rows, key=lambda r: _pct(r[3]), reverse=spec["desc"])
            cut = _pct(order[min(spec["n"], len(order)) - 1][3])
            sel = [r for r in order if (_pct(r[3]) >= cut if spec["desc"] else _pct(r[3]) <= cut)]
            out.append(f"{head}: {spec['label']}: {len(sel)} students shown (cut-off {cut:g}%):")
            out += ["", "| Register number | Name | Classes attended | Attendance |", "|---|---|---|---|"]
            out += ["| " + " | ".join(map(str, r)) + " |" for r in sel]
            out.append("")
            continue
        if op in ("highest", "lowest"):
            v = max(p) if op == "highest" else min(p)
            sel = [r for r in rows if _pct(r[3]) == v]
        else:
            a, b = spec.get("a"), spec.get("b")
            test = {"gt": lambda x: x > a, "ge": lambda x: x >= a, "lt": lambda x: x < a, "le": lambda x: x <= a,
                    "eq": lambda x: x == a, "between": lambda x: a <= x <= b}[op]
            sel = [r for r in rows if test(_pct(r[3]))]
            v = None
        label = f"attendance {spec['label']}" if v is None else f"the {spec['label']} ({v:g}%)"
        out.append(f"{head}: {len(sel)} of {len(rows)} students with {label}" + (":" if sel else "."))
        if sel:
            out += ["", "| Register number | Name | Classes attended | Attendance |", "|---|---|---|---|"]
            out += ["| " + " | ".join(map(str, r)) + " |" for r in sel]
        out.append("")
    return out
