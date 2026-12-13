import hashlib
import json
import logging
import re
from datetime import datetime, timezone

from .security import redact


# ponytail: values must not contain spaces; a future `key=%s` with spaces is truncated
# at the first space (never leaked). Switch to quoted values or `extra=` fields if needed.
_KV = re.compile(r"(?<!\S)(\w+)=(\S+)")
_CALL_REF = re.compile(r"[0-9a-f]{8}")


def call_ref(sid: str) -> str:
    return hashlib.sha256(sid.encode()).hexdigest()[:8]


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if "event=" in message:
            # A call_ref digest can hold 4+ digit runs that redact() would mask; it is not PII.
            fields = {
                k: v if k == "call_ref" and _CALL_REF.fullmatch(v) else redact(v) for k, v in _KV.findall(message)
            }
        else:
            fields = {"msg": redact(message)[:500]}
        if record.exc_info and record.exc_info[0] is not None:
            # Class name only: exception messages and tracebacks can echo PII.
            fields.setdefault("error_class", record.exc_info[0].__name__)
        fields["ts"] = datetime.fromtimestamp(record.created, timezone.utc).isoformat()
        fields["level"] = record.levelname
        fields["logger"] = record.name
        return json.dumps(fields, separators=(",", ":"))


def configure() -> None:
    root = logging.getLogger()
    if not any(getattr(h, "_scamshield_json", False) for h in root.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        handler._scamshield_json = True  # type: ignore[attr-defined]  # marker attr keeps configure() idempotent
        root.addHandler(handler)
    logging.getLogger("backend.app").setLevel(logging.INFO)
