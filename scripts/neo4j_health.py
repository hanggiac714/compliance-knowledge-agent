from __future__ import annotations

import os
import sys


def main() -> int:
    try:
        from neo4j import GraphDatabase
    except ImportError:
        print("NEO4J_DRIVER_MISSING: pip install -r requirements.txt")
        return 2
    uri = os.getenv("NEO4J_URI", "bolt://localhost:7688")
    username = os.getenv("NEO4J_USERNAME", "neo4j")
    password = os.getenv("NEO4J_PASSWORD", "set-your-own-local-password")
    database = os.getenv("NEO4J_DATABASE", "neo4j")
    driver = GraphDatabase.driver(uri, auth=(username, password))
    try:
        with driver.session(database=database) as session:
            result = session.run("RETURN 1 AS ok, datetime() AS server_time").single()
            print(f"NEO4J_HEALTHY ok={result['ok']} server_time={result['server_time']}")
            return 0
    except Exception as exc:
        print(f"NEO4J_UNAVAILABLE uri={uri} database={database} error={type(exc).__name__}: {exc}")
        return 1
    finally:
        driver.close()


if __name__ == "__main__":
    raise SystemExit(main())
