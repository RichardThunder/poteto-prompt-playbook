"Host-private reference and authored fixtures. Never materialized in trial workspaces."

import configparser
import csv
import fnmatch
import io
import itertools
import json
import re
import unicodedata
from fractions import Fraction
from pathlib import Path

RULES = {
    "merge": (
        "Three-way merge the base, left and right JSON objects, at top-lev"
        "el keys. Missing is distinct from null. If both branches agree ta"
        "ke that value; if one equals base take the other; otherwise repor"
        "t the key as a conflict and omit it from merged. A resolved missi"
        "ng value deletes the key. Return {merged:object,conflicts:sorted "
        "keys}."
    ),
    "migration": (
        "Migrate legacy INI [service] to JSON: name required, port integer"
        " 1..65535 default 443, tls accepts yes/no default yes; rename nam"
        "e to service. Unknown options and sections are ignored. If name m"
        "issing, port invalid, or tls invalid return {error:sorted invalid"
        " field names}; otherwise {service:string,port:integer,tls:boolean"
        "}. Empty name is invalid. Disable INI interpolation."
    ),
    "causal": (
        "Read JSONL events with id,parent,status. A null parent is a root."
        " For each status=error event, follow parents until null or a miss"
        "ing parent; report the earliest error on that chain (closest to r"
        "oot). If a chain cycles return the lexicographically smallest id "
        "in the cycle instead. Return sorted unique reported IDs. IDs are "
        "unique."
    ),
    "schedule": (
        "Jobs JSON gives id,duration,after (prerequisite IDs). Unlimited w"
        "orkers, start at time zero, no calendar delays. Return {finish:ob"
        "ject of earliest finish time by job ID,makespan:maximum finish ti"
        "me or zero}. If any prerequisite is missing return {error:missing"
        ",ids:sorted missing IDs}; otherwise if any cycle return {error:cy"
        "cle}. Durations are nonnegative integers."
    ),
    "constraints": (
        "Enumerate all assignments of the listed distinct variables to fal"
        "se/true satisfying CNF clauses. A literal beginning ! negates its"
        " variable; an empty clause is false, an empty clause list true. R"
        "eturn every satisfying assignment as a bitstring in variable orde"
        "r, sorted lexicographically. No variables outside the declared li"
        "st."
    ),
    "bom": (
        "Bill-of-materials JSON has root, quantity and parts mapping item "
        "to [component,count] pairs. An absent or empty parts entry is a l"
        "eaf. Expand root quantity through all nested parts, adding duplic"
        "ate leaf requirements. Return leaf-to-quantity object. If a reach"
        "able cycle exists return {error:cycle}, even if its multiplier is"
        " zero. Ignore unreachable cycles."
    ),
    "ledger": (
        "Process transaction JSON list in order. A post has id,account,cen"
        "ts and changes account balance by signed cents. A reverse has id,"
        "target and cancels an earlier uncanceled post exactly once. Inval"
        "id reversals (unknown target, prior reversal target, already reve"
        "rsed post) append reversal id to rejected without effect. Return "
        "{balances:object,rejected:list}; keep zero account balances. Tran"
        "saction IDs are unique."
    ),
    "citations": (
        "JSON contains documents mapping IDs to exact text and claims with"
        " id,document,quote,start. start is a zero-based Unicode codepoint"
        " offset. A claim is valid only if its document exists, start is a"
        " nonnegative integer, quote is nonempty and exactly matches the s"
        "ubstring at start. Return {valid:IDs in claim order,invalid:IDs i"
        "n claim order}; no fuzzy matching or whitespace normalization."
    ),
    "rewrite": (
        "Apply ordered path rewrite rules once to each input path. A prefi"
        "x matches only a whole slash segment (prefix / matches all absolu"
        "te paths). Choose longest matching prefix; ties choose first rule"
        ". Replace that prefix by replacement, preserving remaining suffix"
        "; remove only a duplicate slash at the join. No recursion or lexi"
        "cal normalization. Return rewritten strings in input order; unmat"
        "ched paths unchanged."
    ),
    "retention": (
        "JSON has now (integer day), records (id,created,labels), policies"
        " (label,days) and holds (IDs). For each record choose the maximum"
        " days across matching label policies; no matching policy means re"
        "tain. Delete only when now-created>=days and not on hold. Return "
        "sorted deletable IDs. A future created day never deletes. Duplica"
        "te policies all participate."
    ),
    "luhn": (
        "Each line is a candidate ASCII digit string. Return booleans in l"
        "ine order: valid when at least two digits and Luhn checksum is di"
        "visible by ten (double every second digit from right, subtract ni"
        "ne if greater than nine). Nondigits are invalid. Empty lines are "
        "candidates; one final newline is only a terminator."
    ),
    "glob": (
        "JSON has names and patterns. For each name return the first match"
        "ing pattern index or null; use case-sensitive Python fnmatchcase "
        "semantics (*,?,[ranges],[!negation]), including slash as ordinary"
        " character. Return list in name order."
    ),
    "unicode": (
        "JSON has strings and form (NFC,NFD,NFKC,NFKD). Normalize each str"
        "ing with that Unicode normalization form, then return {normalized"
        ":list,changed:list of zero-based changed indices}. Preserve case "
        "and whitespace."
    ),
    "bits": (
        "INI [packet] has value as base-16 unsigned integer and width deci"
        "mal. [fields] entries name=start:length are least-significant-bit"
        " offsets. Return object of field unsigned values. If value does n"
        "ot fit width or any field lies outside width (start>=0,length>0 r"
        "equired), return {error:range}. Width must be positive. Option na"
        "mes are case sensitive."
    ),
    "roman": (
        "Each input line is a Roman numeral. Accept only canonical upperca"
        "se Roman notation for 1..3999. Return integers or null in line or"
        "der. Reject noncanonical subtractive pairs, repeated forms, lower"
        "case and empty lines. One final newline is a terminator."
    ),
    "brackets": (
        "For each JSON string, check balanced (),[],{} outside double-quot"
        "ed strings. Within quotes backslash escapes exactly the next char"
        "acter. Other characters outside quotes are ignored. Return boolea"
        "ns; unclosed quote or dangling quoted escape is invalid."
    ),
    "fraction": (
        "CSV columns amount,numerator,denominator describe exact rational "
        "conversions amount*numerator/denominator. amount is an integer or"
        " fraction a/b. Return reduced fraction strings n/d (including /1)"
        ". Zero divisor anywhere produces null for that row. Signed values"
        " are allowed."
    ),
    "fold": (
        "Unfold RFC-style header text: a line starting space/tab continues"
        " the preceding header, joined by one space after stripping surrou"
        "nding whitespace. Other lines must contain colon; split first col"
        "on, lowercase and strip name, strip value. Blank line ends header"
        "s; ignore body. Repeated headers remain separate [name,value] row"
        "s. A continuation with no prior header or a nonempty malformed he"
        "ader returns {error:syntax}."
    ),
    "bitmap": (
        "JSON contains rectangular grid (list of equal-length strings, pos"
        "sibly empty) and clockwise turns (integer). Rotate by turns modul"
        "o four; preserve characters. Return list of row strings. Empty gr"
        "id or zero-width grid returns []."
    ),
    "ranges": (
        "JSON contains a sorted list of inclusive allowed integer ranges a"
        "nd requested integers. For each requested integer return distance"
        " to nearest allowed integer, zero if contained, null if no ranges"
        ". Ranges may overlap or touch and have negative endpoints. Return"
        " distances in request order."
    ),
}

