"""Score every gram band as a same-round one-to-one comparison."""
from core.errors import DomainError
from core.jobs import enqueue
from domain import beta_defects,round_book,study_registry,tray_samples


def matching(conn,row):
    observed={(s["band"],s["arm"]):s for s in tray_samples.counts(conn,row["code"])}
    for band in study_registry.bands(conn,row["study"]):
        key=band["code"]
        baseline=observed.get((key,"baseline"))
        candidate=observed.get((key,"candidate"))
        if not baseline or not candidate or min(baseline["total"],candidate["total"])<8:
            raise DomainError(409,f"Mass band {key} needs at least eight same-dough baseline and candidate pieces")
        yield key,baseline,candidate


def prepare(conn,row):
    list(matching(conn,row))
    conn.execute("UPDATE pressing_rounds SET phase='queued' WHERE code=%s",(row["code"],))
    return enqueue(conn,"compare_press_defects",{"code":row["code"],"revision":row["revision"]})


def latest_revision(conn,code):
    row=conn.execute("SELECT revision FROM pressing_rounds WHERE code=%s",(code,)).fetchone()
    return row["revision"] if row is not None else None


def fit(conn,code,revision=None):
    """Score exactly one generation of the readings.

    A job carries the revision it was queued for. If a later correction has
    already moved the round on, this older calculation is discarded: it must
    neither overwrite the newest results nor make the round signable again.
    """
    row=round_book.fetch(conn,code,lock=True)
    expected=0 if revision is None else revision
    if row["revision"]!=expected:
        return {"skipped":"superseded","revision":row["revision"],"expected_revision":expected}
    existing=conn.execute(
        "SELECT 1 FROM band_posteriors WHERE round_code=%s AND revision=%s LIMIT 1",
        (code,expected),
    ).fetchone()
    if existing is not None:
        # A delivered job can be retried. Re-running the same generation must
        # neither recompute nor disturb a round that this result already moved
        # on to signed or released.
        if row["phase"]=="queued":
            conn.execute("UPDATE pressing_rounds SET phase='scored' WHERE code=%s",(code,))
        return {"replayed":True,"bands":results(conn,code,expected)}
    if row["phase"]!="queued":
        return {"skipped":"superseded","revision":row["revision"],"expected_revision":expected}
    for band,base,test in matching(conn,row):
        wins,predictive=beta_defects.compare(base,test)
        conn.execute(
            "INSERT INTO band_posteriors(round_code,study,band,wins_probability,baseline_n,candidate_n,"
            "baseline_stuck,candidate_stuck,predicted_clean_run,revision) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (code,row["study"],band,wins,base["total"],test["total"],base["stuck"],test["stuck"],predictive,expected),
        )
    conn.execute("UPDATE pressing_rounds SET phase='scored' WHERE code=%s",(code,))
    return {"bands":results(conn,code,expected)}


def results(conn,code,revision=None):
    if revision is None:
        revision=latest_revision(conn,code)
    if revision is None:
        return []
    # Keep this projection serialisable for the worker's JSON result column.
    return conn.execute(
        "SELECT round_code,study,band,wins_probability,baseline_n,candidate_n,"
        "baseline_stuck,candidate_stuck,predicted_clean_run,revision,"
        "(superseded_at IS NOT NULL) AS superseded "
        "FROM band_posteriors WHERE round_code=%s AND revision=%s ORDER BY band",
        (code,revision),
    ).fetchall()
