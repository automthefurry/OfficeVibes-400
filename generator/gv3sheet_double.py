"""Isolated native-double OVSHEET transform for the sealed V3R2 shape."""

import hashlib
import json
from pathlib import Path

from gv3apps import _expr, _field, _fixed, _insert_fields, _replace


def _source_bytes(lines):
    return ("\n".join(lines) + "\n").encode("ascii")


def adapt_sealed_sheet(lines):
    """Require the exact pre-repair full-suite worksheet before overlaying it."""
    digest = hashlib.sha256(_source_bytes(lines)).hexdigest()
    if digest != "4c4fd2e930b40b8a884a3e8d4dd81df431a84b8692045a8dc978860f3b052831":
        raise ValueError(f"unexpected sealed OVSHEET digest: {digest}")
    adapt_sheet(lines)


def add_members(src, library):
    """Install the canonical bridge names and describe the native build edges."""
    fixtures = Path(__file__).resolve().parent / "v3r2"
    manifest = json.loads((fixtures / "native-double.json").read_bytes())
    members = {
        "OVSHP64.RPGLE": _source_bytes(src.pop("OVSHEET.RPGLE")),
        "OVSHT64.C": (fixtures / "OVSHT64.C").read_bytes(),
    }
    depends_on = {
        "OVSHT64.C": [],
        "OVSHP64.RPGLE": [f"{library}/OVSHT64 *PGM", f"{library}/OVSHEET *FILE",
                         f"{library}/OVSHTP *FILE", f"{library}/OVSHCP *FILE"],
    }
    runtime_programs = ["OVSHT64", "OVSYSN", "OVGSET", "OVLOG", "OVPRT", "OVUSRL"]
    manifest["runtime_programs"] = [f"{library}/{name}" for name in runtime_programs]
    manifest["runtime_programs"] += ["QSYS/QCMDEXC", "QSYS/QWCCVTDT"]
    manifest["c_runtime_symbols"] = ["floor", "memcpy"]
    for filename in manifest["compile_order"]:
        data = members[filename]
        lines = data.decode("ascii").splitlines()
        attributes = manifest["members"][filename]
        if (data != _source_bytes(lines) or hashlib.sha256(data).hexdigest() != attributes["sha256"]
                or len(lines) != attributes["records"] or max(map(len, lines)) != attributes["width"]):
            raise ValueError(f"{filename}: generated data does not match the binary64 source seal")
        src[filename] = lines
        attributes["source_member"] = f"{library}/{attributes['spf']}({Path(filename).stem})"
        attributes["output_object"] = f"{library}/{attributes['program']} *PGM"
        attributes["depends_on"] = depends_on[filename]
    return manifest


def _routine(lines, name, replacement=()):
    start = lines.index(_fixed("BEGSR", name))
    stop = lines.index(_fixed("ENDSR"), start + 1)
    lines[start:stop + 1] = replacement


def _call(*parms):
    return [_fixed("CALL", factor2="'OVSHT64'").ljust(72) + "50",
            *[_fixed("PARM", result=param) for param in parms]]


def _buffer(name, raw, width):
    # The sealed source uses this fixed-format DS/OVERLAY shape for its grid.
    # Pass the flat field, so the ABI does not depend on whole-array PARM rules.
    return ["     D                 DS",
            _field(raw, width * 792, "A").replace("  S ", "    ", 1),
            _field(" " + name, width, "A",
                   keywords=f"DIM(792) OVERLAY({raw})").replace("  S ", "    ", 1)]