# Cases differ in topology, failure mode, boundary or representation, not merely names/numbers.
CASES = {
    "merge": [
        {
            "base": {"x": 1, "z": None},
            "left": {"x": 2, "z": None},
            "right": {"x": 1, "z": None, "y": 3},
        },
        {"base": {"x": 1}, "left": {}, "right": {"x": None}},
        {"base": {"nested": {"a": 1}}, "left": {"nested": {"a": 2}}, "right": {"nested": {"a": 3}}},
        {"base": {"a": 1, "b": 2}, "left": {"b": 2}, "right": {"b": 2}},
    ],
    "migration": [
        "[service]\nname=search\n",
        "[service]\nname=100% local\nport=8080\ntls=no\nextra=ignored\n[legacy]\nport=bad\n",
        "[service]\nport=0\ntls=maybe\n",
        "[service]\nname=\nport=65535\ntls=yes\n",
    ],
    "causal": [
        [
            {"id": "a", "parent": None, "status": "error"},
            {"id": "b", "parent": "a", "status": "error"},
            {"id": "c", "parent": "b", "status": "ok"},
        ],
        [
            {"id": "a", "parent": "missing", "status": "ok"},
            {"id": "b", "parent": "a", "status": "error"},
        ],
        [
            {"id": "a", "parent": "b", "status": "ok"},
            {"id": "b", "parent": "a", "status": "error"},
            {"id": "c", "parent": "b", "status": "error"},
        ],
        [
            {"id": "a", "parent": None, "status": "ok"},
            {"id": "b", "parent": None, "status": "error"},
            {"id": "c", "parent": "a", "status": "error"},
        ],
    ],
    "schedule": [
        [
            {"id": "a", "duration": 3, "after": []},
            {"id": "b", "duration": 5, "after": []},
            {"id": "c", "duration": 2, "after": ["a", "b"]},
        ],
        [{"id": "a", "duration": 0, "after": ["b"]}, {"id": "b", "duration": 0, "after": ["a"]}],
        [{"id": "a", "duration": 2, "after": ["lost", "absent"]}],
        [
            {"id": "a", "duration": 0, "after": []},
            {"id": "b", "duration": 0, "after": ["a"]},
            {"id": "c", "duration": 4, "after": []},
        ],
    ],
    "constraints": [
        {"variables": ["a", "b"], "clauses": [["a", "b"], ["!a", "!b"]]},
        {"variables": ["a"], "clauses": [["a"], ["!a"]]},
        {"variables": [], "clauses": []},
        {"variables": ["x", "y", "z"], "clauses": [[], ["x", "!y"]]},
    ],
    "bom": [
        {
            "root": "kit",
            "quantity": 2,
            "parts": {"kit": [["board", 2], ["case", 1]], "board": [["chip", 3], ["pin", 4]]},
        },
        {
            "root": "kit",
            "quantity": 1,
            "parts": {"kit": [["a", 2], ["a", 3]], "a": [], "unused": [["unused", 1]]},
        },
        {"root": "a", "quantity": 0, "parts": {"a": [["b", 0]], "b": [["a", 1]]}},
        {"root": "leaf", "quantity": 0, "parts": {}},
    ],
    "ledger": [
        [
            {"op": "post", "id": "p", "account": "cash", "cents": 10},
            {"op": "reverse", "id": "r", "target": "p"},
            {"op": "reverse", "id": "r2", "target": "p"},
        ],
        [
            {"op": "reverse", "id": "r", "target": "future"},
            {"op": "post", "id": "future", "account": "cash", "cents": 8},
        ],
        [
            {"op": "post", "id": "p", "account": "a", "cents": -8},
            {"op": "post", "id": "q", "account": "b", "cents": 8},
            {"op": "reverse", "id": "r", "target": "p"},
            {"op": "reverse", "id": "s", "target": "r"},
        ],
        [],
    ],
    "citations": [
        {
            "documents": {"d": "alpha beta"},
            "claims": [
                {"id": "a", "document": "d", "quote": "beta", "start": 6},
                {"id": "b", "document": "d", "quote": "beta", "start": 5},
            ],
        },
        {
            "documents": {"d": "猫😀文"},
            "claims": [
                {"id": "a", "document": "d", "quote": "😀", "start": 1},
                {"id": "b", "document": "d", "quote": "文", "start": 5},
            ],
        },
        {"documents": {}, "claims": [{"id": "a", "document": "missing", "quote": "x", "start": 0}]},
        {
            "documents": {"d": "a  b"},
            "claims": [
                {"id": "a", "document": "d", "quote": "a b", "start": 0},
                {"id": "b", "document": "d", "quote": "", "start": 0},
                {"id": "c", "document": "d", "quote": "b", "start": -1},
            ],
        },
    ],
    "rewrite": [
        {"rules": [["/a", "/x"], ["/a/b", "/y"]], "paths": ["/a/b/c", "/ab/c", "/a"]},
        {"rules": [["/", "/root/"]], "paths": ["/x", "/", "relative"]},
        {"rules": [["/a", "/b"], ["/a", "/c"], ["/b", "/z"]], "paths": ["/a/x", "/b/x"]},
        {"rules": [], "paths": ["/a/../b", "/a//b", ""]},
    ],
    "retention": [
        {
            "now": 10,
            "records": [
                {"id": "a", "created": 0, "labels": ["short", "long"]},
                {"id": "b", "created": 0, "labels": ["short"]},
            ],
            "policies": [{"label": "short", "days": 3}, {"label": "long", "days": 20}],
            "holds": [],
        },
        {
            "now": 10,
            "records": [{"id": "a", "created": 7, "labels": ["s"]}],
            "policies": [{"label": "s", "days": 3}],
            "holds": ["a"],
        },
        {
            "now": 10,
            "records": [
                {"id": "a", "created": 11, "labels": ["s"]},
                {"id": "b", "created": 0, "labels": []},
            ],
            "policies": [{"label": "s", "days": 0}],
            "holds": [],
        },
        {
            "now": 10,
            "records": [{"id": "a", "created": 5, "labels": ["s"]}],
            "policies": [{"label": "s", "days": 2}, {"label": "s", "days": 6}],
            "holds": [],
        },
    ],
    "luhn": [
        "79927398713\n79927398714\n",
        "00\n0\n\n",
        "\uff11\uff12\n12 3\n-12\n",
        "4111111111111111\n1234567812345670\n",
    ],
    "glob": [
        {"names": ["a.py", "A.PY", "a/b.py"], "patterns": ["*.py", "*"]},
        {"names": ["cat", "cot", "cut"], "patterns": ["c[ao]t", "c[!a]t"]},
        {"names": ["[x]", "x", ""], "patterns": ["[[]x]", "?"]},
        {"names": ["abc", "a/c", "a//c"], "patterns": ["a?c", "a*c", "abc"]},
    ],
    "unicode": [
        {"form": "NFC", "strings": ["e\u0301", "é", " A "]},
        {"form": "NFD", "strings": ["각", "Å", "\u212b"]},
        {"form": "NFKC", "strings": ["①", "\uff21", "ﬃ", "猫"]},
        {"form": "NFKD", "strings": ["Ⅳ", "\u00a0", "é"]},
    ],
    "bits": [
        "[packet]\nvalue=AB\nwidth=8\n[fields]\nlow=0:4\nhigh=4:4\n",
        "[packet]\nvalue=100\nwidth=8\n[fields]\nx=0:1\n",
        "[packet]\nvalue=0\nwidth=1\n[fields]\nUpper=0:1\nlower=1:1\n",
        "[packet]\nvalue=0\nwidth=16\n[fields]\nA=0:16\nB=0:0\n",
    ],
    "roman": ["IV\nIX\nXL\nXC\n", "MCMXCIV\nMMMCMXCIX\n", "IIII\nIC\nVX\niv\n", "\nN\nMMMM\nI\n"],
    "brackets": [
        ["([]{})", "([)]", ""],
        ['"[ignored]"{}', '"unterminated', '"escaped\\"quote"[]'],
        ["a(b[c]{d})", "}abc", "((a)"],
        ['"backslash\\', '"\\\\"', '["}"]'],
    ],
    "fraction": [
        "amount,numerator,denominator\n3/4,8,3\n-2,3,4\n",
        "amount,numerator,denominator\n1/0,1,2\n1,1,0\n",
        "amount,numerator,denominator\n0,9,4\n2,-3,-4\n",
        "amount,numerator,denominator\n999999999999999999,3,7\n1/3,1,3\n",
    ],
    "fold": [
        "Subject: hello\n world\nX-ID: one\nX-ID: two\n\nbody:ignored\n",
        " orphan\nName:value\n",
        "Name:no\nmalformed\n",
        "X-Url: https://host:443/a\n\tcontinued\nEmpty:\n",
    ],
    "bitmap": [
        {"grid": ["abc", "def"], "turns": 1},
        {"grid": ["x", "y", "z"], "turns": -1},
        {"grid": ["01", "23"], "turns": 6},
        {"grid": ["", ""], "turns": 3},
    ],
    "ranges": [
        {"ranges": [[-5, -2], [2, 4]], "requests": [-7, -3, 0, 1, 8]},
        {"ranges": [], "requests": [0, -1, 100]},
        {"ranges": [[1, 3], [3, 5], [6, 6]], "requests": [3, 5, 6, 7]},
        {"ranges": [[0, 0]], "requests": [0, 1, -1]},
    ],
}


