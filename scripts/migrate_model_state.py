"""Offline additive PG schema3 installation; source credentials never printed."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.model_circuit import install_schema
install_schema()
print('model_circuit_schema3_ready')
