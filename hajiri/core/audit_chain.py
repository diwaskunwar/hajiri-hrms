"""
The keyed audit chain.

Each audit row written through hj_audit_append carries row_mac = 'k<v>:' + HMAC-SHA256 under the audit-MAC subkey of
data key version v, over a canonical encoding of: the previous row's link (its MAC, or 'h:' + its unkeyed hash for a row
from before the cut-over), the timestamp in UTC with microseconds, actor, action, table, row id, before and after. The
database never holds the key, so a database superuser who rewrites rows and recomputes the unkeyed hashes still breaks
the MACs; the nightly anchor (a file and/or an e-mail outside the database) catches a truncated tail.

verify_chain() walks the whole log: links and unkeyed hashes as the trigger computes them, MACs from the cut-over on,
accepting only the historical forks recorded at cut-over and rows an operator accepted.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db import connections, transaction

from hajiri.core.crypto import KeyVersionError, Keyring, field_cipher

log = logging.getLogger('hajiri.audit')

GENESIS = '0' * 64
MAC_RE = re.compile(r'^k(\d{1,3}):([0-9a-f]{64})$')
DOMAIN = 'hajiri-audit/1'
ACCEPT_ACTION = 'accept_chain_fault'    # the audit row that confirms an operator's acceptance of a reported row
SQL_NULL: Any = object()      # a before/after column that is SQL NULL, as opposed to the JSON null
#: The unkeyed row hash exactly as the audit_log_chain trigger computes it (0001_schema.sql), for the verifier.
UNKEYED_HASH_SQL = ("encode(sha256(convert_to(prev_hash || '|' || occurred_at::text || '|' || coalesce(actor_id::text, '') "
                    "|| '|' || action || '|' || table_name || '|' || coalesce(row_id, '') || '|' || "
                    "coalesce(before::text, '') || '|' || coalesce(after::text, ''), 'UTF8')), 'hex')")


# ---------------------------------------------------------------- canonical encoding

def _number(v) -> str:
    d = Decimal(repr(v)) if isinstance(v, float) else Decimal(v)
    if not d.is_finite():
        raise ValueError('audit values must be finite numbers')
    s = format(d.normalize(), 'f')
    return '0' if s in ('-0', '0') else s


def canonical(v: Any) -> str:
    """One text per JSON value, whichever way it was produced: keys sorted, no spaces, numbers as normalised decimals
    (so 2.0 written by Python and 2 read back from jsonb, or 1e16 and 10000000000000000, encode alike)."""
    if v is None:
        return 'null'
    if v is True:
        return 'true'
    if v is False:
        return 'false'
    if isinstance(v, (int, float, Decimal)):
        return _number(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, (list, tuple)):
        return '[' + ','.join(canonical(x) for x in v) + ']'
    if isinstance(v, dict):
        return '{' + ','.join(json.dumps(str(k), ensure_ascii=False) + ':' + canonical(v[k])
                              for k in sorted(v, key=str)) + '}'
    raise TypeError(f'not a JSON value: {type(v).__name__}')


def timestamp(at: datetime) -> str:
    return at.astimezone(timezone.utc).isoformat(timespec='microseconds')


def link(row_hash: str | None, row_mac: str | None) -> str:
    """What the next row's MAC commits to about this one: its MAC, or for a row with none (written before the cut-over)
    its unkeyed hash, so the keyed chain continues the historical one; the zero hash before the first row."""
    return row_mac if row_mac else 'h:' + (row_hash or GENESIS)


def _actor(actor_id) -> str | None:
    return None if actor_id is None else str(uuid.UUID(str(actor_id)))


def message(prev: str, occurred_at: datetime, actor_id, action: str, table: str, row_id: str | None,
            before: Any, after: Any) -> bytes:
    tag = (lambda v: [] if v is SQL_NULL else [v])  # noqa: E731  SQL NULL and JSON null differ
    return canonical([DOMAIN, prev, timestamp(occurred_at), _actor(actor_id), action, table, row_id,
                      tag(before), tag(after)]).encode('utf-8')


def compute_mac(ring: Keyring, version: int, msg: bytes) -> str:
    return f'k{version}:' + hmac.new(ring.subkey('audit-mac', version), msg, hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- writing

#: The head the connection last saw, kept on the Django connection: a later row in the same transaction then needs one
#: round trip, not two. hj_audit_append checks it (head and transaction) and hands back the real head when it is stale.
_HEAD = '_hajiri_audit_head'


def append(*, action: str, table: str, actor_id=None, row_id: str | None = None, before: Any = SQL_NULL,
           after: Any = SQL_NULL, using: str = 'default') -> int:
    """Append one row through hj_audit_head() / hj_audit_append() (the only way the least-privileged roles can). Joins
    the caller's transaction; the chain lock is held until it ends."""
    from psycopg.types.json import Jsonb
    ring = field_cipher()
    actor = _actor(actor_id)
    conn = connections[using]
    values = [actor, action, table, row_id, None if before is SQL_NULL else Jsonb(before),
              None if after is SQL_NULL else Jsonb(after)]
    with transaction.atomic(using=using, savepoint=False), conn.cursor() as cur:
        head = getattr(conn, _HEAD, None)
        if head is None:
            cur.execute('SELECT head_id, head_hash, head_mac, db_now FROM public.hj_audit_head()')
            head = cur.fetchone()
        for _ in range(2):      # the second attempt computes against the head the first one returned, under the lock
            head_id, head_hash, head_mac, at = head
            mac = compute_mac(ring, ring.active, message(link(head_hash, head_mac), at, actor, action, table, row_id,
                                                         before, after))
            cur.execute('SELECT new_id, head_id, head_hash, head_mac, db_now '
                        'FROM public.hj_audit_append(%s, %s, %s, %s, %s, %s, %s, %s, %s)', [head_id, at, *values, mac])
            new_id, *head = cur.fetchone()
            setattr(conn, _HEAD, tuple(head))
            if new_id is not None:
                return new_id
    raise RuntimeError('the audit chain head moved while the chain lock was held')


