"""Stage 4 (AI): label the mail. The model reads subject, body and an attachment summary together."""
from ..domain.models import Classification
from ..llm import prompts


def run_classify(router, subject: str, sender: str, att_summary: str, text: str) -> Classification:
    user = f"Subject: {subject}\nFrom: {sender}\nAttachments:\n{att_summary or '(none)'}\n\n{text}"
    return router.structured("classify", Classification, prompts.CLASSIFY, user)