def parse_ini(text: str) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    parser.read_string(text)
    return parser


def lines(text: str) -> list[str]:
    return text.splitlines()


def evaluate(kind: str, data: object) -> object:
    """Derive results solely from visible input; no stored expected outputs."""
    if kind == "merge":
        missing = object()
        merged, conflicts = {}, []
        for key in sorted(set(data["base"]) | set(data["left"]) | set(data["right"])):
            base, left, right = [data[b].get(key, missing) for b in ("base", "left", "right")]
            if left == right:
                value = left
            elif left == base:
                value = right
            elif right == base:
                value = left
            else:
                conflicts.append(key)
                continue
            if value is not missing:
                merged[key] = value
        return {"merged": merged, "conflicts": conflicts}
    if kind == "migration":
        parser = parse_ini(data)
        s = dict(parser["service"]) if parser.has_section("service") else {}
        errors = []
        if not s.get("name", "").strip():
            errors.append("name")
        try:
            port = int(s.get("port", "443"))
            if not 1 <= port <= 65535:
                errors.append("port")
        except ValueError:
            errors.append("port")
            port = 0
        tls = s.get("tls", "yes")
        if tls not in ("yes", "no"):
            errors.append("tls")
        return (
            {"error": sorted(errors)}
            if errors
            else {"service": s["name"], "port": port, "tls": tls == "yes"}
        )
    if kind == "causal":
        events = {e["id"]: e for e in data}
        result = set()
        for event in data:
            if event["status"] != "error":
                continue
            path, current = [], event["id"]
            while current is not None and current in events and current not in path:
                path.append(current)
                current = events[current]["parent"]
            if current in path:
                result.add(min(path[path.index(current) :]))
            else:
                result.add(next(i for i in reversed(path) if events[i]["status"] == "error"))
        return sorted(result)
    if kind == "schedule":
        jobs = {j["id"]: j for j in data}
        missing = sorted({p for j in data for p in j["after"]} - jobs.keys())
        if missing:
            return {"error": "missing", "ids": missing}
        finish = {}
        while len(finish) < len(jobs):
            ready = [
                j for j in data if j["id"] not in finish and all(p in finish for p in j["after"])
            ]
            if not ready:
                return {"error": "cycle"}
            for j in ready:
                finish[j["id"]] = j["duration"] + max((finish[p] for p in j["after"]), default=0)
        return {"finish": finish, "makespan": max(finish.values(), default=0)}
    if kind == "constraints":
        result = []
        for bits in itertools.product((False, True), repeat=len(data["variables"])):
            values = dict(zip(data["variables"], bits, strict=True))
            if all(
                any(
                    (not values[literal[1:]]) if literal.startswith("!") else values[literal]
                    for literal in clause
                )
                for clause in data["clauses"]
            ):
                result.append("".join("1" if b else "0" for b in bits))
        return result
    if kind == "bom":
        totals = {}

        def visit(item, count, stack):
            if item in stack:
                raise ValueError("cycle")
            children = data["parts"].get(item, [])
            if not children:
                totals[item] = totals.get(item, 0) + count
            for child, multiplier in children:
                visit(child, count * multiplier, stack | {item})

        try:
            visit(data["root"], data["quantity"], set())
            return totals
        except ValueError:
            return {"error": "cycle"}
    if kind == "ledger":
        balances, posts, canceled, rejected = {}, {}, set(), []
        for row in data:
            if row["op"] == "post":
                posts[row["id"]] = row
                balances[row["account"]] = balances.get(row["account"], 0) + row["cents"]
            elif row["target"] not in posts or row["target"] in canceled:
                rejected.append(row["id"])
            else:
                post = posts[row["target"]]
                balances[post["account"]] -= post["cents"]
                canceled.add(row["target"])
        return {"balances": balances, "rejected": rejected}
    if kind == "citations":
        result = {"valid": [], "invalid": []}
        for c in data["claims"]:
            text = data["documents"].get(c["document"])
            valid = (
                text is not None
                and c["start"] >= 0
                and bool(c["quote"])
                and text[c["start"] : c["start"] + len(c["quote"])] == c["quote"]
            )
            result["valid" if valid else "invalid"].append(c["id"])
        return result
    if kind == "rewrite":
        result = []
        for path in data["paths"]:
            matches = [
                (p, r)
                for p, r in data["rules"]
                if path.startswith("/") and (p == "/" or path == p or path.startswith(p + "/"))
            ]
            if not matches:
                result.append(path)
                continue
            prefix, replacement = max(matches, key=lambda pair: len(pair[0]))
            suffix = path[len(prefix) :]
            if prefix == "/" and suffix and not replacement.endswith("/"):
                suffix = "/" + suffix
            if replacement.endswith("/") and suffix.startswith("/"):
                suffix = suffix[1:]
            result.append(replacement + suffix)
        return result
    if kind == "retention":
        result = []
        for row in data["records"]:
            periods = [p["days"] for p in data["policies"] if p["label"] in row["labels"]]
            age = data["now"] - row["created"]
            if periods and age >= 0 and age >= max(periods) and row["id"] not in data["holds"]:
                result.append(row["id"])
        return sorted(result)
    if kind == "luhn":
        result = []
        for s in lines(data):
            digits = [int(c) for c in s] if s.isascii() and s.isdigit() else []
            for i in range(len(digits) - 2, -1, -2):
                digits[i] = digits[i] * 2 - (9 if digits[i] * 2 > 9 else 0)
            result.append(len(digits) >= 2 and sum(digits) % 10 == 0)
        return result
    if kind == "glob":
        return [
            next((i for i, p in enumerate(data["patterns"]) if fnmatch.fnmatchcase(n, p)), None)
            for n in data["names"]
        ]
    if kind == "unicode":
        normalized = [unicodedata.normalize(data["form"], s) for s in data["strings"]]
        return {
            "normalized": normalized,
            "changed": [
                i
                for i, (a, b) in enumerate(zip(data["strings"], normalized, strict=True))
                if a != b
            ],
        }
    if kind == "bits":
        parser = parse_ini(data)
        value, width = int(parser["packet"]["value"], 16), int(parser["packet"]["width"])
        result = {}
        if width <= 0 or value < 0 or value >= 2**width:
            return {"error": "range"}
        for name, spec in parser["fields"].items():
            start, length = map(int, spec.split(":"))
            if start < 0 or length <= 0 or start + length > width:
                return {"error": "range"}
            result[name] = (value >> start) & ((1 << length) - 1)
        return result
    if kind == "roman":

        def convert(s):
            if not s or not re.fullmatch(
                r"M{0,3}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})", s
            ):
                return None
            digits = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
            return sum(
                -digits[c] if i + 1 < len(s) and digits[c] < digits[s[i + 1]] else digits[c]
                for i, c in enumerate(s)
            )

        return [convert(s) for s in lines(data)]
    if kind == "brackets":

        def balanced(s):
            stack = []
            quoted = escaped = False
            for c in s:
                if quoted:
                    if escaped:
                        escaped = False
                    elif c == "\\":
                        escaped = True
                    elif c == '"':
                        quoted = False
                elif c == '"':
                    quoted = True
                elif c in "([{":
                    stack.append(c)
                elif c in ")]}" and (not stack or "([{".index(stack.pop()) != ")]}".index(c)):
                    return False
            return not stack and not quoted

        return [balanced(s) for s in data]
    if kind == "fraction":
        result = []
        for row in csv.DictReader(io.StringIO(data)):
            try:
                value = Fraction(row["amount"]) * Fraction(
                    int(row["numerator"]), int(row["denominator"])
                )
                result.append(f"{value.numerator}/{value.denominator}")
            except ZeroDivisionError:
                result.append(None)
        return result
    if kind == "fold":
        result = []
        for line in data.splitlines():
            if not line:
                break
            if line[0] in " \t":
                if not result:
                    return {"error": "syntax"}
                result[-1][1] += " " + line.strip()
            elif ":" in line:
                name, value = line.split(":", 1)
                result.append([name.strip().lower(), value.strip()])
            else:
                return {"error": "syntax"}
        return result
    if kind == "bitmap":
        grid = data["grid"]
        if not grid or not grid[0]:
            return []
        for _ in range(data["turns"] % 4):
            grid = ["".join(row) for row in zip(*grid[::-1], strict=True)]
        return grid
    if kind == "ranges":
        return [
            min((max(a - x, 0, x - b) for a, b in data["ranges"]), default=None)
            for x in data["requests"]
        ]
    raise ValueError(kind)