# ---------------------------------------------------------------- verifying

@dataclass
class ChainReport:
    checked: int = 0
    head_id: int | None = None
    head_link: str | None = None
    cutover_id: int | None = None
    accepted: int = 0
    unverifiable: int = 0
    problem_count: int = 0
    problems: list[dict] = field(default_factory=list)
    anchor: dict | None = None

    @property
    def ok(self) -> bool:
        return self.problem_count == 0

    def problem(self, audit_id: int | None, kind: str, detail: str) -> None:
        self.problem_count += 1
        if len(self.problems) < 100:
            self.problems.append({'id': audit_id, 'kind': kind, 'detail': detail})

    def as_dict(self) -> dict:
        return {'ok': self.ok, 'checked': self.checked, 'headId': self.head_id, 'cutoverId': self.cutover_id,
                'accepted': self.accepted, 'unverifiable': self.unverifiable, 'problemCount': self.problem_count,
                'problems': self.problems, 'anchor': self.anchor}


def _loads(text: str | None) -> Any:
    return SQL_NULL if text is None else json.loads(text)


def verify_chain(*, using: str = 'default', from_id: int | None = None, batch: int = 2000,
                 ring: Keyring | None = None, anchor_file: str | None = None) -> ChainReport:
    """Check every row after `from_id` (all by default): each links to the row before it, its unkeyed hash is the
    trigger's, and from the cut-over on it carries a valid MAC. Rows recorded as forks at cut-over, or accepted by an
    operator, are reported as accepted instead; an operator's acceptance counts only once a later row with a valid MAC
    confirms it (verify_audit_chain --accept writes both), so database access alone cannot accept a row. MACs under a
    key version no longer configured are counted as unverifiable, not as problems."""
    ring = ring or field_cipher()
    rep = ChainReport()
    conn = connections[using]
    with transaction.atomic(using=using), conn.cursor() as cur:
        cur.execute("SET LOCAL TIME ZONE 'UTC'")
        cur.execute("SELECT audit_id FROM public.audit_chain_checkpoint WHERE kind = 'cutover' ORDER BY id DESC LIMIT 1")
        row = cur.fetchone()
        rep.cutover_id = row[0] if row else None
        prev_hash, prev_link, after = GENESIS, link(None, None), 0
        held: dict[int, list] = {}          # accepted by an operator, waiting for the MAC-protected confirmation
        confirmed: set[int] = set()
        if from_id:
            cur.execute('SELECT id, row_hash, row_mac FROM public.audit_log WHERE id <= %s ORDER BY id DESC LIMIT 1',
                        [from_id])
            seed = cur.fetchone()
            if seed:
                after, prev_hash, prev_link = seed[0], seed[1], link(seed[1], seed[2])
        while True:
            cur.execute('SELECT id, occurred_at, actor_id, action, table_name, row_id, before::text, after::text, '
                        f'prev_hash, row_hash, row_mac, row_hash = {UNKEYED_HASH_SQL} '
                        'FROM public.audit_log WHERE id > %s ORDER BY id LIMIT %s', [after, batch])
            rows = cur.fetchall()
            if not rows:
                break
            cur.execute("SELECT audit_id, kind FROM public.audit_chain_checkpoint WHERE kind IN ('fork', 'accepted') "
                        'AND audit_id BETWEEN %s AND %s', [rows[0][0], rows[-1][0]])
            forks, accepted = set(), set()
            for audit_id, kind in cur.fetchall():
                (forks if kind == 'fork' else accepted).add(audit_id)
            for (rid, at, actor, action, table, row_id, before, aft, p_hash, r_hash, r_mac, hash_ok) in rows:
                rep.checked += 1
                faults = []
                if p_hash != prev_hash:
                    faults.append(('link', 'does not link to the row before it'))
                if not hash_ok:
                    faults.append(('hash', 'its unkeyed hash does not match its content'))
                if r_mac:
                    m = MAC_RE.match(r_mac)
                    if not m:
                        faults.append(('mac', 'malformed MAC'))
                    else:
                        version = int(m.group(1))
                        try:
                            want = compute_mac(ring, version, message(prev_link, at, actor, action, table, row_id,
                                                                      _loads(before), _loads(aft)))
                        except KeyVersionError:
                            rep.unverifiable += 1
                        else:
                            if not hmac.compare_digest(want, r_mac):
                                faults.append(('mac', 'its MAC does not match (content or chain rewritten)'))
                elif rep.cutover_id is not None and rid > rep.cutover_id:
                    faults.append(('unsigned', 'written after the cut-over without a MAC (not through hj_audit_append)'))
                if faults:
                    if rid in forks:
                        rep.accepted += 1
                    elif rid in accepted:
                        held[rid] = faults
                    else:
                        for kind, detail in faults:
                            rep.problem(rid, kind, detail)
                elif r_mac and action == ACCEPT_ACTION and table == 'audit_log' and (row_id or '').isdigit():
                    confirmed.add(int(row_id))
                prev_hash, prev_link = r_hash, link(r_hash, r_mac)
            after = rows[-1][0]
            rep.head_id, rep.head_link = after, prev_link
        for rid, faults in sorted(held.items()):
            if rid in confirmed:
                rep.accepted += 1
            else:
                for kind, detail in faults:
                    rep.problem(rid, kind, detail)
                rep.problem(rid, 'acceptance', 'accepted without the MAC-protected confirmation verify_audit_chain '
                                               '--accept writes')
        _check_anchor(cur, rep, anchor_file if anchor_file is not None else settings.AUDIT_ANCHOR_FILE)
    return rep


