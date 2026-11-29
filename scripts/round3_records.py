import os
"""Worker 3: read-only forensics of every non-test repo SQLite/JSON/JSONL record."""
from pathlib import Path
import sqlite3
import json
import math
import shutil
import pandas as pd

REPO=Path(__file__).resolve().parents[1]
OUT=Path(os.environ.get("R3_EVIDENCE_DIR", "artifacts/round3_work"))
SHARED=Path(os.environ.get("R3_EVIDENCE_DIR", "artifacts/round3_work"))

def finite(x):
    return not isinstance(x, float) or math.isfinite(x)

def walk(obj, origin, path=""):
    if isinstance(obj, dict):
        yield {"source":origin,"json_path":path,"record":obj}
        for k,v in obj.items():
            if isinstance(v, (dict,list)):
                yield from walk(v, origin, path+"/"+str(k))
    elif isinstance(obj,list):
        for i,v in enumerate(obj):
            yield from walk(v, origin, path+"/"+str(i))

def run():
    OUT.mkdir(parents=True, exist_ok=True)
    inventory=[]; kept=[]; errors=[]; db_rows=[]
    for fp in sorted(REPO.rglob("*")):
        rel=str(fp.relative_to(REPO))
        if not fp.is_file() or any(p in fp.parts for p in [".git","node_modules","tests",".venv"]):
            continue
        if fp.is_relative_to(OUT.resolve()) or fp.name.startswith("edge_exploit_round3"):
            continue
        if fp.suffix in [".db",".sqlite",".sqlite3"]:
            try:
                con=sqlite3.connect(f"file:{fp}?mode=ro",uri=True)
                integrity=con.execute("PRAGMA quick_check").fetchone()[0]
                if integrity!="ok": raise ValueError(integrity)
                tabs=con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                for (tab,) in tabs:
                    if tab.startswith("sqlite_"): continue
                    q='"'+tab.replace('"','""')+'"'
                    cols=[x[1] for x in con.execute(f"PRAGMA table_info({q})")]
                    n=con.execute(f"SELECT COUNT(*) FROM {q}").fetchone()[0]
                    inventory.append({"source":rel,"table":tab,"rows":n,"columns":cols,"integrity":"ok"})
                    # Preserve all real rows; do not silently mistake them for PIT-valid features.
                    for row in con.execute(f"SELECT * FROM {q}"):
                        record={c:(v.hex() if isinstance(v,bytes) else v) for c,v in zip(cols,row)}
                        db_rows.append({"source":rel,"table":tab,"record":record})
                con.close()
            except Exception as e:
                errors.append({"source":rel,"error":str(e)})
        elif fp.suffix in [".json",".jsonl"] and (
            rel.startswith(("data/","artifacts/","backtesting/"))):
            count=0
            try:
                if fp.suffix==".jsonl":
                    for i,line in enumerate(fp.read_text(errors="replace").splitlines()):
                        if not line.strip(): continue
                        try:
                            obj=json.loads(line)
                            for r in walk(obj,rel,f"/line/{i+1}"): kept.append(r); count+=1
                        except Exception as e:
                            errors.append({"source":rel,"line":i+1,"error":str(e)})
                else:
                    for r in walk(json.loads(fp.read_text()),rel):
                        kept.append(r); count+=1
                inventory.append({"source":rel,"dict_records":count,"integrity":"parsed"})
            except Exception as e:
                errors.append({"source":rel,"error":str(e)})
    for name, rows in [("repo_sqlite_records.jsonl",db_rows),("repo_json_records.jsonl",kept)]:
        with (OUT/name).open("w") as f:
            for r in rows: f.write(json.dumps(r,default=str,allow_nan=True)+"\n")
        shutil.copyfile(OUT/name,SHARED/name)
    dp=pd.read_sql_query("SELECT * FROM dp_interactions",
                        sqlite3.connect(f"file:{REPO/'data/dp_learning.db'}?mode=ro",uri=True))
    dp.to_csv(OUT/"dp_records.csv",index=False)
    shutil.copyfile(OUT/"dp_records.csv",SHARED/"dp_records.csv")
    summary={"inventory":inventory,"errors":errors,"sqlite_rows_preserved":len(db_rows),
             "json_dict_records_preserved":len(kept),
             "dp_rows":len(dp),
             "dp_days":int(pd.to_datetime(dp.timestamp,format="mixed").dt.date.nunique()),
             "caution":"Parsing/integrity is not proof of point-in-time provenance; labels and metadata remain quarantined until rejoined to independent prices."}
    (OUT/"record_inventory.json").write_text(json.dumps(summary,indent=2))
    shutil.copyfile(OUT/"record_inventory.json",SHARED/"record_inventory.json")
    print(json.dumps({k:v for k,v in summary.items() if k not in ["inventory","errors"]}))
    print("tables/files",len(inventory),"errors",len(errors))

if __name__=="__main__":
    run()
