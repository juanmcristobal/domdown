"""Optional SentenceX adapter with verified Python-character boundaries."""

from __future__ import annotations

import re
from collections.abc import Mapping


class SentenceSegmentationError(RuntimeError):
    """Raised when SentenceX cannot be imported or its output cannot be aligned."""


def ensure_sentencex_available() -> None:
    """Load the optional package on demand, with an actionable installation hint."""

    try:
        import sentencex  # noqa: F401
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise ImportError(
            "Sentence segmentation requires the optional dependency. Install it with `pip install domdown[sentencex]`."
        ) from exc


def normalize_language(language: str | None) -> tuple[str, str]:
    """Return a SentenceX primary language code and its source label.

    Missing metadata uses a documented deterministic English fallback. BCP-47
    region/script subtags and underscore-separated variants are reduced to
    their primary language (``en-US`` -> ``en``).
    """

    if language is None or not language.strip():
        return "en", "fallback"
    primary = language.strip().replace("_", "-").split("-", 1)[0].lower()
    if not re.fullmatch(r"[a-z]{2,3}", primary):
        raise ValueError(
            f"Unsupported language identifier {language!r}; expected a BCP-47 language tag."
        )
    return primary, "metadata"


def sentence_ranges(
    text: str,
    language: str,
    protected_link_ranges: list[tuple[int, int]] | None = None,
    protected_inline_ranges: list[tuple[int, int]] | None = None,
    *,
    split_multi_sentence_quotes: bool = False,
) -> list[dict[str, int]]:
    """Get validated [start, end) Python Unicode offsets for each sentence."""

    ensure_sentencex_available()
    import sentencex

    segmentation_text = _protect_structured_punctuation(
        text, protected_link_ranges or [], protected_inline_ranges or []
    )
    boundaries = sentencex.get_sentence_boundaries(language, segmentation_text)
    if split_multi_sentence_quotes:
        boundaries = _split_multi_sentence_quotations(
            segmentation_text,
            language,
            boundaries,
            [*(protected_link_ranges or []), *(protected_inline_ranges or [])],
            sentencex,
        )
    ranges: list[dict[str, int]] = []
    previous_end = 0
    for boundary in boundaries:
        if not isinstance(boundary, Mapping):
            raise SentenceSegmentationError(
                "SentenceX returned a boundary with an unexpected shape."
            )
        start = boundary.get("start_index")
        end = boundary.get("end_index")
        sentence = boundary.get("text")
        if (
            not isinstance(start, int)
            or not isinstance(end, int)
            or not isinstance(sentence, str)
        ):
            raise SentenceSegmentationError(
                "SentenceX returned invalid sentence offsets."
            )
        if (
            start < previous_end
            or end < start
            or end > len(text)
            or segmentation_text[start:end] != sentence
        ):
            raise SentenceSegmentationError(
                "SentenceX offsets did not align exactly with the original paragraph text."
            )
        previous_end = end

        # SentenceX includes the whitespace after a boundary in its segment.
        # Keep that text in the paragraph and leave it in the gap between spans.
        sentence_start, sentence_end = start, end
        while sentence_start < sentence_end and text[sentence_start].isspace():
            sentence_start += 1
        while sentence_end > sentence_start and text[sentence_end - 1].isspace():
            sentence_end -= 1
        if sentence_start < sentence_end:
            ranges.append({"start": sentence_start, "end": sentence_end})

    if text.strip() and not ranges:
        raise SentenceSegmentationError(
            "SentenceX returned no alignable sentence ranges for non-empty text."
        )
    return ranges


