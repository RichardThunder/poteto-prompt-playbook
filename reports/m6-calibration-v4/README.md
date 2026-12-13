# V4 completed calibration

All results are synthetic and assumption dependent.

|Track|Baseline|Pareto resources|Families (new)|Coverage lower|FWER upper|Min eligible power lower|Accepted|
|---|---|---|---|---|---|---|---|
|A|0.65|False|51 (0)|0.9487|0.0513|0.9832|False|
|A|0.65|False|102 (51)|0.9510|0.0481|0.9984|True|
|A|0.65|False|204 (153)|0.9491|0.0509|0.9984|False|
|A|0.65|True|51 (0)|0.9666|0.0334|0.3392|False|
|A|0.65|True|102 (51)|0.9606|0.0316|0.6443|False|
|A|0.65|True|204 (153)|0.9569|0.0431|0.8760|True|
|A|0.85|False|51 (0)|0.9482|0.0518|0.9976|False|
|A|0.85|False|102 (51)|0.9514|0.0486|0.9984|True|
|A|0.85|False|204 (153)|0.9537|0.0463|0.9984|True|
|A|0.85|True|51 (0)|0.9666|0.0334|0.3421|False|
|A|0.85|True|102 (51)|0.9670|0.0320|0.6443|False|
|A|0.85|True|204 (153)|0.9615|0.0385|0.8760|True|
|B|0.65|False|20 (0)|0.9262|0.0612|0.4304|False|
|B|0.65|False|40 (20)|0.9379|0.0585|0.6946|False|
|B|0.65|False|80 (60)|0.9397|0.0603|0.7452|False|
|B|0.65|True|20 (0)|0.9501|0.0390|0.0811|False|
|B|0.65|True|40 (20)|0.9569|0.0417|0.2847|False|
|B|0.65|True|80 (60)|0.9510|0.0399|0.5077|False|
|B|0.85|False|20 (0)|0.9116|0.0536|0.9817|False|
|B|0.85|False|40 (20)|0.9222|0.0549|0.9984|False|
|B|0.85|False|80 (60)|0.9374|0.0626|0.9984|False|
|B|0.85|True|20 (0)|0.9352|0.0316|0.1715|False|
|B|0.85|True|40 (20)|0.9406|0.0385|0.3953|False|
|B|0.85|True|80 (60)|0.9469|0.0404|0.6849|False|

Eligibility requires actual integrated strong gain >5pp. Deterministic ceiling
and smaller accumulated effects are excluded from the 80% requirement.
Every cell retains every edge's power, including excluded edges. No blanket
recommendation follows from one passing baseline/mechanism. Formal next step:
review all assumptions and per-edge effect requirements before collecting
new independent families or freezing a real inference plan. This does not
authorize a live matrix or establish real gains.
