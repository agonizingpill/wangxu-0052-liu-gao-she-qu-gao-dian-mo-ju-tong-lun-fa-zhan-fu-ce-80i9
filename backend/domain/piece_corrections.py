"""Correct a recorded stuck reading and invalidate every result derived from it."""
from pydantic import BaseModel, Field

from core.errors import DomainError
from core.jobs import enqueue
from domain import workshop_catalog as cat


CORRECTABLE_PHASES = {"scored", "released", "queued"}


class CorrectionInput(BaseModel):
    """The replacement stuck reading for one already registered sample piece.

    ``piece_ref`` is optional on routes that carry the reference in the path.
    The identifier fields let a client replay a timed-out submission safely:
    the key may come in the ``Idempotency-Key`` header or in one of these
    body fields, in order of preference.
    """

    stuck: bool = Field(strict=True)
    piece_ref: cat.Code | None = None
    ref: cat.Code | None = None
    sample_ref: cat.Code | None = None
    note: str | None = Field(default=None, min_length=1, max_length=200)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=200)
    request_id: str | None = Field(default=None, min_length=1, max_length=200)
    submission_id: str | None = Field(default=None, min_length=1, max_length=200)

    def reference(self) -> str | None:
        return self.piece_ref or self.ref or self.sample_ref


def _lookup(conn, key):
    if not key:
        return None
    return conn.execute(
        "SELECT * FROM piece_corrections WHERE idempotency_key=%s", (key,)
    ).fetchone()


def _piece(conn, ref):
    return conn.execute("SELECT * FROM trial_pieces WHERE ref=%s", (ref,)).fetchone()



def _round(conn, code):
    return conn.execute(
        "SELECT code, study, dough, phase, revision FROM pressing_rounds WHERE code=%s", (code,)
    ).fetchone()


def _body(conn, correction=None, *, round_row, piece, changed, replayed=False,
          card_deactivated=False):
    body = {
        "changed": changed,
        "replayed": replayed,
        "card_deactivated": card_deactivated,
        "revision": round_row["revision"],
        "phase": round_row["phase"],
        "piece": piece,
        "round": round_row,
        "correction": correction,
        "id": correction["id"] if correction else None,
        "round_code": round_row["code"],
        "piece_ref": piece["ref"],
        "previous_stuck": correction["previous_stuck"] if correction else piece["stuck"],
        "stuck": correction["stuck"] if correction else piece["stuck"],
        "note": correction["note"] if correction else None,
        "corrected_by": correction["corrected_by"] if correction else None,
        "corrected_at": correction["corrected_at"] if correction else None,
        "job_id": correction["job_id"] if correction else None,
        "correction_revision": correction["revision"] if correction else round_row["revision"],
    }
    return body


def _replay(conn, existing, code, *, piece_ref=None, target=None):
    if existing is None:
        raise DomainError(409, "Correction could not be reconciled with an earlier submission")
    if existing["round_code"] != code:
        raise DomainError(409, "Idempotency key was already used by another press round")
    if piece_ref is not None and existing["piece_ref"] != piece_ref:
        raise DomainError(409, "Idempotency key was already used for another sample piece")
    if target is not None and existing["stuck"] != target:
        raise DomainError(409, "Idempotency key was already used for a different reading")
    return _body(conn, existing, round_row=_round(conn, code),
                 piece=_piece(conn, existing["piece_ref"]), changed=False, replayed=True)


def record(conn, row, data, actor, *, piece_ref=None, idempotency_key=None):
    """Apply one correction and queue a fresh comparison of the same readings.

    The original piece row is changed in place, while a correction ledger keeps
    the earlier value. Every result generation is retained: only the newest
    revision may release an insert, and an older queued calculation is refused
    when it wakes up after a newer correction.
    """
    code = row["code"]

    # A timed-out request may arrive again. Replaying the key must not bump the
    # revision, deactivate another card or enqueue another comparison.
    existing = _lookup(conn, idempotency_key)
    if existing is not None:
        return _replay(conn, existing, code, piece_ref=piece_ref or data.reference(),
                       target=data.stuck)

    if row["phase"] not in CORRECTABLE_PHASES:
        raise DomainError(409, "Only a scored, released or recalculating round can be corrected")

    ref = piece_ref or data.reference()
    if not ref:
        raise DomainError(422, "Sample piece reference is required")
    piece = _piece(conn, ref)
    if piece is None:
        raise DomainError(404, "Sample piece not found")
    if piece["round_code"] != code:
        raise DomainError(409, "Sample piece belongs to another press round")

    target = data.stuck
    if piece["stuck"] == target:
        # The correction is already in place, for example when the first
        # attempt committed before its response timed out. Treat it as a no-op
        # rather than manufacturing a second ledger record or revision.
        return _body(conn, None, round_row=row, piece=piece, changed=False)

    revision = row["revision"] + 1
    insert_sql = (
        "INSERT INTO piece_corrections(round_code,piece_ref,previous_stuck,stuck,note,"
        "idempotency_key,corrected_by,revision) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) "
    )
    values = (code, ref, piece["stuck"], target, data.note, idempotency_key, actor, revision)
    if idempotency_key:
        correction = conn.execute(
            insert_sql + "ON CONFLICT (idempotency_key) DO NOTHING RETURNING *", values
        ).fetchone()
        if correction is None:
            # A concurrent request with the same key committed while this one
            # waited for the round lock. Nothing has been changed yet.
            return _replay(conn, _lookup(conn, idempotency_key), code,
                           piece_ref=ref, target=target)
    else:
        correction = conn.execute(insert_sql + "RETURNING *", values).fetchone()

    conn.execute("UPDATE trial_pieces SET stuck=%s WHERE ref=%s", (target, ref))
    conn.execute(
        "UPDATE pressing_rounds SET phase='queued', revision=%s WHERE code=%s", (revision, code)
    )
    # The previous generation stays readable through its revision number, but
    # it can no longer be used to release an insert.
    conn.execute(
        "UPDATE band_posteriors SET superseded_at=now() "
        "WHERE round_code=%s AND superseded_at IS NULL", (code,)
    )
    deactivated = conn.execute(
        "UPDATE insert_releases SET active=false, deactivated_at=now(), deactivated_by=%s, "
        "deactivation_reason=%s WHERE round_code=%s AND active RETURNING id",
        (actor, "Sample piece stuck reading corrected", code),
    ).fetchall()
    job = enqueue(conn, "compare_press_defects", {"code": code, "revision": revision})
    correction = conn.execute(
        "UPDATE piece_corrections SET job_id=%s WHERE id=%s RETURNING *",
        (job["id"], correction["id"]),
    ).fetchone()
    return _body(
        conn, correction, round_row=_round(conn, code), piece=_piece(conn, ref),
        changed=True, card_deactivated=bool(deactivated),
    )


def history(conn, code):
    return conn.execute(
        "SELECT * FROM piece_corrections WHERE round_code=%s ORDER BY id", (code,)
    ).fetchall()
