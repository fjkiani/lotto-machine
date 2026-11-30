"""Portable full workflow with two-stage release of immutable snapshot inputs."""
from pathlib import Path
import os,sys,shutil,tempfile,subprocess,argparse
import xml.etree.ElementTree as ET
from round6_common import work_dir,load,dump,stamp,CONTRACT,candidates,verify_freeze

def test_suite():
    repo=Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="r6_test_") as tmp:
        xml=Path(tmp)/"pytest.xml"
        p=subprocess.run([sys.executable,"-m","pytest",str(repo/"tests/test_round6_evidence.py"),
            "-q","-rs",f"--junitxml={xml}"],capture_output=True,text=True)
        print(p.stdout)
        tree=ET.parse(xml).getroot()
        result={"tests":len(list(tree.iter("testcase"))),"skipped":len(list(tree.iter("skipped"))),
            "failures":len(list(tree.iter("failure"))),"errors":len(list(tree.iter("error"))),
            "returncode":p.returncode,"stdout":p.stdout,"stderr":p.stderr,
            "scope":"Dedicated Round 6 evidence suite, not all legacy application tests"}
    dump(work_dir()/"test_results.json",result)
    assert p.returncode==0 and result["skipped"]==0 and result["tests"]>0,result
    return result

def run(snapshot=None,output=None):
    from round6_data import run as data
    from round6_freeze import run as freeze
    from round6_audit import verify_discovery_freeze,audit_features,run as audit
    from round6_evaluate import run as evaluate,decomposition
    from round6_report import run as report
    root=work_dir()
    if snapshot:
        snapshot=Path(snapshot).resolve()
        assert snapshot!=root,"Input snapshot must be separate from work directory for staged release."
    if not (root/"freeze_round6.json").exists():
        assert not (root/"raw_holdout").exists()
        dump(root/"discovery_registration.json",{"registered_at_utc":stamp(),"contract":CONTRACT,
            "grid":candidates(),"no_evaluation_data_opened":True,"discovery_access_scope":"2006–2016 only"})
        if snapshot: shutil.copytree(snapshot/"raw_discovery",root/"raw_discovery",dirs_exist_ok=True)
        data("discovery",reuse=bool(snapshot));audit_features("discovery")
        freeze();verify_discovery_freeze()
    else:
        f,h=verify_freeze()
        from round6_common import sha
        assert f["discovery_features_sha256"]==sha(root/"features_discovery.csv")
    if snapshot: shutil.copytree(snapshot/"raw_holdout",root/"raw_holdout",dirs_exist_ok=True)
    data("evaluation",reuse=bool(snapshot));audit_features("evaluation")
    evaluate("primary");evaluate("controls");decomposition("discovery");decomposition("evaluation")
    audit();test_suite()
    return report(output or root/"deliverables")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work-dir");p.add_argument("--input-snapshot",type=Path);p.add_argument("--output-dir",type=Path)
    a=p.parse_args()
    if a.work_dir: os.environ["R6_WORK_DIR"]=a.work_dir
    run(a.input_snapshot,a.output_dir)