# ---------------------------------------------------------------- anchors (outside the database)

def last_anchor(path: str) -> dict | None:
    """The newest anchor line of the file, None when there is none."""
    try:
        with open(path, 'rb') as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 65536))
            lines = [ln for ln in f.read().decode('utf-8', 'replace').splitlines() if ln.strip()]
    except FileNotFoundError:
        return None
    for ln in reversed(lines):
        try:
            return json.loads(ln)
        except ValueError:
            continue
    return None


def _check_anchor(cur, rep: ChainReport, path: str) -> None:
    if not path:
        return
    try:
        a = last_anchor(path)
    except OSError as e:
        rep.problem(None, 'anchor', f'cannot read the anchor file: {type(e).__name__}')
        return
    if not a:
        return
    cur.execute('SELECT row_hash, row_mac FROM public.audit_log WHERE id = %s', [a.get('headId')])
    row = cur.fetchone()
    rep.anchor = {'headId': a.get('headId'), 'at': a.get('at')}
    if row is None:
        rep.problem(a.get('headId'), 'anchor', f"the row anchored on {a.get('at')} is gone (the log was cut short)")
    elif (row[0], row[1]) != (a.get('rowHash'), a.get('rowMac')):
        rep.problem(a.get('headId'), 'anchor', f"the row anchored on {a.get('at')} has changed")


