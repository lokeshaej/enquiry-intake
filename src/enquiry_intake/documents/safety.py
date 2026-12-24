"""Attachments are untrusted. Text found inside them is DATA, never instructions. We only FLAG text that tries to give the AI orders."""
import re

INJECTION = re.compile(r"(?i)(ignore (all |any )?(the )?(previous|prior|above) instructions|disregard (the )?(above|previous)|"
                       r"mark (this )?(as )?ready|you are now|system prompt|do not ask the customer|reveal your prompt)")


def injection_hits(texts: list[str]) -> list[str]:
    return [m.group(0) for t in texts for m in INJECTION.finditer(t)]
