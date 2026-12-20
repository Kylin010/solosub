"""Shorten a subtitle only at a supported transition from speech to silence."""

from bisect import bisect_left

from .captions import width


def follow_speech(cues, regions, duration):
    """Return adjusted cues and an audit log. All times are in seconds.

    Speech boundaries can lag the physical sound. Allow roughly one frame
    after a detected offset. Do not change in-speech cuts, move a start, or
    use a very distant speech island as the end of the current sentence.
    """
    ends = [end for _, end in regions]
    new = [list(row) for row in cues]
    edits = []
    for i, (start, end, text) in enumerate(cues):
        next_start = cues[i + 1][0] if i + 1 < len(cues) else duration
        if next_start - end < 0.23:
            continue
        idx = bisect_left(ends, end) - 1
        if idx < 0:
            continue
        begin, last = regions[idx]
        after = regions[idx + 1][0] if idx + 1 < len(regions) else duration
        if last - max(start, begin) < 0.25 or after < end + 0.06:
            continue
        if not 0.11 <= end - last <= 0.72:
            continue
        target = round(last + 0.024, 3)
        if target - start < max(0.62, width(text) / 10.3):
            continue
        new[i][1] = target
        edits.append(dict(cue=i + 1, prior=end, speech=last, end=target))
    return new, edits