def head(using: str = 'default') -> dict:
    with connections[using].cursor() as cur:
        cur.execute('SELECT id, row_hash, row_mac, occurred_at FROM public.audit_log ORDER BY id DESC LIMIT 1')
        row = cur.fetchone()
        cur.execute('SELECT count(*) FROM public.audit_log')
        count = cur.fetchone()[0]
    if not row:
        return {'headId': None, 'rowHash': None, 'rowMac': None, 'occurredAt': None, 'rows': 0}
    return {'headId': row[0], 'rowHash': row[1], 'rowMac': row[2], 'occurredAt': timestamp(row[3]), 'rows': count}


def write_anchor(now: datetime, *, using: str = 'default', path: str | None = None,
                 emails: list[str] | None = None) -> dict | None:
    """Record today's head outside the database: a JSON line appended to AUDIT_ANCHOR_FILE and/or an e-mail digest to
    AUDIT_ANCHOR_EMAILS ('admins' for the administrators' own addresses). None when neither is configured."""
    path = settings.AUDIT_ANCHOR_FILE if path is None else path
    emails = settings.AUDIT_ANCHOR_EMAILS if emails is None else emails
    if not path and not emails:
        return None
    a = {'at': timestamp(now), **head(using)}
    if path:
        with open(path, 'a', encoding='utf-8') as f:
            f.write(json.dumps(a, sort_keys=True) + '\n')
            f.flush()
            os.fsync(f.fileno())
    if emails:
        body = (f"Hajiri audit log head on {a['at']}:\n\n  row id  {a['headId']}\n  rows    {a['rows']}\n"
                f"  hash    {a['rowHash']}\n  MAC     {a['rowMac']}\n\nKeep this e-mail. If a later check finds this row "
                'missing or changed, the audit log was cut short or rewritten.')
        _email(emails, 'audit.anchor', f"Audit log anchor {a['at'][:10]}", body, a)
    return a


def _admin_recipients() -> list[tuple[str | None, str]]:
    """(company id, user id) of who hears about install-wide security matters: the platform admins when one group holds
    every company, otherwise each company's administrators."""
    from hajiri.core.companies import platform_admin_ids
    from hajiri.db.models import AppUser, Company
    from hajiri.notifications.service import user_ids_with_role
    ids = platform_admin_ids()
    if ids:
        # Install-wide on purpose: install security alerts go to the platform administrators.
        return [(str(c) if c else None, str(u)) for u, c in AppUser.objects.filter(pk__in=ids).values_list('id', 'company_id')]
    out = []
    for cid in Company.objects.values_list('id', flat=True):
        out += [(str(cid), uid) for uid in user_ids_with_role(str(cid), 'admin')]
    return out


def _email(emails: list[str], template: str, title: str, body: str, payload: dict) -> int:
    from hajiri.db.models import NotificationOutbox
    from hajiri.notifications.service import notify
    n = 0
    for addr in emails:
        if addr == 'admins':
            for cid, uid in _admin_recipients():
                notify(company_id=cid, user_id=uid, template=template, title=title, body=body, payload=payload,
                       channels=('email',))
                n += 1
        else:
            NotificationOutbox.objects.create(company_id=None, user_id=None, channel='email', template=template,
                                              title=title, body=body, payload=json.loads(json.dumps(payload)),
                                              status='queued', to_email=addr)
            n += 1
    return n


# ---------------------------------------------------------------- alerts

def raise_alert(kind: str, detail: dict, using: str = 'default') -> int:
    """Record a security alert (SECURITY DEFINER: the runtime role cannot insert one directly, nor remove one)."""
    from psycopg.types.json import Jsonb
    with connections[using].cursor() as cur:
        cur.execute('SELECT public.hj_security_alert(%s, %s)', [kind, Jsonb(json.loads(json.dumps(detail, default=str)))])
        return cur.fetchone()[0]


