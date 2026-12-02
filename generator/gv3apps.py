"""Program-specific fixed-format V3R2 corrections for the full-suite generator."""

PROGRAMS = (
    "OVCAL", "OVCAUT", "OVHOLI", "OVROOM", "OVCSRC", "OVMEET", "OVREMD",
    "OVTASK", "OVPHON", "OVDOC", "OVSHEET",
)
TIMESTAMP_RESULTS = {"HTS", "TS", "DCSTMP", "SHSTMP"}
C_SPEC = "     C"
D_SPEC = "     D"


def _fixed(op, factor1="", factor2="", result="", high=""):
    return (
        f"{C_SPEC}{'':5}{factor1:14}{op:10}{factor2:14}{result:14}{'':7}{high}"
    ).rstrip()


def _expr(op, operand=""):
    return f"{C_SPEC}{'':19}{op:10}{operand}".rstrip()


def _field(name, length="", kind=" ", decimals="", keywords=""):
    return (f"{D_SPEC}{name:15}  S {'':7}{length:>7}{kind}{decimals:>2} {keywords}").rstrip()


def _insert_fields(lines, *fields):
    first_calculation = next(i for i, line in enumerate(lines) if line.startswith(C_SPEC))
    lines[first_calculation:first_calculation] = fields


def _replace(lines, old, new, *, count=1):
    """Require exactly the expected number of a program's fixed-format anchor."""
    positions = [i for i in range(len(lines)) if lines[i:i + len(old)] == old]
    if len(positions) != count:
        raise ValueError(f"expected {count} application source anchors, got {len(positions)}: {old!r}")
    for i in reversed(positions):
        lines[i:i + len(old)] = new


def _clock(lines):
    """Lower residual TIME-to-timestamp sites, including external PF fields."""
    sites = [
        (i, line[49:63].strip())
        for i, line in enumerate(lines)
        if line.startswith(C_SPEC) and line[25:35].strip() == "TIME"
        and line[49:63].strip() in TIMESTAMP_RESULTS
    ]
    if not sites:
        return
    for i, result in reversed(sites):
        lines[i:i + 1] = [_fixed("EXSR", factor2="GVACLOCK"), _fixed("MOVE", factor2="GVATS", result=result)]
    _insert_fields(
        lines, _field("GVACIN", 10, "A", keywords="INZ('*CURRENT')"),
        _field("GVADUMMY", 1, "A"), _field("GVACOUT", 10, "A", keywords="INZ('*YYMD')"),
        _field("GVA17", 17, "A"), _field("GVACERR", 9, "B", 0), _field("GVATS", 26, "A"),
    )
    lines.extend([
        _fixed("BEGSR", "GVACLOCK"), _expr("EVAL", "GVACERR = 0"),
        _fixed("CALL", factor2="'QWCCVTDT'"),
        *[_fixed("PARM", result=name) for name in ("GVACIN", "GVADUMMY", "GVACOUT", "GVA17", "GVACERR")],
        _expr("EVAL", "GVATS = %SUBST(GVA17:1:4) + '-' +"),
        C_SPEC + " " * 29 + "%SUBST(GVA17:5:2) + '-' +",
        C_SPEC + " " * 29 + "%SUBST(GVA17:7:2) + '-' +",
        C_SPEC + " " * 29 + "%SUBST(GVA17:9:2) + '.' +",
        C_SPEC + " " * 29 + "%SUBST(GVA17:11:2) + '.' +",
        C_SPEC + " " * 29 + "%SUBST(GVA17:13:2) + '.' +",
        C_SPEC + " " * 29 + "%SUBST(GVA17:15:3) + '000'",
        _fixed("ENDSR"),
    ])


def _calendar(lines):
    for i, line in enumerate(lines):
        if not line.startswith(C_SPEC):
            continue
        # Repair a generated continuation before its operands are interpreted.
        if line[25:35].strip() == "+" and "%SUBST(W8:5:2)" in line:
            lines[i - 1] = lines[i - 1].rstrip() + " +"
            line = line[:25] + " " * 10 + line[35:]
        lines[i] = line.replace("%SUBST(PTIM:7)", "%SUBST(PTIM:7:12)").replace(
            "%SUBST(ZT:2)", "%SUBST(ZT:2:5)"
        )

    # READ(file) retains its native result indicators and timeout status.
    read = _fixed("READ", factor2="OVCAL").ljust(72) + "5152"
    _replace(lines, [read, _expr("IF", "*IN51 = *ON"), _expr("EVAL", "*IN51 = *OFF")], [
        read,
        _expr("IF", "*IN51 = *ON OR *IN52 = *ON"),
        _expr("EVAL", "*IN51 = *OFF"),
        _expr("EVAL", "*IN52 = *OFF"),
    ], count=2)
    _replace(lines, [
        _expr("IF", "DSPSTS <> 1331"), _fixed("LEAVE"), _fixed("ENDIF"),
        _expr("EVAL", "SVX = SVX + SVD"),
    ], [
        _expr("IF", "DSPSTS <> 1331"), _expr("EVAL", "ANIM = '0'"),
        _expr("EVAL", "MSG = 'The screen saver could not continue.'"),
        _fixed("LEAVE"), _fixed("ENDIF"), _expr("EVAL", "SVX = SVX + SVD"),
    ])


def _reminder(lines):
    # Keep the shutdown indicator independent from the previous calendar scan.
    shutdown = next(i for i, line in enumerate(lines)
                    if line.startswith(C_SPEC) and line[25:35].strip() == "SHTDN")
    lines.insert(shutdown, _expr("EVAL", "*IN52 = *OFF"))
    # A repeat poll suppresses only the date and minute already processed.
    _insert_fields(lines, _field("GVALDATE", 8, decimals=0))
    _replace(lines, [_expr("IF", "TGTT <> LASTT"), _expr("EVAL", "LASTT = TGTT")], [
        _expr("IF", "TGTN <> GVALDATE OR TGTT <> LASTT"),
        _expr("EVAL", "GVALDATE = TGTN"), _expr("EVAL", "LASTT = TGTT"),
    ])


