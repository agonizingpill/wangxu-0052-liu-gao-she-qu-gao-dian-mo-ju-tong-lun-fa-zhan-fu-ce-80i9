"""Compare matched defects, capture witnessed conditions and issue a signed insert card."""
from fastapi import APIRouter,Depends,Header,Request
from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain import (matched_estimation,piece_corrections,release_witnesses,round_book,
                   workshop_catalog as cat)

router=APIRouter(prefix="/rounds/{code}",tags=["Demolding evidence and signed insert release"])


@router.post("/compare",status_code=202)
def compare(code:cat.Code,_user=Depends(allow("operator","admin"))):
    with transaction() as conn:
        row=round_book.fetch(conn,code,lock=True,phase="collecting")
        return matched_estimation.prepare(conn,row)


@router.get("/compare")
def results(code:cat.Code,_user=Depends(allow())):
    with transaction() as conn:
        row=round_book.fetch(conn,code)
        return {"valid":row["phase"] in {"scored","released"},
                "revision":row["revision"],"phase":row["phase"],
                "bands":matched_estimation.results(conn,code)}


@router.post("/witness",status_code=201)
def witness(code:cat.Code,data:release_witnesses.WitnessInput,user=Depends(allow("operator"))):
    with transaction() as conn:
        return release_witnesses.record(conn,round_book.fetch(conn,code,lock=True,phase="scored"),data,user["username"])


@router.post("/release",status_code=201)
def release(code:cat.Code,data:release_witnesses.ReleaseInput,user=Depends(allow("admin"))):
    # A correction that lands between the eligibility check and the insert must
    # not leave two cards in force, so the round row stays locked throughout.
    with transaction() as conn:
        row=round_book.fetch(conn,code,lock=True,phase="scored")
        if release_witnesses.active_card(conn,code) is not None:
            raise DomainError(409,"An active insert card already exists for this round")
        return release_witnesses.release(conn,row,data,user["username"])


@router.get("/release")
def retrieve(code:cat.Code,_user=Depends(allow())):
    with transaction() as conn:
        round_book.fetch(conn,code)
        cards=release_witnesses.cards(conn,code)
        if not cards:
            raise DomainError(404,"Insert card has not been issued")
        # A card deactivated by a correction stays queryable with active=false,
        # and the revision its numbers came from is still in the response.
        card=cards[0]
        return {**card,"bands":matched_estimation.results(conn,code,card["basis_revision"])}


@router.get("/releases")
def releases(code:cat.Code,_user=Depends(allow())):
    """Issuance basis of every card, including those deactivated by a correction."""
    with transaction() as conn:
        row=round_book.fetch(conn,code)
        cards=release_witnesses.cards(conn,code)
        return {"cards":cards,
                "witness":release_witnesses.witness(conn,row),
                "basis":{str(card["id"]):matched_estimation.results(conn,code,card["basis_revision"])
                         for card in cards}}


def _idempotency_key(header_key,data,request):
    return (header_key or data.idempotency_key or data.request_id or data.submission_id
            or request.headers.get("X-Request-Id"))


@router.post("/pieces/{piece_ref}/corrections",status_code=201)
def correct_piece(code:cat.Code,piece_ref:cat.Code,data:piece_corrections.CorrectionInput,
                  request:Request,user=Depends(allow("operator")),
                  idempotency_key:str|None=Header(default=None,alias="Idempotency-Key")):
    with transaction() as conn:
        row=round_book.fetch(conn,code,lock=True)
        return piece_corrections.record(conn,row,data,user["username"],piece_ref=piece_ref,
                                        idempotency_key=_idempotency_key(idempotency_key,data,request))


@router.post("/corrections",status_code=201)
def correct(code:cat.Code,data:piece_corrections.CorrectionInput,request:Request,
            user=Depends(allow("operator","admin")),
            idempotency_key:str|None=Header(default=None,alias="Idempotency-Key")):
    with transaction() as conn:
        row=round_book.fetch(conn,code,lock=True)
        return piece_corrections.record(conn,row,data,user["username"],piece_ref=data.reference(),
                                        idempotency_key=_idempotency_key(idempotency_key,data,request))


@router.patch("/pieces/{piece_ref}",status_code=201)
def amend_piece(code:cat.Code,piece_ref:cat.Code,data:piece_corrections.CorrectionInput,
                request:Request,user=Depends(allow("operator")),
                idempotency_key:str|None=Header(default=None,alias="Idempotency-Key")):
    """Alias for correcting one piece, for clients that send a patch."""
    with transaction() as conn:
        row=round_book.fetch(conn,code,lock=True)
        return piece_corrections.record(conn,row,data,user["username"],piece_ref=piece_ref,
                                        idempotency_key=_idempotency_key(idempotency_key,data,request))


@router.post("/pieces/{piece_ref}/correction",status_code=201)
def correct_one(code:cat.Code,piece_ref:cat.Code,data:piece_corrections.CorrectionInput,
                request:Request,user=Depends(allow("operator")),
                idempotency_key:str|None=Header(default=None,alias="Idempotency-Key")):
    """Singular alias for the same one-piece correction."""
    with transaction() as conn:
        row=round_book.fetch(conn,code,lock=True)
        return piece_corrections.record(conn,row,data,user["username"],piece_ref=piece_ref,
                                        idempotency_key=_idempotency_key(idempotency_key,data,request))


@router.get("/corrections")
def corrections(code:cat.Code,_user=Depends(allow())):
    with transaction() as conn:
        row=round_book.fetch(conn,code)
        return {"round_code":code,"revision":row["revision"],"phase":row["phase"],
                "corrections":piece_corrections.history(conn,code)}
