"""Append to the audit log.

Rows go through hj_audit_head() / hj_audit_append() (hajiri.core.audit_chain): the chain lock is taken before the row's
id is drawn, the audit_log_chain trigger still fills in prev_hash and row_hash byte for byte as before, and the row
carries a keyed MAC chained to the previous one."""
import json
from typing import Any

from hajiri.core.audit_chain import SQL_NULL, append

_UNSET: Any = object()


def _plain(value: Any):
    """What the TS code stored: JSON.stringify of the value (here json.dumps with str() for dates, UUIDs, Decimals).
    An explicit None is the JSON null, not SQL NULL."""
    if value is _UNSET:
        return SQL_NULL
    return json.loads(json.dumps(value, default=str))


def audit(action: str, table: str, *, actor_id: str | None = None, row_id: str | None = None,
          before: Any = _UNSET, after: Any = _UNSET, using: str = 'default') -> int:
    """Call inside the same transaction as the mutation (the chain lock is held until it ends). Values are stored as
    jsonb, so key order does not matter. Returns the new row's id."""
    return append(action=action, table=table, actor_id=actor_id, row_id=None if row_id is None else str(row_id),
                  before=_plain(before), after=_plain(after), using=using)
