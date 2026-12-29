#!/usr/bin/env python3
"""Stage a household merge on copies, never modify input databases."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from food.shared_catalog import stage_household

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--primary",type=Path,required=True)
    parser.add_argument("--secondary",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    paths=stage_household(args.primary,args.secondary,args.output)
    print("Staged and verified three databases; source files unchanged.")
    for path in paths: print(path)

if __name__=="__main__":
    main()
