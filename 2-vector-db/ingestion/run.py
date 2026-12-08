"""Run the e-commerce NLQ pipeline on your machine — one command per step.

    cd ingestion         every command below runs from this folder (the pipeline's root)

    data/raw/*.csv
        │  python run.py prepare            (local only — no cloud access needed)
        │     1  data_prep/fix_data.py        raw → data/clean (+ changes/, CHANGES log)
        │     2  data_prep/validate_data.py   48 rules must pass, or it stops
        │     3  data_prep/gen_dictionary.py  data/clean/DATA_DICTIONARY.md
        │     4  kb_feed/load_duckdb.py       data/kb_build.duckdb (local SQL engine)
        │     5  kb_feed/build_kb_feed.py     kb_feed/kb_feed_ecom.xlsx (every example executed)
        ▼
        │  python run.py deploy             create RDS PostgreSQL (public, your IP only) and load it
        │  python run.py postgres --aws     load the RDS instance in postgres/deployment.json
        │  python run.py postgres --local   load the database PG* in .env name (PGHOST=localhost)
        │  python run.py postgres           the one that is set up; if both are, it asks for --aws or --local
        │  python run.py pinecone           kb_feed → Pinecone (PINECONE_API_KEY + OPENAI_API_KEY)
        │  python run.py pinecone --dry-run build and check the records, send nothing
        │  python run.py test               offline tests of the Pinecone pipeline
        │  python run.py all [--aws|--local] prepare → postgres (one target) → pinecone

TWO POSTGRES TARGETS — ONE PER RUN, KEPT APART
    aws    address from postgres/deployment.json, user and password from its
           RDS-managed secret, SSL required. PG* from .env are NOT used for it.
    local  everything from PG* in .env. The RDS secret is NOT used for it.
           SSL off for localhost (load_postgres.py decides; PGSSLMODE wins if set).
    Each run loads exactly one target, with only that target's settings, so the
    other target's user, password or SSL mode can never reach it.

SETTINGS
    Read from .env in this folder (copy .env.example), then from the environment.
    A variable already set in the environment wins over .env.

WHAT THIS DOES NOT DO
    It does not install anything: run `pip install -r requirements.txt` once in
    a virtual environment. It does not create the local database (`createdb ecom`)
    or the Pinecone account — see README.md.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RAW, CLEAN = ROOT / "data" / "raw", ROOT / "data" / "clean"
DUCKDB = ROOT / "data" / "kb_build.duckdb"            # build artifact, rebuilt by prepare
FEED = ROOT / "kb_feed" / "kb_feed_ecom.xlsx"           # the knowledge base itself: shipped and versioned
DEPLOYMENT = ROOT / "postgres" / "deployment.json"

# The connection settings of the local target. None of them is passed to the aws target.
PG_SETTINGS = ("PGHOST", "PGPORT", "PGDATABASE", "PGUSER", "PGPASSWORD", "PGSSLMODE", "PG_SECRET_ID")


# import name -> pip name, per command; checked BEFORE any step runs
NEEDS = {
    "prepare":  {"pandas": "pandas", "numpy": "numpy", "duckdb": "duckdb", "openpyxl": "openpyxl"},
    "deploy":   {"boto3": "boto3", "psycopg": "psycopg[binary]", "openpyxl": "openpyxl"},
    "postgres": {"psycopg": "psycopg[binary]", "openpyxl": "openpyxl", "boto3": "boto3"},
    "pinecone": {"openpyxl": "openpyxl", "pinecone": "pinecone", "openai": "openai"},
    "test":     {"pytest": "pytest", "openpyxl": "openpyxl", "moto": "moto"},
}
NEEDS["all"] = {**NEEDS["prepare"], **NEEDS["postgres"], **NEEDS["pinecone"]}


def check_packages(command: str) -> None:
    """Stop before step 1 — not three steps in — if a package is missing."""
    import importlib.util
    missing = sorted({pip for mod, pip in NEEDS.get(command, {}).items() if importlib.util.find_spec(mod) is None})
    if missing:
        raise SystemExit(f"missing packages for `run.py {command}`: {', '.join(missing)}\n"
                         f"install them into this environment ({sys.executable}):\n"
                         f"  pip install -r requirements.txt")


def load_env() -> None:
    """KEY=VALUE lines from .env; the real environment wins."""
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def safe_console() -> None:
    """Never crash on a character the console cannot show.

    Windows writes redirected or piped output (`run.py prepare > log.txt`) in
    cp1252, which has no ━ ✓ ✗ — print() would raise UnicodeEncodeError. Keep
    the console's encoding, print '?' for what it lacks, and give every script
    this runs the same rule through PYTHONIOENCODING.
    """
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")
    os.environ.setdefault("PYTHONIOENCODING", f"{sys.stdout.encoding}:replace")


def step(title: str, script: str, *args, env: dict | None = None) -> None:
    """Run one pipeline script; stop the whole run if it fails.

    env: the environment for this script only. None means this process's environment.
    """
    print(f"\n━━ {title} ━━")
    result = subprocess.run([sys.executable, str(ROOT / script), *map(str, args)], cwd=ROOT, env=env)
    if result.returncode != 0:
        raise SystemExit(f"\n✗ stopped: {title} failed (exit {result.returncode})")


def prepare() -> None:
    step("1 fix the raw data", "data_prep/fix_data.py", RAW, CLEAN)
    step("2 validate the clean data", "data_prep/validate_data.py", CLEAN)
    step("3 data dictionary", "data_prep/gen_dictionary.py", CLEAN, CLEAN / "DATA_DICTIONARY.md")
    step("4 local DuckDB", "kb_feed/load_duckdb.py", CLEAN, DUCKDB)
    step("5 kb_feed workbook", "kb_feed/build_kb_feed.py", "--db", DUCKDB, "--out", FEED)


def require(path: Path, what: str) -> None:
    """Stop with the command that makes `path`, instead of a traceback later."""
    if not path.exists():
        raise SystemExit(f"{what} is missing: {path.relative_to(ROOT)}\n  run `python run.py prepare` first")


def deploy(extra: list[str]) -> None:
    step("Deploy RDS PostgreSQL and load", "postgres/deploy.py", *extra)


# ── postgres: two targets ────────────────────────────────────────────────
def aws_is_set_up() -> bool:
    """The aws target exists once `run.py deploy` has written deployment.json."""
    return DEPLOYMENT.exists()


def local_is_set_up() -> bool:
    """The local target exists when .env names a database host."""
    return bool(os.environ.get("PGHOST"))


def aws_env() -> tuple[dict, list]:
    """Environment and extra arguments for loading the deployed RDS instance."""
    info = json.loads(DEPLOYMENT.read_text(encoding="utf-8"))
    # STEP 1 — Start from this environment WITHOUT the local target's settings,
    # so a local user, password or SSL mode cannot reach RDS.
    env = {}
    for key, value in os.environ.items():
        if key not in PG_SETTINGS:
            env[key] = value
    # STEP 2 — Address from deployment.json; user and password come from the secret.
    env.update(PGHOST=info["host"], PGPORT=str(info["port"]), PGDATABASE=info["database"],
               PGSSLMODE="require", AWS_REGION=info["region"], AWS_DEFAULT_REGION=info["region"])
    print(f"aws: the deployed instance {info['instance']} at {info['host']} (deployment.json)")
    return env, ["--secret-id", info["secret_arn"]]


def local_env() -> tuple[dict, list]:
    """Environment and extra arguments for loading the database PG* in .env name."""
    missing = [k for k in ("PGHOST", "PGDATABASE", "PGUSER") if not os.environ.get(k)]
    if missing and not os.environ.get("PG_SECRET_ID"):
        raise SystemExit(f"local: missing in .env: {', '.join(missing)} — see README, “Local PostgreSQL”")
    env = dict(os.environ)
    extra = []
    if os.environ.get("PG_SECRET_ID"):
        extra = ["--secret-id", os.environ["PG_SECRET_ID"]]
    print(f"local: {os.environ.get('PGHOST')}:{os.environ.get('PGPORT', '5432')}/{os.environ.get('PGDATABASE', '')} "
          f"as {os.environ.get('PGUSER', '(from PG_SECRET_ID)')} (.env)")
    return env, extra


def postgres(target: str) -> None:
    """Load the cleaned data into ONE target: "aws" or "local"."""
    require(CLEAN / "orders.csv", "the cleaned data")
    require(FEED, "the knowledge-base workbook")
    if target == "aws":
        env, extra = aws_env()
    else:
        env, extra = local_env()
    step(f"Postgres load — {target}", "postgres/load_postgres.py",
         "--data", CLEAN, "--kb-feed", FEED, "--check-examples", *extra, env=env)


def choose_target(flags: list[str]) -> str:
    """The one Postgres target for this run: the flag given, or the only one set up."""
    # STEP 1 — Both flags: not allowed, one target per run.
    if "--aws" in flags and "--local" in flags:
        raise SystemExit("choose one target per run: --aws or --local")

    # STEP 2 — One flag: that target, which must be set up.
    if "--aws" in flags:
        if not aws_is_set_up():
            raise SystemExit("--aws: postgres/deployment.json is missing — run `python run.py deploy` first")
        return "aws"
    if "--local" in flags:
        if not local_is_set_up():
            raise SystemExit("--local: PGHOST is not set in .env — see README, “Local PostgreSQL”")
        return "local"

    # STEP 3 — No flag: the only target that is set up. If both are, ask.
    aws_ready = aws_is_set_up()
    local_ready = local_is_set_up()
    if aws_ready and local_ready:
        raise SystemExit("both PostgreSQL targets are set up — say which one to load:\n"
                         "  python run.py postgres --aws     the RDS instance (deployment.json)\n"
                         "  python run.py postgres --local   the database in .env (PG*)")
    if aws_ready:
        return "aws"
    if local_ready:
        return "local"
    raise SystemExit("no PostgreSQL is set up:\n"
                     "  aws    run `python run.py deploy` (creates RDS and postgres/deployment.json)\n"
                     "  local  put PGHOST=localhost and the other PG* lines in .env (README, “Local PostgreSQL”)")


def pinecone(dry_run: bool) -> None:
    require(FEED, "the knowledge-base workbook")
    args = [FEED]
    if dry_run:
        args.append("--dry-run")
    else:
        missing = [name for name, alt in (("PINECONE_API_KEY", "PINECONE_SECRET_ID"), ("OPENAI_API_KEY", "OPENAI_SECRET_ID"))
                   if not (os.environ.get(name) or os.environ.get(alt))]
        if missing:
            raise SystemExit(f"missing in .env: {', '.join(missing)} — the Pinecone key, and the OpenAI key for embeddings")
        args += ["--index", os.environ.get("PINECONE_INDEX", "ecom-kb"),
                 "--pinecone-region", os.environ.get("PINECONE_REGION", "us-east-1")]
        if os.environ.get("PINECONE_SECRET_ID"):
            args += ["--pinecone-secret-id", os.environ["PINECONE_SECRET_ID"]]
        if os.environ.get("OPENAI_SECRET_ID"):
            args += ["--openai-secret-id", os.environ["OPENAI_SECRET_ID"]]
        if os.environ.get("KB_MODE"):
            args += ["--mode", os.environ["KB_MODE"]]
    step("Pinecone publish" + (" (dry run)" if dry_run else ""), "pinecone_kb/kb_to_pinecone.py", *args)


def test() -> None:
    print("\n━━ Pinecone pipeline tests (offline) ━━")
    env = {**os.environ, "FEED": str(FEED)}
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_kb_to_pinecone.py"],
                            cwd=ROOT / "pinecone_kb", env=env)
    if result.returncode != 0:
        raise SystemExit("✗ tests failed")


def main() -> None:
    safe_console()
    load_env()
    command = sys.argv[1] if len(sys.argv) > 1 else "help"
    flags = sys.argv[2:]
    check_packages(command)
    dry = "--dry-run" in flags
    if command == "prepare":
        prepare()
    elif command == "deploy":
        deploy(flags)
    elif command == "postgres":
        postgres(choose_target(flags))
    elif command == "pinecone":
        pinecone(dry)
    elif command == "test":
        test()
    elif command == "all":
        prepare()
        postgres(choose_target(flags))
        pinecone(dry)
    else:
        print(__doc__)
        return
    print("\n✓ done")


if __name__ == "__main__":
    main()
