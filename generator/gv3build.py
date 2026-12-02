"""Generate the phased, create-only CL build for the V3R2 suite."""
import re

TIMERS = {"OVCAL": 1, "OVGAME": 1, "OVCHAT": 2}
GROUPS = ("PF", "DSPF", "PRTF", "CL", "SERVICES", "APPS", "ENTRY", "MENU")
SERVICES = ("OVLOG", "OVPRT", "OVGSET", "OVUSRL", "OVREMD")


def steps(lib, kinds, menu, outq):
    groups = {group: [] for group in GROUPS}
    for filename, kind in sorted(kinds.items()):
        name = filename.split(".")[0]
        obj = f"{lib}/{name}"
        if kind in ("PF", "DSPF", "PRTF"):
            typ, group = "*FILE", kind
            cmd = f"CRT{kind} FILE({obj}) SRCFILE({lib}/QDDSSRC) SRCMBR({name}) AUT(*EXCLUDE)"
            if kind != "PF":
                cmd += " REPLACE(*NO)"
            if name in TIMERS:
                cmd += f" WAITRCD({TIMERS[name]}) DFRWRT(*NO)"
            if kind == "PRTF":
                cmd += f" PAGESIZE(66 132) SPOOL(*YES) HOLD(*YES) OUTQ({lib}/{outq})"
        else:
            typ = "*PGM"
            if kind == "CLLE":
                group = "ENTRY" if name == "OFFMNUC" else "CL"
                cmd = f"CRTBNDCL PGM({obj}) SRCFILE({lib}/QCLSRC) SRCMBR({name})"
            else:
                group = "ENTRY" if name == "OFFMENU" else "SERVICES" if name in SERVICES else "APPS"
                cmd = f"CRTBNDRPG PGM({obj}) SRCFILE({lib}/QRPGLESRC) SRCMBR({name}) DFTACTGRP(*YES)"
            cmd += " USRPRF(*USER) OUTPUT(*PRINT) AUT(*EXCLUDE) REPLACE(*NO)"
        groups[group].append(dict(name=name, kind=kind, type=typ, command=cmd))
    # Compile-time file dependencies precede RPG. Program CALLs bind at runtime,
    # including cycles and the menu's variable dispatch; audit these before GO.
    groups["ENTRY"].sort(key=lambda s: s["name"] != "OFFMENU")
    groups["MENU"].append(dict(name=menu, kind="MENU", type="*MENU",
                               command=f"CRTMNU MENU({lib}/{menu}) TYPE(*PGM) PGM({lib}/OFFMNUC) AUT(*EXCLUDE)"))
    return groups


def cl_records(command):
    """Wrap only between CL tokens, never within quoted data or qualified names."""
    tokens = re.findall(r"(?:[^ ']+|'[^']*')+", command)
    current = "  "
    for token in tokens:
        if len(current) + len(token) + 1 > 77:
            yield current.rstrip() + " +"
            current = "    "
        current += token + " "
    yield current.rstrip()


def render_groups(lib, groups):
    lines = ["/* Generated create-only foreground build. Run one phase per CALL. */",
             "PGM PARM(&PHASE)", "  DCL VAR(&PHASE) TYPE(*CHAR) LEN(10)",
             "  DCL VAR(&ABSENT) TYPE(*LGL)", "  DCL VAR(&STEP) TYPE(*CHAR) LEN(32)"]
    # Keep native diagnostics in the job log. No continue/ignore path on failure.
    lines += list(cl_records("MONMSG MSGID(CPF0000 MCH0000 RNS0000 LNC0000) EXEC(GOTO CMDLBL(FAILED))"))
    for group, items in groups.items():
        lines.append(f"  IF COND(&PHASE *EQ '{group}') THEN(DO)")
        for item in items:
            for dependency, objtype in item.get("requires", ()):
                lines.extend(cl_records(f"CHKOBJ OBJ({lib}/{dependency}) OBJTYPE({objtype})"))
            name, kind = item["name"], item["kind"]
            tag = f"{group} {name} {kind}"
            for command in (
                f"CHGVAR VAR(&STEP) VALUE('{tag}')",
                "CHGVAR VAR(&ABSENT) VALUE('0')",
                f"CHKOBJ OBJ({lib}/{name}) OBJTYPE({item['type']})",
                "MONMSG MSGID(CPF9801) EXEC(CHGVAR VAR(&ABSENT) VALUE('1'))",
                "IF COND(*NOT &ABSENT) THEN(GOTO CMDLBL(FAILED))",
                f"SNDPGMMSG MSG('OVF BEGIN {tag}') MSGTYPE(*INFO)",
                item["command"],
                f"CHKOBJ OBJ({lib}/{name}) OBJTYPE({item['type']})",
                f"SNDPGMMSG MSG('OVF DONE {tag}') MSGTYPE(*INFO)",
            ):
                lines.extend(cl_records(command))
        lines.extend(["  RETURN", "  ENDDO"])
    lines.extend(["  CHGVAR VAR(&STEP) VALUE('Unknown phase')", "FAILED:"])
    lines.extend(cl_records("SNDPGMMSG MSGID(CPF9898) MSGF(QSYS/QCPFMSG) MSGDTA(&STEP) MSGTYPE(*ESCAPE)"))
    lines.append("ENDPGM")
    if max(map(len, lines)) > 80:
        raise ValueError("driver exceeds QCLSRC width")
    return ("\n".join(lines) + "\n").encode("ascii")


def build_driver(src, library):
    kinds = {}
    for filename, lines in src.items():
        if filename in ("OVSHP64.RPGLE", "OVSHT64.C"):
            continue
        kind = filename.split(".")[1]
        if kind == "DDS":
            if filename == "OVPRTF.DDS":
                kind = "PRTF"
            elif any("DSPSIZ(" in line for line in lines):
                kind = "DSPF"
            else:
                kind = "PF"
        kinds[filename] = kind
    groups = steps(library, kinds, menu="OFFICE", outq="OQ")
    entry, menu = groups.pop("ENTRY"), groups.pop("MENU")
    options = "USRPRF(*USER) OUTPUT(*PRINT) AUT(*EXCLUDE) REPLACE(*NO)"
    groups["FP64C"] = [dict(name="OVSHT64", type="*PGM", kind="C",
        command=f"CRTBNDC PGM({library}/OVSHT64) SRCFILE({library}/QCSRC) SRCMBR(OVSHT64) {options}")]
    groups["FP64R"] = [dict(name="OVSHEET", type="*PGM", kind="RPGLE",
        command=f"CRTBNDRPG PGM({library}/OVSHEET) SRCFILE({library}/QRPGLESRC) SRCMBR(OVSHP64) DFTACTGRP(*YES) {options}",
        requires=[("OVSHT64", "*PGM"), ("OVSHEET", "*FILE"), ("OVSHTP", "*FILE"), ("OVSHCP", "*FILE")])]
    groups["ENTRY"], groups["MENU"] = entry, menu
    return render_groups(library, groups)