def _tasks(lines):
    # Preserve blank=undated, but test the complete date before the task write.
    _replace(lines, [_expr("EVAL", "DUE = ADUE"), _fixed("EXSR", factor2="PARSED")], [
        _expr("EVAL", "DUE = ADUE"), _fixed("EXSR", factor2="PARSED"),
        _expr("IF", "NERR = '0' AND DUEVAL <> 0"),
        _fixed("TEST(D)", "*ISO", result="DUEVAL").ljust(72) + "51",
        _expr("IF", "*IN51 = *ON"), _expr("EVAL", "NERR = '1'"),
        _expr("EVAL", "*IN51 = *OFF"), _fixed("ENDIF"), _fixed("ENDIF"),
    ])


def _documents(lines):
    # Start the last full viewport at 486 so it includes line 500.
    # Returning from that overlapping viewport must restore the 481 page.
    _replace(lines, [
        _expr("WHEN", "*IN07 = *ON"), _expr("EVAL", "TOPL = TOPL - 15"),
        _expr("IF", "TOPL < 1"), _expr("EVAL", "TOPL = 1"), _fixed("ENDIF"),
        _expr("WHEN", "*IN08 = *ON"), _expr("IF", "TOPL + 15 <= 486"),
        _expr("EVAL", "TOPL = TOPL + 15"), _fixed("ENDIF"),
    ], [
        _expr("WHEN", "*IN07 = *ON"), _expr("IF", "TOPL = 486"),
        _expr("EVAL", "TOPL = 481"), _fixed("ELSE"),
        _expr("EVAL", "TOPL = TOPL - 15"), _expr("IF", "TOPL < 1"),
        _expr("EVAL", "TOPL = 1"), _fixed("ENDIF"), _fixed("ENDIF"),
        _expr("WHEN", "*IN08 = *ON"), _expr("EVAL", "TOPL = TOPL + 15"),
        _expr("IF", "TOPL > 486"), _expr("EVAL", "TOPL = 486"), _fixed("ENDIF"),
    ])
    # Never evaluate array element zero when an empty document is saved.
    _replace(lines, [_expr("DOW", "NLINES > 0 AND TXT(NLINES) = *BLANKS")], [
        _expr("DOW", "NLINES > 0"), _expr("IF", "TXT(NLINES) <> *BLANKS"),
        _fixed("LEAVE"), _fixed("ENDIF"),
    ])


def _sheet(lines):
    has_abs = any("%ABS(VAL(IDX2))" in line for line in lines)
    has_evalr = any(line.startswith(C_SPEC) and line[25:35].strip() == "EVALR" for line in lines)
    if has_abs:
        _insert_fields(lines, _field("GVAMAG", 8, "F"))
        magnitude = [
            _expr("EVAL", "GVAMAG = VAL(IDX2)"), _expr("IF", "GVAMAG < 0"),
            _expr("EVAL", "GVAMAG = -GVAMAG"), _fixed("ENDIF"),
        ]
        _replace(lines, [
            _expr("IF", "%ABS(VAL(IDX2)) > MAXV"), _expr("EVAL", "MAXV = %ABS(VAL(IDX2))"),
        ], magnitude + [_expr("IF", "GVAMAG > MAXV"), _expr("EVAL", "MAXV = GVAMAG")])
        _replace(lines, [_expr("EVAL", "BLN = %INT(%ABS(VAL(IDX2)) * 50 / MAXV)")], magnitude + [
            _expr("EVAL", "BLN = GVAMAG * 50 / MAXV"),
        ])
    if has_evalr:
        _insert_fields(lines, _field("GVALEN", 5, decimals=0))
        # WS was already trimmed on the left. CHECKR gives the occupied width.
        _replace(lines, [_expr("EVALR", "CELL8 = %TRIM(WS)")], [
            _fixed("CHECKR", "' '", "WS", "GVALEN"),
            _expr("EVAL", "CELL8 = *BLANKS"),
            _expr("IF", "GVALEN > 0 AND GVALEN <= 8"),
            _expr("EVAL", "%SUBST(CELL8:9-GVALEN:GVALEN) ="),
            C_SPEC + " " * 29 + "%SUBST(WS:1:GVALEN)",
            _fixed("ENDIF"),
        ])
        # FMTC's numeric output is already right aligned in eight characters.
        _replace(lines, [_expr("EVALR", "KV(K) = %TRIM(CELL8)")], [
            _expr("EVAL", "KV(K) = '  ' + CELL8"),
        ])
    if any(line.startswith(C_SPEC) and (
        line[25:35].strip() == "EVALR" or "%ABS(" in line or "%INT(" in line
    ) for line in lines):
        raise ValueError("OVSHEET: unsupported chart or alignment operation remains")


def adapt(src, *, sheet_numeric):
    """Adapt the owned programs in place, preserving all data and display DDS."""
    for program in PROGRAMS:
        lines = src.get(program + ".RPGLE")
        if lines is None:
            continue
        edit = {
            "OVCAL": _calendar, "OVREMD": _reminder, "OVTASK": _tasks,
            "OVDOC": _documents, "OVSHEET": _sheet,
        }.get(program)
        if edit:
            edit(lines)
        _clock(lines)
        if program == "OVSHEET":
            sheet_numeric(lines)
        for line in lines:
            if len(line) > 80 or not line.isascii():
                raise ValueError(f"{program}: invalid adapted source record: {line!r}")
