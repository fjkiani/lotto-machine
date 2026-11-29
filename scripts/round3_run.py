import os
"""Portable single-machine reproduction of the five Round-3 computational tracks."""
from pathlib import Path
import argparse
import round3_download as download
import round3_features as features
import round3_records as records
import round3_record_labels as real_labels
import round3_candidates as candidates
import round3_benchmark_audit as benchmark
import round3_adversary as adversary
from round3_report import build

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--work-dir",type=Path,default=Path("artifacts/round3_work"))
    p.add_argument("--output-dir",type=Path,default=Path("artifacts"))
    p.add_argument("--reuse-market-data",action="store_true")
    a=p.parse_args()
    root=a.work_dir.resolve();root.mkdir(parents=True,exist_ok=True)
    repo=Path(__file__).resolve().parents[1]
    for mod in [download,features,records,real_labels,candidates,benchmark,adversary]:
        mod.ROOT=root
        mod.LOCAL=root
    records.OUT=root;records.SHARED=root;records.REPO=repo;benchmark.REPO=repo
    # Worker programs publish finished files; permit in-place single-machine replay.
    import shutil
    original=shutil.copyfile
    def safe_copy(src,dst,*args,**kwargs):
        if Path(src).resolve()==Path(dst).resolve(): return str(dst)
        return original(src,dst,*args,**kwargs)
    shutil.copyfile=safe_copy
    if not a.reuse_market_data: download.run()
    features.build()
    records.run();real_labels.run();candidates.run();benchmark.run();adversary.run()
    source_audit=root/"adversarial_source_audit.json"
    if not source_audit.exists():
        source_audit.write_text('{"note":"Source audit is in the committed Round-3 report; numerical audit recomputed."}')
    build(root,a.output_dir,repo)

if __name__=="__main__":
    main()
