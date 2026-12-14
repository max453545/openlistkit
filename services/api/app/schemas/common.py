import re
from typing import Annotated

from pydantic import AfterValidator

_EMAIL_RE = re.compile(r"^[^@\s<>()\[\],;:\\\"]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+$")


def validate_email_address(value: str) -> str:
    cleaned = value.strip().lower()
    if len(cleaned) > 320 or not _EMAIL_RE.fullmatch(cleaned):
        raise ValueError("Invalid email address format")
    return cleaned


EmailAddress = Annotated[str, AfterValidator(validate_email_address)]
