import os
"""Worker 2: retrieve real OHLCV only; checkpoint raw responses plus checksums."""
from pathlib import Path
import hashlib
import json
import shutil
import time
import pandas as pd
import yfinance as yf

ROOT = Path(os.environ.get("R3_EVIDENCE_DIR", "artifacts/round3_work"))
LOCAL = Path(os.environ.get("R3_EVIDENCE_DIR", "artifacts/round3_work"))
LOCAL.mkdir(exist_ok=True, parents=True)
ROOT.mkdir(exist_ok=True, parents=True)

def run():
    manifest = []
    for symbol in ["SPY", "QQQ", "IWM", "^VIX"]:
        for interval, start in [("1d", "2021-01-01"), ("1h", "2024-12-01")]:
            t = time.monotonic()
            name = f"{symbol.replace('^','')}_{interval}.csv"
            try:
                df = yf.Ticker(symbol).history(
                    start=start, end="2026-11-30", interval=interval,
                    auto_adjust=False, actions=True, raise_errors=True)
                if df.empty:
                    raise ValueError("empty provider response")
                df.index.name = "timestamp"
                df = df.reset_index()
                df.to_csv(LOCAL / name, index=False)
                shutil.copyfile(LOCAL / name, ROOT / name)
                rec = {"symbol":symbol, "interval":interval, "rows":len(df),
                       "first":str(df.timestamp.iloc[0]), "last":str(df.timestamp.iloc[-1]),
                       "seconds":round(time.monotonic()-t, 3), "source":"Yahoo Finance via yfinance",
                       "retrieved_at_utc":pd.Timestamp.now(tz="UTC").isoformat(),
                       "file":name,"sha256":hashlib.sha256((LOCAL/name).read_bytes()).hexdigest()}
            except Exception as e:
                rec = {"symbol":symbol,"interval":interval,"error":str(e)}
            manifest.append(rec)
            print(json.dumps(rec), flush=True)
    (LOCAL/"download_manifest.json").write_text(json.dumps(manifest, indent=2))
    shutil.copyfile(LOCAL/"download_manifest.json", ROOT/"download_manifest.json")

if __name__ == "__main__":
    run()
