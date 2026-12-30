"""Make text from a specification, an API or a model safe to show."""


def one_line(text: str, limit: int = 200) -> str:
    """Return text on one line, without control characters.

    Terminal escape codes, line breaks and invisible characters from outside must
    not reach a terminal or generated source code.
    """
    line = " ".join(text.split())
    clean = "".join(character for character in line if character.isprintable())
    return clean if len(clean) <= limit else f"{clean[: limit - 1]}…"
