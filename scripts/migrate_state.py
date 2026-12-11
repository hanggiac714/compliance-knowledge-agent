"""Run only after stopping API/UI/workers. No automatic service switch."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.state_migration import import_sqlite


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--offline-confirmed',action='store_true',required=True)
    parser.add_argument('--inject-failure',action='store_true')
    parser.add_argument('--runtime',type=Path,default=Path('data/runtime'))
    parser.add_argument('--report',type=Path,default=Path('reports/career-state-migration.json'))
    args=parser.parse_args()
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    try:
        report=import_sqlite({name:args.runtime/(name+'.sqlite3') for name in ['sessions','ingestion','governance']},
            args.runtime/'migration-snapshots'/stamp,inject_failure=args.inject_failure)
    except Exception as error:
        # Driver exception details may include connection settings. Emit class only.
        code='injected_import_interruption' if type(error) is RuntimeError and str(error)=='injected_import_interruption' else 'migration_refused'
        print(json.dumps(dict(passed=False,error_type=type(error).__name__,error_code=code,injected=args.inject_failure)))
        raise SystemExit(1) from None
    args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report))


if __name__=='__main__':main()
