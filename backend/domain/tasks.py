"""Dispatch matched Bayesian press evaluation."""
from core.errors import DomainError
from domain.matched_estimation import fit


def run(conn,kind,payload):
    if kind=="compare_press_defects":
        return fit(conn,payload["code"],payload.get("revision"))
    raise DomainError(422,"Unknown demolding comparison task")
