def summary(parser):
    s = parser.stats
    return (
        f"Valid {s.valid}    CRC errors {s.crc}    Length {s.length}    Tail {s.tail}    "
        f"Truncated {s.truncated}    Invalid values {s.invalid}\n"
        f"Gaps {s.gaps}    Missing {s.missing}    Wraps {s.wraps}    Duplicates {s.duplicates}    "
        f"Backward {s.backward}    Skipped bytes {s.noise}    Pending {parser.pending}"
    )


def readings(parser):
    if not parser.latest:
        return ""
    rows = [f"{'Field':<20}{'Type':<8}{'Role':<10}{'Raw':>16}    Scaled"]
    for f in parser.protocol.fields:
        rows.append(
            f"{f.name:<20}{f.kind:<8}{f.role:<10}{parser.raw[f.name]:>16}    "
            f"{parser.latest[f.name]:.10g} {f.unit}"
        )
    return "\n".join(rows)
