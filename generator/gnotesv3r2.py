"""Emit the opt-in V3R2 Notes programs."""

NOTE_FORMAT = """
NFMT | BEGSR
EVAL NFMAG = NFVAL
IF NFVAL < 0
EVAL NFMAG = -NFVAL
ENDIF
 | MOVE | NFMAG | NFDIG
'0' | CHECK | NFDIG | NFPOS
IF NFPOS = 0
EVAL NFPOS = 5
ENDIF
 | SUBST(P) | NFDIG:NFPOS | NFTMP
EVAL NFTXT = NFTMP
IF NFVAL < 0
'-' | CAT(P) | NFTMP:0 | NFTXT
ENDIF
 | ENDSR
"""

NOTE_CLOCK = """
GETTS | BEGSR
EVAL NTCERR = 0
 | CALL | 'QWCCVTDT'
 | PARM | | NTCIN
 | PARM | | NTCDUMMY
 | PARM | | NTCOUT
 | PARM | | NTC17
 | PARM | | NTCERR
EVAL NTCISO = %SUBST(NTC17:1:4) + '-' + %SUBST(NTC17:5:2) + '-' + %SUBST(NTC17:7:2) + '-' + %SUBST(NTC17:9:2) + '.' + %SUBST(NTC17:11:2) + '.' + %SUBST(NTC17:13:2) + '.' + %SUBST(NTC17:15:3) + '000'
 | ENDSR
"""


def note_format_fields() -> list:
    """Return the formatter's signed 5,0 input, output and work fields."""
    return [S('NFVAL', 5, 0), S('NFMAG', 5, 0), S('NFDIG', 5),
            S('NFPOS', 3, 0), S('NFTMP', 7), S('NFTXT', 6)]


def note_number(value: str) -> str:
    """Format a signed 5,0 value into NFTXT without leading zeroes."""
    return f"EVAL NFVAL = {value}\nEXSR NFMT\n"


def note_cat(left: str, right: str, result: str) -> str:
    """Join trimmed-left-factor text with the supplied right factor."""
    return f"{left} | CAT(P) | {right}:0 | {result}\n"


def note_chain(lock: bool) -> str:
    """Read the full key, signaling a miss in high 53 and using default error handling."""
    opcode = 'CHAIN' if lock else 'CHAIN(N)'
    return f"KEY1 | {opcode} | NOTEREC | | ^53\n"


def note_reade() -> str:
    """Read by owner without locking, signaling a boundary in equal 52."""
    return "KUSER | READE(N) | NOTEREC | | --52\n"


def replace_notes_lines(text: str, old: str, new: str, count: int = 1) -> str:
    """Apply a scoped template substitution and fail if upstream changed its shape."""
    if text.count(old) != count:
        raise ValueError(f'Expected {count} occurrence(s) in Notes template: {old!r}')
    return text.replace(old, new)


def emit_v3r2_notes_print() -> None:
    """Track successful printer operations across the shared O/L/C calls."""
    body = replace_notes_lines(
        PRT_BODY, "IF NOT %OPEN(OVPRTF)\n | OPEN | OVPRTF\n",
        "IF PRTOPEN = 'N'\n | OPEN | OVPRTF\nEVAL PRTOPEN = 'Y'\n",
    )
    body = replace_notes_lines(
        body, "IF %OPEN(OVPRTF)\n | CLOSE | OVPRTF\n",
        "IF PRTOPEN = 'Y'\n | CLOSE | OVPRTF\nEVAL PRTOPEN = 'N'\n",
    )
    fields = PRT_FIELDS + [S('PRTOPEN', 1, kw="INZ('N')")]
    small('OVPRT', PRT_FILES, fields, body, ['OVPRTF'], control_spec=False)


