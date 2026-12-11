"""Read only this project's .env; process environment always takes precedence."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_project_env():
    path = ROOT / ".env"
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line.strip() and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def neo4j_database():
    load_project_env()
    return os.getenv("NEO4J_DATABASE", "neo4j")


def neo4j_driver():
    load_project_env()
    from neo4j import GraphDatabase
    return GraphDatabase.driver(os.getenv("NEO4J_URI", "bolt://localhost:7688"),
        auth=(os.getenv("NEO4J_USERNAME", "neo4j"), os.getenv("NEO4J_PASSWORD", "set-your-own-local-password")),
        connection_timeout=5, connection_acquisition_timeout=10)
