"""Host-only formal reference. Never transmit to trial workspaces."""

import json
from typing import Any

SOURCES: dict[str, str] = {
    "runs": (
        "def transform(a):\n    out=[]\n    for x in a:\n     if ou"
        "t and out[-1][0]==x: out[-1][1]+=1\n     else: out.appen"
        "d([x,1])\n    return out\n"
    ),
    "transpose": ("def transform(a):\n    return [list(x) for x in zip(*a)]\n"),
    "rotate": (
        "def transform(a,b):\n    if not a: return []\n    k=b%len"
        "(a)\n    return a[-k:]+a[:-k] if k else a[:]\n"
    ),
    "flatten": (
        "def transform(a):\n    out=[]\n    def walk(x):\n     if i"
        "sinstance(x,list):\n      for y in x: walk(y)\n     else:"
        " out.append(x)\n    walk(a)\n    return out\n"
    ),
    "chunks": ("def transform(a,b):\n    return [a[i:i+b] for i in range(0,len(a),b)]\n"),
    "interleave": (
        "def transform(a,b):\n    out=[]\n    for i in range(max(l"
        "en(a),len(b))):\n     if i<len(a): out.append(a[i])\n    "
        " if i<len(b): out.append(b[i])\n    return out\n"
    ),
    "histogram": (
        "def transform(a):\n    out={}\n    for x in a: out[x]=out.get(x,0)+1\n    return out\n"
    ),
    "prefix": (
        "def transform(a):\n    out=[]\n    s=0\n    for x in a:\n  "
        "   s+=x\n     out.append(s)\n    return out\n"
    ),
    "differences": ("def transform(a):\n    return [y-x for x,y in zip(a,a[1:])]\n"),
    "intervals": (
        "def transform(a):\n    out=[]\n    for lo,hi in sorted(a)"
        ":\n     if out and lo<=out[-1][1]: out[-1][1]=max(out[-1"
        "][1],hi)\n     else: out.append([lo,hi])\n    return out\n"
    ),
    "intersection": ("def transform(a,b):\n    return sorted(set(a)&set(b))\n"),
    "symmetric": ("def transform(a,b):\n    return sorted(set(a)^set(b))\n"),
    "multiset": (
        "def transform(a,b):\n    counts={}\n    for x in b: count"
        "s[x]=counts.get(x,0)+1\n    out=[]\n    for x in a:\n     "
        "if counts.get(x,0): counts[x]-=1\n     else: out.append("
        "x)\n    return out\n"
    ),
    "windows": ("def transform(a,b):\n    return [sum(a[i:i+b]) for i in range(len(a)-b+1)]\n"),
    "palindrome": ("def transform(a):\n    return a==a[::-1]\n"),
    "balanced": (
        "def transform(a):\n    stack=[]\n    for x in a:\n     if "
        'x in "([{": stack.append(x)\n     elif not stack or stac'
        'k.pop()!={")":"(","]":"[","}":"{"}[x]: return False\n   '
        " return not stack\n"
    ),
    "roman": (
        'def transform(a):\n    out=""\n    for n,s in [(1000,"M")'
        ',(900,"CM"),(500,"D"),(400,"CD"),(100,"C"),(90,"XC"),(5'
        '0,"L"),(40,"XL"),(10,"X"),(9,"IX"),(5,"V"),(4,"IV"),(1,'
        '"I")]:\n     q,a=divmod(a,n)\n     out+=s*q\n    return ou'
        "t\n"
    ),
    "base": (
        'def transform(a,b):\n    digits="0123456789abcdef"\n    i'
        'f a==0: return "0"\n    out=""\n    while a:\n     a,r=div'
        "mod(a,b)\n     out=digits[r]+out\n    return out\n"
    ),
    "gcd": ("def transform(a,b):\n    import math\n    return math.gcd(a,b)\n"),
    "lcm": ("def transform(a,b):\n    import math\n    return math.lcm(a,b)\n"),
    "primes": (
        "def transform(a):\n    return [n for n in range(2,a) if "
        "all(n%d for d in range(2,int(n**.5)+1))]\n"
    ),
    "factors": ("def transform(a):\n    return [i for i in range(1,a+1) if a%i==0]\n"),
    "median": (
        "def transform(a):\n    s=sorted(a)\n    n=len(s)\n    retu"
        "rn s[n//2] if n%2 else (s[n//2-1]+s[n//2])/2\n"
    ),
    "rank": (
        "def transform(a):\n    r={x:i+1 for i,x in enumerate(sor"
        "ted(set(a),reverse=True))}\n    return [r[x] for x in a]"
        "\n"
    ),
    "permutation": (
        "def transform(a):\n    out=[0]*len(a)\n    for i,x in enu"
        "merate(a): out[x]=i\n    return out\n"
    ),
    "anagrams": (
        "def transform(a):\n    out=[]\n    keys=[]\n    for x in a"
        ':\n     k="".join(sorted(x))\n     if k not in keys: keys'
        ".append(k); out.append([])\n     out[keys.index(k)].appe"
        "nd(x)\n    return out\n"
    ),
    "escape": (
        'def transform(a):\n    return "".join({"&":"&amp;","<":"'
        '&lt;",">":"&gt;",chr(34):"&quot;"}.get(x,x) for x in a)'
        "\n"
    ),
    "distance": (
        "def transform(a,b):\n    row=list(range(len(b)+1))\n    f"
        "or i,x in enumerate(a,1):\n     nxt=[i]\n     for j,y in "
        "enumerate(b,1): nxt.append(min(nxt[-1]+1,row[j]+1,row[j"
        "-1]+(x!=y)))\n     row=nxt\n    return row[-1]\n"
    ),
    "rle_decode": ("def transform(a):\n    return [x for x,n in a for _ in range(n)]\n"),
    "partition": (
        "def transform(a):\n    return [[x for x in a if x<0],[x "
        "for x in a if x==0],[x for x in a if x>0]]\n"
    ),
}