def emit_v3r2_notes() -> None:
    """Generate actual OVNOTE from the normal Notes templates with scoped changes."""
    dspec = NOTE_DSPEC + note_format_fields() + [
        S('NFMD', 5, 0), S('NFYEAR', 5), S('NFMON', 5, 0), S('NFDAY', 5, 0),
        S('NFHEAD', 3), S('NFDATE', 5),
        S('NTCIN', 10, kw="INZ('*CURRENT')"), S('NTCOUT', 10, kw="INZ('*YYMD')"),
        S('NTCDUMMY', 1), S('NTC17', 17), S('NTCISO', 26), D('NTCERR', 'S', 9, 'B', 0),
        D('NDELMSG', 'C', kw="' note(s) deleted.'"),
        D('NDELTAG', 'C', kw="' note(s)'"),
        D('NCOUNT', 'C', kw="' note(s) on the pad'"),
    ]
    body = NOTE_BODY
    for old, new, count in (
        ("KEY1 | CHAIN | NOTEREC\n", note_chain(True), 2),
        ("KEY1 | CHAIN(N) | NOTEREC\n", note_chain(False), 1),
        ("%FOUND(OVNOTEP)", "*IN53 = *OFF", 3),
        ("KUSER | READE(N) | NOTEREC\n", note_reade(), 4),
        ("NOT %EOF(OVNOTEP)", "*IN52 = *OFF", 2),
        ("EVAL MSG = %CHAR(DCNT) + ' note(s) deleted.'\n",
         note_number('DCNT') + note_cat('NFTXT', 'NDELMSG', 'MSG'), 1),
        ("EVAL LTXT = %CHAR(DCNT) + ' note(s)'\n", note_cat('NFTXT', 'NDELTAG', 'LTXT'), 1),
        ("EVAL TTLW = %CHAR(NMATCH) + ' note(s) on the pad'\n",
         note_number('NMATCH') + note_cat('NFTXT', 'NCOUNT', 'TTLW'), 1),
        ("IF UNEED = *BLANKS OR %SCAN(%TRIMR(UNEED):ULINE) > 0\n", """EVAL POS = 1
IF UNEED <> *BLANKS
' ' | CHECKR | UNEED | NLEN
EVAL POS = 0
UNEED:NLEN | SCAN | ULINE | POS
ENDIF
IF POS > 0
""", 1),
    ):
        body = replace_notes_lines(body, old, new, count)

    shared = COMSR
    for name in ('RUNCMD', 'LOOKUP', 'QUOTE'):
        routine = re.search(rf'\n{name} \| BEGSR\n.*?\n \| ENDSR\n', shared, flags=re.S)
        if routine is None:
            raise ValueError(f'Missing Notes shared template routine: {name}')
        shared = replace_notes_lines(shared, routine[0], '\n')
    shared, divider, _ = shared.partition("\n* ---- DUE (")
    if not divider:
        raise ValueError('Missing Notes date-parser template marker')

    for old, new in (
        (" | TIME | | HTS\n", "EXSR GETTS\n | MOVE | NTCISO | HTS\n"),
        (" | TIME | | TS\n", "EXSR GETTS\n | MOVE | NTCISO | TS\n"),
        ("EVAL HDT = %CHAR(%DIV(%REM(HN8:10000):100)) + '/' + %CHAR(%REM(HN8:100)) + '/' + %SUBST(HSTMP:1:4)\n",
         """HN8 | DIV | 10000 | NFVAL
 | MVR | | NFMD
NFMD | DIV | 100 | NFMON
 | MVR | | NFDAY
EVAL NFYEAR = '/' + %SUBST(HSTMP:1:4)
""" + note_number('NFMON') + note_cat('NFTXT', "'/'", 'NFHEAD')
         + note_number('NFDAY') + note_cat('NFHEAD', 'NFTXT', 'NFDATE')
         + note_cat('NFDATE', 'NFYEAR', 'HDT')),
        ("EVAL NLEN = %LEN(%TRIMR(HDT))\n", "' ' | CHECKR | HDT | NLEN\n"),
        ("EVAL CSRROW = %DIV(CSRLOC:256)\nEVAL CSRCOL = %REM(CSRLOC:256)\n",
         "CSRLOC | DIV | 256 | CSRROW\n | MVR | | CSRCOL\n"),
        ("EVAL POS = %SCAN(CH:'0123456789')\n",
         "EVAL POS = 0\nCH | SCAN | '0123456789' | POS\n"),
    ):
        shared = replace_notes_lines(shared, old, new)

    unused = {'CMD', 'CMDLEN', 'QSRC', 'QTXT', 'QLEN', 'SELUSR', 'DUE', 'DLEN', 'P1', 'P2',
              'MM', 'DD', 'YY', 'DUEVAL', 'DOTF'}
    common = [line for line in COMD if line[6:21].strip() not in unused]
    prog('OVNOTE', [('OVNOTEP', 'U')], 'OVNOTE', dspec, body,
         common=common, shared=shared + NOTE_CLOCK + NOTE_FORMAT, control_spec=False)