def _split_multi_sentence_quotations(
    text: str,
    language: str,
    boundaries: list[Mapping[str, object]],
    protected_ranges: list[tuple[int, int]],
    sentencex: object,
) -> list[Mapping[str, object]]:
    """Recover clear internal sentence boundaries inside double quotations.

    SentenceX can treat a multi-sentence quotation and its following reporting
    clause as one sentence. Ask the same segmenter to analyze each paired quote
    body independently, then apply only its validated internal boundaries to
    the enclosing result. Quotes overlapping known URLs or inline code remain
    untouched. This is deliberately not a punctuation-based splitter.
    """
    quote_pairs = (("“", "”"), ("„", "“"), ("«", "»"), ('"', '"'))
    split_points: set[int] = set()
    claimed: list[tuple[int, int]] = []
    for opening, closing in quote_pairs:
        cursor = 0
        while cursor < len(text):
            start = text.find(opening, cursor)
            if start < 0:
                break
            end = text.find(closing, start + len(opening))
            if end < 0:
                break
            quote_end = end + len(closing)
            if any(
                start < prev_end and quote_end > prev_start
                for prev_start, prev_end in claimed
            ):
                cursor = quote_end
                continue
            if any(
                start < protected_end and quote_end > protected_start
                for protected_start, protected_end in protected_ranges
            ):
                cursor = quote_end
                continue
            body_start = start + len(opening)
            body = text[body_start:end]
            try:
                inner = sentencex.get_sentence_boundaries(language, body)
            except Exception:
                cursor = quote_end
                continue
            if len(inner) > 1:
                valid = True
                local_starts = []
                last_end = 0
                for item in inner:
                    if not isinstance(item, Mapping):
                        valid = False
                        break
                    part_start = item.get("start_index")
                    part_end = item.get("end_index")
                    part_text = item.get("text")
                    if (
                        not isinstance(part_start, int)
                        or not isinstance(part_end, int)
                        or not isinstance(part_text, str)
                        or part_start < last_end
                        or part_end < part_start
                        or part_end > len(body)
                        or body[part_start:part_end] != part_text
                    ):
                        valid = False
                        break
                    if part_start:
                        local_starts.append(body_start + part_start)
                    last_end = part_end
                if valid:
                    split_points.update(local_starts)
                    claimed.append((start, quote_end))
            cursor = quote_end

    if not split_points:
        return boundaries
    result: list[Mapping[str, object]] = []
    for boundary in boundaries:
        start = boundary.get("start_index")
        end = boundary.get("end_index")
        if not isinstance(start, int) or not isinstance(end, int):
            result.append(boundary)
            continue
        points = [
            start,
            *sorted(point for point in split_points if start < point < end),
            end,
        ]
        for left, right in zip(points, points[1:]):
            result.append(
                {
                    "start_index": left,
                    "end_index": right,
                    "text": text[left:right],
                }
            )
    return result


def _protect_structured_punctuation(
    text: str,
    known_link_ranges: list[tuple[int, int]],
    inline_code_ranges: list[tuple[int, int]],
) -> str:
    """Mask URL-internal periods and sentence marks inside known code spans."""

    matches = [
        (start, end)
        for start, end in known_link_ranges
        if 0 <= start < end <= len(text)
        and re.match(r"(?i)^(?:https?://|www\.)", text[start:end])
    ]
    matches.extend(
        (match.start(), match.end())
        for match in re.finditer(r"(?i)\b(?:https?://|www\.)[^\s<>]+", text)
    )
    periods: set[int] = set()
    for start, end in matches:
        while end > start and text[end - 1] in ".,;:!?)]}":
            end -= 1
        periods.update(index for index in range(start, end) if text[index] == ".")
    for start, end in inline_code_ranges:
        if 0 <= start <= end <= len(text):
            periods.update(
                index for index in range(start, end) if text[index] in ".?!¿¡。！？"
            )
    if not periods:
        return text
    sentinel = next(
        (
            chr(codepoint)
            for codepoint in range(0xE000, 0xF900)
            if chr(codepoint) not in text
        ),
        None,
    )
    if sentinel is None:
        raise SentenceSegmentationError(
            "Could not choose a collision-free temporary marker for protected inline content."
        )
    return "".join(
        sentinel if index in periods else char for index, char in enumerate(text)
    )
