"""Check the actual clean insert and observe the established release timing."""
from pydantic import BaseModel,Field
from core.errors import DomainError
from domain import matched_estimation,study_registry,workshop_catalog as cat


class WitnessInput(BaseModel):
    dough:cat.Code
    mold:cat.Code
    photo_ref:cat.Code
    actual_seconds:int=Field(ge=1,le=180,strict=True)
    clean_face:bool


class ReleaseInput(BaseModel):
    card_ref:cat.Code


def record(conn,row,data,actor):
    study=study_registry.study(conn,row["study"])
    if (row["dough"],study["alternative"])!=(data.dough,data.mold):
        raise DomainError(409,"Release witness needs the same dough seal and candidate insert")
    return conn.execute(
        "INSERT INTO press_witnesses(round_code,photo_ref,actual_seconds,clean_face,observed_by) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING *",(row["code"],data.photo_ref,data.actual_seconds,data.clean_face,actor),
    ).fetchone()


def witness(conn,row):
    """The one independently observed demolding that a card can be signed on."""
    return conn.execute("SELECT * FROM press_witnesses WHERE round_code=%s",(row["code"],)).fetchone()


def eligible(conn,row,proof):
    study=study_registry.study(conn,row["study"])
    if proof is None or not proof["clean_face"] or abs(proof["actual_seconds"]-study["release_seconds"])>2:
        raise DomainError(409,"Release needs independently witnessed clean insert and actual demolding timing")
    if row["phase"]!="scored":
        raise DomainError(409,"Only a currently scored round can release an insert")
    bands=matched_estimation.results(conn,row["code"],row["revision"])
    if not bands or min(item["wins_probability"] for item in bands)<.80:
        raise DomainError(409,"Candidate improvement is not established in every enrolled mass band")


def release(conn,row,data,actor):
    code=row["code"]
    proof=witness(conn,row)
    eligible(conn,row,proof)
    card=conn.execute(
        "INSERT INTO insert_releases(round_code,card_ref,released_by,revision,basis_revision,active) "
        "VALUES (%s,%s,%s,%s,%s,true) RETURNING *",
        (code,data.card_ref,actor,row["revision"],row["revision"]),
    ).fetchone()
    conn.execute("UPDATE pressing_rounds SET phase='released' WHERE code=%s",(code,))
    return card


def active_card(conn,code):
    return conn.execute(
        "SELECT * FROM insert_releases WHERE round_code=%s AND active",(code,)
    ).fetchone()


def cards(conn,code):
    """Every card ever issued, newest first; inactive cards keep their basis."""
    return conn.execute(
        "SELECT * FROM insert_releases WHERE round_code=%s ORDER BY id DESC",(code,)
    ).fetchall()

