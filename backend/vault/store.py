"""PostgreSQL roles are provisioned once by a separate administrator."""

import os
import psycopg
from psycopg import sql


def connect():
    url = os.environ["VAULT_DATABASE_URL"]
    if os.getenv("SCAMSHIELD_ENV") == "production":
        try:
            settings = psycopg.conninfo.conninfo_to_dict(url)
            host = settings.get("host", "")
            if (
                not host
                or host.startswith(("/", "@"))
                or "," in host
                or settings.get("service")
                or settings.get("sslmode") != "verify-full"
                or not settings.get("sslrootcert")
            ):
                raise ValueError
        except (ValueError, psycopg.Error):
            raise RuntimeError("Vault database requires verified TLS and a trusted CA") from None
        return psycopg.connect(
            url, sslmode="verify-full", gssencmode="disable", connect_timeout=3, options="-c statement_timeout=4000"
        )
    return psycopg.connect(url, connect_timeout=3, options="-c statement_timeout=4000")


def initialize():
    with connect() as db:
        for role in ("writer", "reader", "retention"):
            # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query --psycopg sql.Identifier/Literal compose safely
            db.execute(
                sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(os.environ[role.upper() + "_PASSWORD"])
                )
            )
        db.execute("""
          REVOKE CREATE ON SCHEMA public FROM PUBLIC;
          CREATE TABLE incidents (
            owner text NOT NULL, incident text NOT NULL, captured timestamptz NOT NULL DEFAULT now(),
            expires timestamptz NOT NULL, body bytea NOT NULL, PRIMARY KEY(owner, incident)
          );
          CREATE INDEX expiry ON incidents(expires);
          GRANT INSERT, SELECT ON incidents TO writer;
          GRANT SELECT ON incidents TO reader;
          GRANT SELECT(expires), DELETE ON incidents TO retention;
          ALTER TABLE incidents ENABLE ROW LEVEL SECURITY;
          CREATE POLICY writing ON incidents FOR INSERT TO writer WITH CHECK (true);
          CREATE POLICY inspecting ON incidents FOR SELECT TO writer USING (true);
          CREATE POLICY viewing ON incidents FOR SELECT TO reader USING (expires>now());
          CREATE POLICY expiring ON incidents FOR SELECT TO retention USING (expires<=now());
          CREATE POLICY purging ON incidents FOR DELETE TO retention USING (expires<=now());
          """)


def purge():
    with connect() as db:
        return db.execute("DELETE FROM incidents WHERE expires<=now()").rowcount


if __name__ == "__main__":
    import sys

    if sys.argv[1:] == ["init"]:
        initialize()
    elif sys.argv[1:] == ["purge"]:
        print(purge())
    else:
        raise SystemExit(2)
