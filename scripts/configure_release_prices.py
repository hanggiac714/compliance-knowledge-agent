"""Install explicit test rates in the isolated capacity runtime only."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.settings import ROOT
from compliance_agent.model_policy import ModelProfile
from compliance_agent.relational import pg_parameters
if pg_parameters()['dbname']!='compliance_capacity':raise SystemExit('isolated_capacity_database_required')
path=ROOT/'data/runtime/model-prices.local.json'
if path.exists() and json.loads(path.read_text()).get('scope')!='local_release_fixture_prices':raise SystemExit('existing_price_file_not_owned_by_fixture')
profile=ModelProfile.load()
book=dict(schema_version=1,scope='local_release_fixture_prices',note='Synthetic test rates, not a vendor contract or actual bill',
    prices=[dict(config_id=profile.identity,effective_from='2026-01-01',currency='USD',input_per_million='2',output_per_million='4')])
path.write_text(json.dumps(book),encoding='utf-8')
print(json.dumps(dict(test_prices_configured=True,config_id=profile.identity,actual_vendor_price_claim=False)))
