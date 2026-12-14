import re
import unicodedata

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]")


def _clean_token(value: str) -> str:
    norm = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    return _NON_ALNUM_RE.sub("", norm.lower().strip())


def split_full_name(full_name: str) -> tuple[str, str]:
    parts = [p for p in full_name.strip().split() if p]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], parts[-1]


def permute_emails(first_name: str, last_name: str, domain: str) -> list[str]:
    clean_domain = domain.strip().lower().lstrip("@")
    if not clean_domain or "." not in clean_domain:
        return []

    first = _clean_token(first_name)
    last = _clean_token(last_name)
    if not first and not last:
        return []

    candidates: list[str] = []
    if first and last:
        candidates.extend(
            [
                f"{first}.{last}@{clean_domain}",
                f"{first}@{clean_domain}",
                f"{first[0]}{last}@{clean_domain}",
                f"{first}_{last}@{clean_domain}",
                f"{first}{last[0]}@{clean_domain}",
                f"{last}@{clean_domain}",
            ]
        )
    elif first:
        candidates.append(f"{first}@{clean_domain}")
    else:
        candidates.append(f"{last}@{clean_domain}")

    deduped: list[str] = []
    seen: set[str] = set()
    for email in candidates:
        if email not in seen:
            seen.add(email)
            deduped.append(email)
    return deduped
