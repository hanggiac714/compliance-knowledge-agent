"""Generate local-only access tokens; never prints raw credentials."""
import hashlib
import json
import secrets
import argparse
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--runtime',action='store_true');args=parser.parse_args()
    registry_path=ROOT/'data/runtime/identities.json'
    credentials_path=ROOT/'data/runtime/access-tokens.local.json' if args.runtime else ROOT/'.access-tokens.local.json'
    if registry_path.exists() or credentials_path.exists():
        raise SystemExit('Identity files already exist; preserving existing credentials.')
    registry,credentials={},{}
    for key in ['employee','compliance','admin','governance_admin_two']:
        role='admin' if key=='governance_admin_two' else key
        token=secrets.token_urlsafe(32)
        registry[hashlib.sha256(token.encode()).hexdigest()]={'subject':'local-'+key,'role':role}
        credentials[key]=token
    registry_path.parent.mkdir(parents=True,exist_ok=True)
    credentials_path.write_text(json.dumps(credentials,indent=2),encoding='utf-8')
    registry_path.write_text(json.dumps(registry,indent=2),encoding='utf-8')
    print('Four local demo identities created; credentials remain in the selected local-only file. Do not commit or share it.')


if __name__=='__main__':main()
