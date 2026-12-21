"""One-time synthetic lab provisioning. Run from the repo root. Never use production credentials."""

import json
import secrets
from pathlib import Path
from .crypto import provision


def main():
    root = Path(".vault-local")
    root.mkdir(mode=0o700, exist_ok=False)
    password = secrets.token_hex(32).encode()
    (root / "keypass").write_bytes(password)
    (root / "trust").mkdir()
    registry = provision(root / "keys", password)
    (root / "trust/registry.json").write_text(json.dumps(registry))
    tokens = {role: secrets.token_hex(32) for role in ("postgres", "writer", "reader", "retention")}

    def write(name, **values):
        path = root / (name + ".env")
        path.write_text("".join(f"{k}={v}\n" for k, v in values.items()))
        path.chmod(0o600)

    def dsn(role):
        return f"postgresql://{role}:{tokens[role]}@db/postgres"

    write("db", POSTGRES_PASSWORD=tokens["postgres"])
    write(
        "init",
        VAULT_DATABASE_URL=dsn("postgres"),
        **{role.upper() + "_PASSWORD": key for role, key in tokens.items() if role != "postgres"},
    )
    access = secrets.token_hex(32)
    (root / "access.txt").write_text(access)
    (root / "access.txt").chmod(0o600)
    write("reader", VAULT_DATABASE_URL=dsn("reader"), VAULT_OWNER="lab", VAULT_ACCESS_TOKEN=access)
    write("writer", VAULT_DATABASE_URL=dsn("writer"), VAULT_OWNER="lab", VAULT_RETENTION_HOURS=24)
    write("retention", VAULT_DATABASE_URL=dsn("retention"))


if __name__ == "__main__":
    main()