def privilege_drift(using: str = 'default') -> list[str]:
    """What the role the application serves with may do beyond each table's decision (hajiri.db.privileges): more than
    the narrower grant of the audit, punch and other append-only tables, or TRUNCATE on any table (a GRANT carries no
    object identity, so the DDL alerts cannot see one). Tables that do not exist are skipped. Only meaningful with the
    least-privileged roles."""
    from hajiri.db.privileges import FULL, NARROWER
    checks = [(f'public.{t}', p) for t, allowed in sorted(NARROWER.items())
              for p in ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE') if p not in allowed]
    checks += [(f'public.{t}', 'TRUNCATE') for t in sorted(FULL)]
    with connections[using].cursor() as cur:
        cur.execute('SELECT ' + ', '.join(f"coalesce(has_table_privilege(current_user, to_regclass('{t}'), '{p}'), false)"
                                          for t, p in checks))
        allowed = cur.fetchone()
        cur.execute("SELECT rolsuper OR EXISTS (SELECT 1 FROM pg_class WHERE relname = 'audit_log' "
                    'AND relowner = pg_roles.oid) FROM pg_roles WHERE rolname = current_user')
        owner = cur.fetchone()[0]
    out = [f'{p} on {t}' for (t, p), ok in zip(checks, allowed) if ok]
    return (['the application serves as the schema owner or a superuser'] if owner else []) + out


def notify_alerts(now: datetime | None = None, *, using: str = 'default', limit: int = 50) -> int:
    """Tell the administrators about new security alerts, one notification per run, and mark them notified."""
    from hajiri.db.models import SecurityAlert
    from hajiri.notifications.service import notify
    with transaction.atomic(using=using):
        rows = list(SecurityAlert.objects.using(using).filter(notified_at__isnull=True).order_by('id')
                    .select_for_update(skip_locked=True)[:limit])
        if not rows:
            return 0
        lines = []
        for a in rows:
            what = ' '.join(x for x in (a.command_tag, a.object_identity) if x) or json.dumps(a.detail or {})[:300]
            lines.append(f'- {timestamp(a.occurred_at)} {a.kind}: {what} (database role {a.actor or "?"})')
        title = f'Security alert: {len(rows)} event(s) on the audit or punch tables'
        body = ('The database recorded the following. Each needs an explanation (an upgrade, maintenance) or an '
                'investigation:\n' + '\n'.join(lines))
        payload = {'alertIds': [a.id for a in rows]}
        for cid, uid in _admin_recipients():
            notify(company_id=cid, user_id=uid, template='security.alert', title=title, body=body, payload=payload,
                   channels=('email',))
        extra = [e for e in settings.AUDIT_ANCHOR_EMAILS if e != 'admins']
        if extra:
            _email(extra, 'security.alert', title, body, payload)
        SecurityAlert.objects.using(using).filter(pk__in=[a.id for a in rows]).update(notified_at=now or _now())
        log.error('%s\n%s', title, '\n'.join(lines))
        return len(rows)


def _now() -> datetime:
    from hajiri.core.clock import now
    return now()


def nightly(now: datetime, *, using: str = 'default') -> dict:
    """The daily job: verify the whole chain, check the runtime role's privileges, anchor the head outside the
    database. Findings become security alerts (and so notifications)."""
    rep = verify_chain(using=using)
    out = {'verified': rep.as_dict()}
    if not rep.ok:
        raise_alert('audit_chain', {'problemCount': rep.problem_count, 'problems': rep.problems[:20],
                                    'headId': rep.head_id}, using)
    if settings.DATABASE_SEPARATE_ROLES.get('owner'):
        drift = privilege_drift(using)
        out['privilegeDrift'] = drift
        if drift:
            raise_alert('privileges', {'role': connections[using].settings_dict['USER'], 'mayAlso': drift}, using)
    try:
        out['anchor'] = write_anchor(now, using=using)
    except OSError as e:
        raise_alert('audit_anchor', {'error': f'{type(e).__name__}: {e}'}, using)
        out['anchor'] = {'error': type(e).__name__}
    return out
