"""Portable Round 4 runner. No filesystem changes occur on import."""
import argparse
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from round4_common import work_dir,dump,load,sha

def test_suite():
    repo=Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="r4_pytest_") as temp:
        xml=Path(temp)/"pytest.xml"
        p=subprocess.run([sys.executable,"-m","pytest",str(repo/"tests/test_round4_evidence.py"),
            "-q","-rs",f"--junitxml={xml}"],capture_output=True,text=True)
        print(p.stdout)
        suites=ET.parse(xml).getroot()
        entries=list(suites.iter("testcase"))
        result={"tests":len(entries),"skipped":len(list(suites.iter("skipped"))),
            "failures":len(list(suites.iter("failure"))),"errors":len(list(suites.iter("error"))),
            "returncode":p.returncode,"stdout":p.stdout,"stderr":p.stderr,
            "scope":"Round 4 evidence suite, not legacy repository tests"}
    dump(work_dir()/"test_results.json",result)
    if p.returncode or result["skipped"] or not result["tests"]:
        raise AssertionError(result)
    return result

def run(reuse=False,output=None):
    from round4_data import run as data
    from round4_freeze import run as freeze
    from round4_evaluate import run as evaluate
    from round4_audit import run as audit
    from round4_report import run as report
    data(reuse=reuse)
    root=work_dir()
    if (root/"freeze.json").exists():
        f=load(root/"freeze.json")
        assert sha(root/"discovery_only.csv")==f["input_sha256"],"Input changed: use a fresh work directory"
        assert sha(root/"freeze.json")==load(root/"freeze_attestation.json")["freeze_sha256"]
    else:
        freeze()
    evaluate();audit();test_suite()
    return report(output or root/"deliverables")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reuse-market-data",action="store_true")
    p.add_argument("--work-dir")
    p.add_argument("--output-dir",type=Path)
    a=p.parse_args()
    if a.work_dir: os.environ["R4_WORK_DIR"]=a.work_dir
    run(a.reuse_market_data,a.output_dir)
