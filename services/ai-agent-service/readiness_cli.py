"""Read-only preflight. Never enable research or submit orders."""
import json
import os
import re
import urllib.request
from urllib.parse import urlsplit


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise RuntimeError("redirect forbidden")


def models_ready():
    model = os.getenv("QUANTGRID_OLLAMA_MODEL", "llama3")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open("http://127.0.0.1:11434/api/tags", timeout=4) as response:
        raw = response.read(262145)
    if len(raw) > 262144:
        return False
    names = {item["name"] for item in json.loads(raw)["models"]}
    return all(name in names or name + ":latest" in names for name in (model, "nomic-embed-text"))


def redis_ready():
    import redis
    url = os.environ["QUANTGRID_AI_RATE_REDIS_URL"]
    if urlsplit(url).scheme not in ("redis", "rediss"):
        return False
    with redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2) as client:
        return client.ping() is True


def database_ready(variable, tables):
    import psycopg
    with psycopg.connect(os.environ[variable], connect_timeout=4, autocommit=True) as db:
        with db.transaction():
            db.execute("SET TRANSACTION READ ONLY")
            db.execute("SET LOCAL statement_timeout = '4s'")
            role = db.execute("SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls FROM pg_roles WHERE rolname=current_user").fetchone()
            if role is None or any(role):
                return False
            for table in tables:
                if not re.fullmatch(r"[a-z_]+\.[a-z_]+", table):
                    return False
                row = db.execute("""SELECT has_table_privilege(current_user,%s,'SELECT'),
                    has_table_privilege(current_user,%s,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')""", (table,table)).fetchone()
                if row != (True,False):
                    return False
            return True


def run_checks():
    checks = {
        "research_disabled": lambda: os.getenv("QUANTGRID_AI_RESEARCH_ENABLED") != "true",
        "local_models": models_ready,
        "redis_connectivity": redis_ready,
        "market_read_grants": lambda: database_ready("QUANTGRID_AI_READ_DATABASE_URL", (
            "public.market_candles","public.signal_evaluation_events","public.paper_trades")),
        "vector_read_grants": lambda: database_ready("QUANTGRID_AI_VECTOR_READ_DATABASE_URL", (
            "quantgrid_ai.documents",)),
    }
    results = {}
    for name, check in checks.items():
        try:
            results[name] = check() is True
        except Exception:
            results[name] = False
    return {"checks":results,"preflight_passed":all(results.values()),"order_authorized":False}


if __name__ == "__main__":
    result = run_checks()
    print(json.dumps(result))
    raise SystemExit(0 if result["preflight_passed"] else 1)
