from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.observability import install_schema
install_schema()
print('observability_schema4_ready')
