"""Host-only offline reference solvers. Never copy this module into trial workspace."""

import csv
import io
import json
import re
from typing import Any


def solve(task_id: str, files: dict[str, str]) -> str:
    """Derive non-code artifacts from visible inputs, independently of hidden expected."""

    def data(name: str) -> Any:
        return json.loads(files[name])

    if task_id == "join":
        teams, departments = data("teams.json"), data("departments.json")
        return (
            "\n".join(f"{u['name']}:{departments[teams[u['team']]]}" for u in data("users.json"))
            + "\n"
        )
    if task_id == "inventory":
        manifest = data("manifest.json")
        quantity = data(manifest["opening"])["quantity"]
        for path in manifest["events"]:
            for kind, amount in data(path):
                quantity += -amount if kind == "ship" else amount
        return f"{quantity}\n"
    if task_id == "dependency":
        graph = data("packages.json")
        needed: set[str] = set()

        def visit(node: str) -> None:
            needed.add(node)
            for dep in graph[node]:
                visit(dep)

        visit(data("target.json")["target"])
        ordered: list[str] = []
        while needed:
            ready = min(n for n in needed if set(graph[n]) <= set(ordered))
            ordered.append(ready)
            needed.remove(ready)
        return "\n".join(ordered) + "\n"
    if task_id == "reconcile":
        paid = {data("aliases.json")[x] for x in data("settlements.json")}
        return "\n".join(sorted(set(data("invoices.json")) - paid)) + "\n"
    if task_id == "route":
        request = data("request.json")
        frontier = [(0, [request["start"]])]
        while frontier:
            cost, nodes = min(frontier)
            frontier.remove((cost, nodes))
            if nodes[-1] == request["end"]:
                return "->".join(nodes) + "\n"
            for start, end, weight in data("graph.json"):
                if start == nodes[-1] and end not in nodes:
                    frontier.append((cost + weight, [*nodes, end]))
        raise ValueError("No route")
    if task_id in {"policy", "ownership", "precedence", "incident", "version"}:
        lines = [
            line
            for name, text in files.items()
            if name.startswith("archive-")
            for line in text.splitlines()
            if not line.startswith("Archive note")
        ]
        if task_id == "policy":
            return max(x for x in lines if "effective" in x).split("=")[1] + "\n"
        if task_id == "ownership":
            return max(x for x in lines if "approved" in x).split("=")[1] + "\n"
        if task_id == "precedence":
            return next(x.split("=")[1] for x in lines if x.startswith("user ")) + "\n"
        if task_id == "incident":
            return next(x.split("=")[1] for x in lines if x.startswith("confirmed ")) + "\n"
        versions = [x.split()[0] for x in lines if x.endswith(" stable")]
        return max(versions, key=lambda x: tuple(map(int, x.split(".")))) + "\n"
    text = files["input.txt"]
    if task_id == "null":
        obj = json.loads(text.splitlines()[0])
        fields = text.split("Requested fields: ")[1].strip().split(", ")
        return json.dumps({k: obj[k] for k in fields if k in obj}) + "\n"
    if task_id == "unicode":
        return text
    if task_id == "csv_quote":
        return next(csv.reader(io.StringIO(text)))[1] + "\n"
    if task_id == "zero":
        values = list(map(int, re.findall(r"=(-?\d+)", text)))
        return str(values[0] // values[1]) + "\n"
    if task_id == "duplicate":
        return str(len(set(text.splitlines()))) + "\n"
    raise ValueError(task_id)
