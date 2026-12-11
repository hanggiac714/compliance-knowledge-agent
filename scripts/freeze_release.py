"""Freeze only after real model integration and explicit ledger acceptance."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.settings import ROOT
from compliance_agent.release_gate import freeze


if __name__=='__main__':
    try:record=freeze(ROOT)
    except ValueError as error:raise SystemExit(str(error)) from None
    print('Release frozen: '+record['fingerprint'])
