#!/usr/bin/env python3
"""Create an admin-only coherent backup set for household sharing."""
import argparse
from contextlib import closing
from datetime import datetime
from pathlib import Path
import shutil
import sqlite3
import stat
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from food.shared_catalog import _lock
from scripts.backup_databases import backup_database

def backup_set(primary,secondary,shared,output):
    output=Path(output)
    output.mkdir(mode=0o700,parents=True,exist_ok=True)
    if output.is_symlink() or stat.S_IMODE(output.stat().st_mode)&0o077:
        raise ValueError("Household backup directory must be private.")
    stamp=datetime.now().strftime("%Y%m%d-%H%M%S")
    with Path(shared).open("r+b") as lock:
        _lock(lock)
        with closing(sqlite3.connect(Path(shared).resolve().as_uri()+"?mode=ro",uri=True)) as c:
            if c.execute("SELECT pending_owner FROM catalog WHERE singleton=1").fetchone()[0] is not None:
                raise RuntimeError("Pending household update: wait for account recovery before backup.")
        temporary=output/(stamp+".incomplete")
        temporary.mkdir(mode=0o700)
        try:
            for name,source in (("primary",primary),("secondary",secondary),("household",shared)):
                backup_database(Path(source),temporary/name,stamp)
            temporary.rename(output/stamp)
        except Exception:
            shutil.rmtree(temporary)
            raise
    # Prune completed sets only after verification; retain fourteen.
    completed=sorted(p for p in output.iterdir() if p.is_dir() and len(p.name)==15 and p.name[8]=="-" and p.name.replace("-","").isdigit())
    for old in completed[:-14]: shutil.rmtree(old)
    return output/stamp

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("primary","secondary","shared","output"):
        parser.add_argument("--"+name,type=Path,required=True)
    args=parser.parse_args()
    print("Verified household backup set:",backup_set(**vars(args)))
if __name__=="__main__":
    main()