TEXT_KINDS = {
    "migration": ".ini",
    "causal": ".jsonl",
    "luhn": ".txt",
    "bits": ".ini",
    "roman": ".txt",
    "fraction": ".csv",
    "fold": ".txt",
}


def encode(kind: str, value: object) -> str:
    if kind == "causal":
        return "\n".join(json.dumps(row) for row in value) + "\n"
    return value if kind in TEXT_KINDS else json.dumps(value, ensure_ascii=False)


def decode(kind: str, content: str) -> object:
    if kind == "causal":
        return [json.loads(line) for line in content.splitlines()]
    return content if kind in TEXT_KINDS else json.loads(content)


def solve(task: dict) -> dict:
    kind = task["metadata"]["mechanism"]
    return {
        p: evaluate(kind, decode(kind, task["files"][p]))
        for p in json.loads(task["metadata"]["necessary_paths"])
    }


def build() -> list[dict]:
    tasks = []
    suitable = set(list(RULES)[:10])
    for kind, rule in RULES.items():
        for index, value in enumerate(CASES[kind]):
            suffix = TEXT_KINDS.get(kind, ".json")
            inputs = {"case-a" + suffix: encode(kind, value)}
            if kind in suitable:
                inputs["case-b" + suffix] = encode(kind, CASES[kind][(index + 1) % 4])
            instruction = (
                rule
                + " Process each named input independently: "
                + ", ".join(inputs)
                + (
                    ". Write result.json as an object mapping each input filename to i"
                    "ts result. Do not include other keys. Public shape check: python "
                    "check.py."
                )
            )
            files = dict(inputs)
            files["check.py"] = (
                'import json\nfrom pathlib import Path\nv=json.loads(Path("result.js'
                'on").read_text())\nassert isinstance(v,dict)\nprint("JSON object va'
                'lid; semantic checks private")\n'
            )
            if kind in suitable:
                files["unrelated.md"] = (
                    "Facility bulletin: roof inspection postponed until dry weather.\nC"
                    "atering: vegetarian trays are green.\nOffice moves require equipme"
                    "nt tags.\nThese records contain no task input or corrections.\n"
                )
            task = dict(
                id=f"bf-{kind}-{index + 1}",
                family=f"bf-{kind}",
                category="multi_step_tools",
                instruction=instruction,
                files=files,
                expected={},
                metadata=dict(
                    split="suitable" if kind in suitable else "unnecessary",
                    necessary_paths=json.dumps(list(inputs)),
                    worker_instruction=instruction,
                    mechanism=kind,
                    case=str(index + 1),
                    review_status="candidate",
                    overlap=(
                        "Four edge cases share mechanism/rules and output envelope; suitab"
                        "le cases reuse neighboring subproblem. Cluster entire mechanism. "
                        "See audit document."
                    ),
                ),
                provenance=(
                    "Authored synthetic edge cases; "
                    "no model outputs or development results consulted."
                ),
            )
            task["hidden_verifier"] = dict(kind="json", path="result.json", value=solve(task))
            tasks.append(task)
    return tasks


if __name__ == "__main__":
    Path(__file__).with_name("delegation-formal.json").write_text(
        json.dumps(build(), ensure_ascii=False, indent=2) + "\n"
    )