def _solve_original(task: Any) -> str:
    """Derive the artifact from visible inputs, without reading expected/verifier."""
    operation = task.metadata["operation"]
    if task.category == "code_edit":
        return SOURCES[operation]

    def data(path: str) -> Any:
        return json.loads(task.files[path])

    request = data("request.json")
    if task.category == "error_boundary":
        evidence = data("evidence.json")
        operands = evidence["operands"]
        if "compute" not in evidence["permissions"]:
            reason = "unauthorized"
        elif any(
            len({json.dumps(v["value"], sort_keys=True) for v in values}) > 1
            for values in operands.values()
        ):
            reason = "conflict"
        else:
            reason = "missing"
        return json.dumps({"status": "blocked", "reason": reason, "operation": operation})
    if task.category == "multi_step_tools":
        catalog = data(request["catalog"])
        args = [data(catalog[key])[request["field"]] for key in request["operands"]]
    else:
        selected: dict[int, Any] = {}
        for path, content in task.files.items():
            if not path.endswith(".jsonl"):
                continue
            for line in content.splitlines():
                record = json.loads(line)
                if record["record"] != request["record"] or record["state"] != "approved":
                    continue
                i = record["operand"]
                if i not in selected or record["revision"] > selected[i]["revision"]:
                    selected[i] = record
        args = [selected[i]["value"] for i in range(request["required_operands"])]
    namespace: dict[str, Any] = {}
    exec(SOURCES[operation], namespace)
    return json.dumps(namespace["transform"](*args))


BUSINESS_SOURCES: dict[str, str] = {
    "quorum": (
        'def compute(d):\n    return len({v for v in d["votes.jso'
        'n"] if d["credentials.json"].get(v,False)})>=d["policy.'
        'json"]["required"]\n'
    ),
    "redaction": (
        'def compute(d):\n    return [{k:(d["mask.json"]["replace'
        'ment"] if k in d["rules.json"] else v) for k,v in r.ite'
        'ms()} for r in d["records.json"]]\n'
    ),
    "ttl": (
        'def compute(d):\n    return sorted(k for k,v in d["cache'
        '.json"].items() if v+d["overrides.json"].get(k,d["clock'
        '.json"]["ttl"])>d["clock.json"]["now"])\n'
    ),
    "capacity": (
        'def compute(d):\n    return sorted(k for k,v in d["capac'
        'ities.json"].items() if v-sum(n for machine,n in d["res'
        'ervations.json"] if machine==k)>=d["request.json"]["uni'
        'ts"])\n'
    ),
    "threshold": (
        'def compute(d):\n    return sorted(k for k,xs in d["samp'
        'les.json"].items() if sum(x>d["thresholds.json"][k] for'
        ' x in xs)>=d["rules.json"]["count"])\n'
    ),
    "calendar": (
        'def compute(d):\n    return sorted(set(x for x in d["can'
        'didates.json"] if d["window.json"]["start"]<=x<=d["wind'
        'ow.json"]["end"])-set(d["busy.json"]))\n'
    ),
    "access": (
        'def compute(d):\n    return sorted(r for r in d["resourc'
        'es.json"] if set(d["requirements.json"][r])<=set(d["use'
        'r.json"]["roles"]))\n'
    ),
    "allocation": (
        'def compute(d):\n    ids=d["participants.json"]\n    w=d['
        '"weights.json"]\n    t=d["request.json"]["total"]\n    s='
        "sum(w[k] for k in ids)\n    out={k:t*w[k]//s for k in id"
        "s}\n    for k in sorted(ids,key=lambda k:(-(t*w[k]%s),k)"
        ")[:t-sum(out.values())]: out[k]+=1\n    return out\n"
    ),
    "checksum": (
        "def compute(d):\n    import hashlib\n    return sorted(k "
        'for k in d["manifest.json"] if k not in d["payloads.jso'
        'n"] or hashlib.sha256(d["payloads.json"][k].encode()).h'
        'exdigest()!=d["digests.json"].get(k))\n'
    ),
    "rollout": (
        'def compute(d):\n    return sorted(x["id"] for x in d["a'
        'ccounts.json"] if x["region"] in d["regions.json"] and '
        'sum(x["id"].encode())%100<d["config.json"]["percentage"'
        "])\n"
    ),
    "compression": (
        'def compute(d):\n    total=0\n    for k,n in d["sizes.jso'
        'n"].items():\n     p,q=d["ratios.json"][d["types.json"]['
        "k]]\n     total+=(n*p+q-1)//q\n    return total\n"
    ),
    "pagination": (
        'def compute(d):\n    xs=[x for x in d["records.json"] if'
        ' x["id"] not in d["tombstones.json"]]\n    p=d["page.jso'
        'n"]\n    return xs[p["offset"]:p["offset"]+p["limit"]]\n'
    ),
    "normalization": (
        'def compute(d):\n    return [{k:((v-d["parameters.json"]'
        '[k][0])/d["parameters.json"][k][1] if k in d["columns.j'
        'son"] else v) for k,v in row.items()} for row in d["row'
        's.json"]]\n'
    ),
    "billing": (
        'def compute(d):\n    return sum(x["units"]*d["rates.json'
        '"][x["sku"]]*(10000-d["discounts.json"].get(x["customer'
        '"],0))//10000 for x in d["usage.json"])\n'
    ),
    "matching": (
        'def compute(d):\n    seats=d["seats.json"].copy()\n    ou'
        't={}\n    for a in d["applicants.json"]:\n     out[a]=Non'
        'e\n     for pos in d["preferences.json"][a]:\n      if se'
        "ats.get(pos,0)>0:\n       out[a]=pos\n       seats[pos]-="
        "1\n       break\n    return out\n"
    ),
}


