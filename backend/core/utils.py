import uuid


def parse_uuid(value):
    """Return a UUID for a query-string value, or None if it is missing/invalid (avoids 500s on bad input)."""
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def parse_date(value):
    import datetime as dt
    try:
        return dt.date.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def iso_date(value):
    """Any common way of writing a date ("21/07/1980", "1980-07-21", "21-07-1980", "21.07.1980", "19800721", "21 Jul 1980",
    or with a time) as "1980-07-21". An empty string if it is not a date. Day-first for slashes, as written in Bhutan."""
    import datetime as dt
    text = str(value or "").strip()
    if not text:
        return ""
    text = text.split("T")[0].split(" 00:")[0].strip() if ("T" in text or " 00:" in text) else text
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d", "%Y%m%d", "%d %b %Y", "%d %B %Y", "%d-%b-%Y"):
        try:
            return dt.datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def mask_id(value, keep=3):
    """An ID with all but its last `keep` characters hidden, for logs: "12345678901" -> "********901". Short values are fully hidden."""
    value = str(value or "").strip()
    if not value:
        return ""
    return "*" * (len(value) - keep) + value[-keep:] if len(value) > keep * 2 else "*" * len(value)


def proper_name(value):
    """A person's name with a capital letter at the start of each word: "dechen LHAM" -> "Dechen Lham". A word that already mixes
    capitals and small letters ("McDonald") is kept, only its first letter is made a capital. Extra spaces are removed."""
    words = []
    for w in str(value or "").split():
        words.append(w.capitalize() if (w.islower() or w.isupper()) else w[0].upper() + w[1:])
    return " ".join(words)
