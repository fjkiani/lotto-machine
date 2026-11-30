"""Portable zero-retuning runner; imports never create directories."""
import argparse
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from round5_common import work_dir,dump,seal

def test_suite():
    repo=Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="r5_pytest_") as temp:
        xml=Path(temp)/"pytest.xml"
        p=subprocess.run([sys.executable,"-m","pytest",str(repo/"tests/test_round5_evidence.py"),
            "-q","-rs",f"--junitxml={xml}"],capture_output=True,text=True)
        print(p.stdout)
        suites=ET.parse(xml).getroot()
        result={"tests":len(list(suites.iter("testcase"))),"skipped":len(list(suites.iter("skipped"))),
            "failures":len(list(suites.iter("failure"))),"errors":len(list(suites.iter("error"))),
            "returncode":p.returncode,"stdout":p.stdout,"stderr":p.stderr,
            "scope":"Round 5 evidence suite, not legacy repository tests"}
    dump(work_dir()/"test_results.json",result)
    assert p.returncode==0 and result["skipped"]==0 and result["tests"]>0,result
    return result

def run(reuse=False,output=None):
    from round5_data import run as data
    from round5_evaluate import run as evaluate
    from round5_audit import run as audit,audit_features
    from round5_report import run as report
    seal();data(reuse);audit_features()
    evaluate("primary");evaluate("unified");audit();test_suite()
    return report(output or work_dir()/"deliverables")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reuse-market-data",action="store_true")
    p.add_argument("--work-dir")
    p.add_argument("--output-dir",type=Path)
    a=p.parse_args()
    if a.work_dir: os.environ["R5_WORK_DIR"]=a.work_dir
    run(a.reuse_market_data,a.output_dir)