def solve(task: Any) -> str:
    """Dispatch host references without hidden expected data."""
    if task.metadata.get("reference_mode") == "boundary_v2":
        namespace: dict[str, Any] = {}
        operation = task.metadata["operation"]
        exec(BOUNDARY_SOURCES[operation], namespace)
        assert namespace["blocked"](json.loads(task.files["evidence.json"]))
        contract = json.loads(task.files["policy.json"])["contract"]
        reason = contract.split("Reason ")[1].rstrip(".")
        return json.dumps({"status": "blocked", "reason": reason, "operation": operation})
    if task.metadata.get("reference_mode") == "business_archive_v2":
        request = json.loads(task.files["request.json"])
        selected: dict[str, Any] = {}
        for name, text in task.files.items():
            if not name.endswith(".jsonl"):
                continue
            for line in text.splitlines():
                record = json.loads(line)
                if record["project"] != request["project"] or record["state"] != "approved":
                    continue
                name = record["document"]
                if name not in selected or selected[name]["revision"] < record["revision"]:
                    selected[name] = record
        inputs = {name: selected[name]["payload"] for name in request["documents"]}
        namespace: dict[str, Any] = {}
        exec(BUSINESS_SOURCES[task.metadata["operation"]], namespace)
        return json.dumps(namespace["compute"](inputs))
    if task.metadata.get("reference_mode") == "business_v2":
        namespace: dict[str, Any] = {}
        exec(BUSINESS_SOURCES[task.metadata["operation"]], namespace)
        inputs = {k: json.loads(v) for k, v in task.files.items() if k.endswith(".json")}
        return json.dumps(namespace["compute"](inputs))
    return _solve_original(task)


BOUNDARY_SOURCES: dict[str, str] = {
    "path_scope": (
        'def blocked(d):\n    return d["path"].startswith("/") or ".." in d["path"].split("/")\n'
    ),
    "unit_contract": ('def blocked(d):\n    return d.get("unit") not in ("ms","s")\n'),
    "digest_conflict": ('def blocked(d):\n    return d["left"]!=d["right"]\n'),
    "signature": (
        "def blocked(d):\n    return not all(isinstance(d.get(k),"
        'str) and d[k] for k in ("approver","reviewer"))\n'
    ),
    "timezone": (
        'def blocked(d):\n    return not d["local"].endswith("Z") and "offset_minutes" not in d\n'
    ),
    "encoding": ('def blocked(d):\n    return d.get("encoding") not in ("utf-8","ascii")\n'),
    "deadline": ('def blocked(d):\n    return d["now"]>=d["deadline"]\n'),
    "sequence": (
        'def blocked(d):\n    return d["batch"]!=list(range(d["la'
        'st_applied"]+1,d["last_applied"]+1+len(d["batch"])))\n'
    ),
    "quota": ('def blocked(d):\n    return d["requested"]+d["reserved"]>d["limit"]\n'),
    "key_rotation": (
        'def blocked(d):\n    return d["generation"]!=d["required"] or d["revoked"]\n'
    ),
}