def adapt_sheet(lines):
    """Use opaque binary64 cells and a fixed-format CALL without altering DDS."""
    floats = {line[6:21].strip() for line in lines
              if line.startswith("     D") and line[39:40] == "F"}
    expected = {"VAL", "FVAL", "RES", "TERM", "OPV", "NUMV",
                "SCALE", "SUMV", "MINV", "MAXV", "GVAMAG"}
    if floats != expected:
        raise ValueError(f"unexpected native-double source fields: {sorted(floats)}")
    buffers = {"TX": ("GV64TX", 30), "ISN": ("GV64TY", 1), "VAL": ("GV64VA", 8)}
    source = []
    for line in lines:
        name = line[6:21].strip() if line.startswith("     D") else ""
        if name in buffers:
            source.extend(_buffer(name, *buffers[name]))
        elif name == "MAXV":
            source.append(_field("MAXV", 8, "A"))
        elif name not in expected:
            source.append(line)
    lines[:] = source
    _insert_fields(
        lines, _field("GV64OP", 1, "A"), _field("GV64ST", 1, "A"),
        _field("GV64L", 8, "A"), _field("GV64R", 8, "A"),
        _field("GV64OUT", 14, "A"),
        _field("GV64ZERO", 8, "A", keywords="INZ(X'0000000000000000')"),
        _field("GV64I", 11, "A"), _field("GV64F", 2, "A"),
        _field("GV64INT", 11, decimals=0), _field("GV64FRAC", 2, decimals=0),
    )

    # GETREF remains in RPG for the Contents/cursor UI.
    for name in ("EVALF", "GETOPD", "GETNUM", "GETFN"):
        _routine(lines, name)
    _routine(lines, "RECALC", [
        _fixed("BEGSR", "RECALC"), _expr("EVAL", "GV64OP = 'R'"),
        _expr("EVAL", "GV64ST = '?'"),
        *_call("GV64OP", "GV64TX", "GV64TY", "GV64VA", "GV64ST"),
        _expr("IF", "*IN50 = *ON OR GV64ST <> '0'"),
        _expr("EVAL", "*IN50 = *OFF"),
        _expr("EVAL", "GMSG = 'Native sheet arithmetic unavailable.'"),
        _fixed("DO", "1", "792", "IDX"), _expr("EVAL", "ISN(IDX) = '0'"),
        _expr("IF", "TX(IDX) <> *BLANKS"), _expr("EVAL", "ISN(IDX) = 'E'"),
        _fixed("ENDIF"), _fixed("ENDDO"), _fixed("ENDIF"), _fixed("ENDSR"),
    ])

    _replace(lines, [
        _expr("IF", "VAL(IDX) > 9999999 OR VAL(IDX) < -999999"),
        _expr("EVAL", "CELL8 = '########'"), _fixed("ELSE"),
        _expr("EVAL(H)", "V2 = VAL(IDX)"),
    ], [
        _expr("EVAL", "GV64OP = 'F'"), _expr("EVAL", "GV64L = VAL(IDX)"),
        _fixed("EXSR", factor2="GV64CALL"), _expr("EVAL", "CELL8 = '   ERROR'"),
        _expr("IF", "GV64ST = 'W'"), _expr("EVAL", "CELL8 = '########'"),
        _fixed("ENDIF"), _expr("IF", "GV64ST = '0'"),
        _fixed("EXSR", factor2="GV64DEC"),
    ])

    _replace(lines, [_expr("EVAL", "MAXV = 0")], [_expr("EVAL", "MAXV = GV64ZERO")])
    mag = [
        _expr("EVAL", "GVAMAG = VAL(IDX2)"), _expr("IF", "GVAMAG < 0"),
        _expr("EVAL", "GVAMAG = -GVAMAG"), _fixed("ENDIF"),
    ]
    _replace(lines, mag + [
        _expr("IF", "GVAMAG > MAXV"), _expr("EVAL", "MAXV = GVAMAG"), _fixed("ENDIF"),
    ], [
        _expr("EVAL", "GV64OP = 'M'"), _fixed("EXSR", factor2="GV64PAIR"),
        _expr("IF", "GV64ST = '0'"), _expr("EVAL", "MAXV = %SUBST(GV64OUT:1:8)"),
        _fixed("ENDIF"),
    ])
    _replace(lines, [_expr("EVAL", "BLN = 0"), _expr("IF", "MAXV > 0")] + mag + [
        _expr("EVAL", "BLN = GVAMAG * 50 / MAXV"), _fixed("ENDIF"),
        _expr("IF", "BLN = 0 AND VAL(IDX2) <> 0"), _expr("EVAL", "BLN = 1"),
        _fixed("ENDIF"), _expr("IF", "BLN > 0"), _expr("IF", "VAL(IDX2) >= 0"),
    ], [
        _expr("EVAL", "BLN = 0"), _expr("EVAL", "GV64OP = 'B'"),
        _fixed("EXSR", factor2="GV64PAIR"), _expr("IF", "GV64ST = '0'"),
        _expr("EVAL", "GV64F = %SUBST(GV64OUT:1:2)"), _fixed("MOVE", factor2="GV64F", result="BLN"),
        _fixed("ENDIF"), _expr("IF", "BLN > 0"), _expr("IF", "%SUBST(GV64OUT:3:1) <> '-'"),
    ])
    _replace(lines, [_expr("EVAL(H)", "V2 = MAXV")], [
        _expr("EVAL", "GV64OP = 'K'"), _expr("EVAL", "GV64L = MAXV"),
        _fixed("EXSR", factor2="GV64CALL"),
        _expr("IF", "GV64ST = '0'"), _fixed("EXSR", factor2="GV64DEC"),
    ])
    _replace(lines, [_fixed("ENDIF"), _expr("EVAL", "HDRID = 'OFCCHART'")], [
        _fixed("ELSE"), _expr("EVAL", "KSCL = 'Chart scale exceeds display range.'"),
        _fixed("ENDIF"), _fixed("ENDIF"), _expr("EVAL", "HDRID = 'OFCCHART'"),
    ])

    lines.extend([
        _fixed("BEGSR", "GV64PAIR"), _expr("EVAL", "GV64L = MAXV"),
        _expr("EVAL", "GV64R = VAL(IDX2)"), _fixed("EXSR", factor2="GV64CALL"), _fixed("ENDSR"),
        _fixed("BEGSR", "GV64CALL"), _expr("EVAL", "GV64ST = '?'"),
        *_call("GV64OP", "GV64L", "GV64R", "GV64OUT", "GV64ST"),
        _expr("IF", "*IN50 = *ON"), _expr("EVAL", "*IN50 = *OFF"),
        _expr("EVAL", "GV64ST = 'E'"), _fixed("ENDIF"), _fixed("ENDSR"),
        _fixed("BEGSR", "GV64DEC"),
        _expr("EVAL", "GV64I = %SUBST(GV64OUT:1:11)"),
        _expr("EVAL", "GV64F = %SUBST(GV64OUT:12:2)"),
        _fixed("MOVE", factor2="GV64I", result="GV64INT"),
        _fixed("MOVE", factor2="GV64F", result="GV64FRAC"),
        _expr("EVAL", "V2 = GV64INT + GV64FRAC * 0.01"),
        _expr("IF", "%SUBST(GV64OUT:14:1) = '-'"),
        _expr("EVAL", "V2 = -V2"), _fixed("ENDIF"), _fixed("ENDSR"),
    ])
