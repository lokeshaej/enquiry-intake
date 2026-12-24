"""The enquiry status model from the spec as a small state machine. Every change is logged (time, who: AI / rule / person, why)."""
from .domain.models import Status as S

ALLOWED = {
    None:                  {S.EXTRACTED, S.NEEDS_REVIEW, S.DUPLICATE},
    S.EXTRACTED:           {S.READY, S.AWAITING_CUSTOMER, S.NEEDS_REVIEW, S.DUPLICATE},
    S.NEEDS_REVIEW:        {S.EXTRACTED, S.AWAITING_CUSTOMER, S.READY},
    S.AWAITING_CUSTOMER:   {S.EXTRACTED, S.CLOSED_NO_RESPONSE, S.NEEDS_REVIEW},
    S.CLOSED_NO_RESPONSE:  {S.AWAITING_CUSTOMER},
    S.READY:               set(),            # end of this module
    S.DUPLICATE:           set(),            # end, linked to the original
}


class BadTransition(Exception):
    pass


def check_transition(old, new):
    if new == old:
        return
    if new not in ALLOWED.get(old, set()):
        raise BadTransition(f"{old} -> {new} is not allowed")
