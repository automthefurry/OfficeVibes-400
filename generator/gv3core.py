"""Lower shared fixed-form constructs for the opt-in V3R2 OfficeVibes suite."""

import hashlib
import re

EXTENDED = {"EVAL", "IF", "WHEN", "DOW", "DOU", "ELSEIF", "AND", "OR"}
STATUS = re.compile(r"%\b(FOUND|EOF|EQUAL)\(([A-Z0-9]+)\)")
LITERAL = r"'(?:[^']|'')*'"
BIF = re.compile(rf"{LITERAL}|%([A-Z]+)\(")
LOWERED = {"CHAR", "DIV", "REM", "INT", "ABS", "EDITC", "SCAN", "LEN"}


def is_calc(line):
    return line[5:6] == "C" and line[6:7] != "*"


def opcode(line):
    return line[25:35].strip()


def statements(lines):
    """Keep a fixed calculation and all its continuation records together."""
    result = []
    for line in lines:
        if is_calc(line) and not opcode(line) and result and is_calc(result[-1][0]):
            result[-1].append(line)
        else:
            result.append([line])
    return result


def operands(expression):
    """Split BIF arguments at unquoted, top-level colons."""
    depth = start = 0
    result = []
    quoted = False
    for i, char in enumerate(expression):
        if char == "'":
            quoted = not quoted
        elif not quoted:
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            elif char == ":" and depth == 0:
                result.append(expression[start:i].strip())
                start = i + 1
    return result + [expression[start:].strip()]


def close_paren(text, start):
    depth, quoted = 1, False
    for i in range(start, len(text)):
        char = text[i]
        if char == "'":
            quoted = not quoted
        elif not quoted:
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if not depth:
                    return i
    raise ValueError(f"unbalanced expression: {text!r}")


def dds_types(lines):
    for line in lines:
        if line[5:6] != "A" or line[16:17] != " " or not line[18:28].strip():
            continue
        width = line[29:34].strip()
        kind = line[34:35]
        if kind == "Z":
            yield line[18:28].strip(), ("Z", 26, 0)
        if width.isdecimal():
            decimals = line[35:37].strip()
            if kind == "A":
                yield line[18:28].strip(), ("A", int(width), 0)
            elif decimals.isdecimal():
                yield line[18:28].strip(), ("N", int(width), int(decimals))


def repair_drift(src, emit):
    """Correct the two fixed-format drifts in the generator, before adaptation."""
    menu = src["OFFMENU.RPGLE"]
    label = next(i for i, line in enumerate(menu) if line[11:25].strip() == "PARSZN" and opcode(line) == "BEGSR")
    shared = next(i for i, line in enumerate(menu) if "shared routines" in line)
    if [opcode(x) for x in menu[shared - 2:shared]] != ["ENDSR", "ENDSR"]:
        raise ValueError("OFFMENU drift signature has changed")
    misplaced = menu.pop(shared - 1)
    menu.insert(label - 1, misplaced)

    for filename in ("OFFMENU.RPGLE", "OVCAL.RPGLE"):
        src[filename] = [line.replace("%SUBST(ZT:2)", "%SUBST(ZT:2:5)") for line in src[filename]]
    calendar = src["OVCAL.RPGLE"]
    for index, line in enumerate(calendar):
        if "%TRIM(%SUBST(PTIM:7))" in line:
            calendar[index] = line.replace("%SUBST(PTIM:7)", "%SUBST(PTIM:7:12)")
    for index, line in enumerate(calendar):
        if opcode(line) == "+":
            if not any("EVAL      SVDAT =" in previous for previous in calendar[index - 3:index]):
                raise ValueError("unexpected misplaced OVCAL continuation")
            calendar[index] = " " * 5 + "C" + " " * 29 + "+ " + line[35:].strip()
    if any(len(line) > 80 for line in calendar):
        groups = statements(calendar)
        for group in groups:
            if any(len(line) > 80 for line in group):
                group[:] = emit("EVAL " + " ".join(line[35:].strip() for line in group))
        src["OVCAL.RPGLE"] = [line for group in groups for line in group]


class Member:
    """Preserve record formats and lower operations within one generated RPG member."""

    def __init__(self, name, lines, src, env):
        self.name = name
        self.emit = env["rpg"]
        self.decl = env["S"]
        self.groups = statements(lines)
        self.fields = {}
        self.records = {}
        self.disk_files = set()
        self.temp_fields = []
        self.clock = False
        self.quote = any(line[5:21].strip() == "DQTXT" and "VARYING" in line for line in lines)
        self.subroutine = ""
        self.status = {}
        self.used_indicators = {int(value) for value in re.findall(r"\*IN(\d\d)", "\n".join(lines))}
        for line in lines:
            if is_calc(line) and opcode(line) not in EXTENDED and opcode(line):
                for pos in (7, 70, 72, 74):
                    value = line[pos:pos + 2]
                    if value.isdecimal():
                        self.used_indicators.add(int(value))
            if line[5:6] == "F":
                filename = line[6:16].strip()
                if line[35:42].strip() == "DISK":
                    self.disk_files.add(filename)
                for rec in env["RECS"].get(filename, ()):
                    self.records[rec] = filename
                self.records[filename] = filename
                self.fields.update(dds_types(src.get(f"{filename}.DDS", ())))
            if line[5:6] == "D":
                field, width, kind, dec = line[6:21].strip(), line[32:39].strip(), line[39:40], line[40:42].strip()
                if width.isdecimal():
                    if kind == "A":
                        self.fields[field] = ("A", int(width), 0)
                    elif dec.isdecimal():
                        self.fields[field] = ("N", int(width), int(dec))
                if kind == "Z":
                    self.fields[field] = ("Z", 26, 0)
        # 60–90 are used by screen DDS and the dynamic *IN array. Preserve them.
        available = iter(i for i in range(13, 40) if i not in self.used_indicators)
        statuses = sorted(set(STATUS.findall("\n".join(lines))))
        needs = set(statuses) | {("FOUND", file) for flag, file in statuses if flag == "EOF"}
        for flag, file in sorted(needs):
            if file in self.records:
                self.status[flag, file] = next(available)
        self.discard = next(available)

    def temp(self, width=15, decimals=0, kind="N"):
        name = f"V3T{len(self.temp_fields) + 1:03}"
        if name in self.fields:
            raise ValueError(f"{self.name}: reserved helper field {name}")
        self.fields[name] = kind, width, decimals
        self.temp_fields.append(self.decl(name, width, None if kind == "A" else decimals))
        return name

    def shape(self, expression):
        if expression.startswith("'") and re.fullmatch(LITERAL, expression):
            return "A", len(expression[1:-1].replace("''", "'")), 0
        if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", expression):
            integer, _, fraction = expression.lstrip("+-").partition(".")
            return "N", len(integer) + len(fraction), len(fraction)
        symbol = re.fullmatch(r"([A-Z][A-Z0-9]*)(?:\(.*\))?", expression)
        if symbol and symbol[1] in self.fields:
            return self.fields[symbol[1]]
        substr = re.fullmatch(r"%SUBST\((.+)\)", expression)
        if substr:
            args = operands(substr[1])
            if len(args) == 3 and args[2].isdecimal():
                return "A", int(args[2]), 0
        terms = re.split(r"\s[+*-]\s", expression)
        if len(terms) > 1:
            shapes = [self.shape(term) for term in terms]
            if all(shape is not None and shape[0] == "N" for shape in shapes):
                return "N", 15, max(shape[2] for shape in shapes)
        return None

    def factor(self, expression, before, shape=None):
        if len(expression) <= 14 and (re.fullmatch(r"[A-Z][A-Z0-9]*", expression)
                                     or re.fullmatch(LITERAL, expression)
                                     or re.fullmatch(r"[+-]?\d+", expression)):
            return expression
        shape = shape or self.shape(expression)
        if shape is None:
            raise ValueError(f"cannot infer operand shape for {expression!r}")
        kind, width, decimals = shape
        temporary = self.temp(width, decimals, kind)
        before.append(f"EVAL {temporary} = {expression}")
        return temporary

    def length(self, value, before, both=False):
        last = self.temp(5)
        before += [f"EVAL {last} = 0", f"' ' | CHECKR | {value} | {last}"]
        if both:
            first = self.temp(5)
            before += [f"IF {last} > 0", f"' ' | CHECK | {value} | {first}",
                       f"EVAL {last} = {last} - {first} + 1", "ENDIF"]
        return last

    def scan(self, arguments, before):
        needle, subject = arguments[:2]
        start = arguments[2] if len(arguments) == 3 else None
        trimmed_needle = re.fullmatch(r"%TRIMR\(([A-Z][A-Z0-9]*)\)", needle)
        trimmed_subject = re.fullmatch(r"%TRIMR\(([A-Z][A-Z0-9]*)\)", subject)
        result = self.temp(5)
        before.append(f"EVAL {result} = 0")
        if trimmed_needle:
            size = self.length(trimmed_needle[1], before)
            needle = f"{trimmed_needle[1]}:{size}"
            before.append(f"IF {size} > 0")
        else:
            needle = self.factor(needle, before)
            size = None
        if trimmed_subject:
            subject = trimmed_subject[1]
            limit = self.length(subject, before)
        else:
            subject = self.factor(subject, before)
            limit = None
        if start:
            start = self.factor(start, before, ("N", 5, 0))
            subject += f":{start}"
        before.append(f"{needle} | SCAN | {subject} | {result}")
        if limit:
            offset = size or str(self.shape(arguments[0])[1])
            before += [f"IF {result} + {offset} - 1 > {limit}", f"EVAL {result} = 0", "ENDIF"]
        if trimmed_needle:
            before.append("ENDIF")
        return result

    def edit(self, value, edit, before):
        shape = self.shape(value)
        if not shape or shape[0] != "N":
            raise ValueError(f"unknown numeric shape: {value!r}")
        _, width, scale = shape
        if edit not in ("CHAR", "X", "Z", "P"):
            raise ValueError(f"unsupported numeric edit {edit} for {value!r} with scale {scale}")
        number = self.factor(value, before, shape)
        digits = self.temp(width, kind="A")
        if edit == "X":
            before.append(f" | MOVE | {number} | {digits}")
            return digits
        magnitude = self.temp(width, scale)
        first = self.temp(5)
        before += [f"EVAL {magnitude} = {number}", f"IF {magnitude} < 0",
                   f"EVAL {magnitude} = -{magnitude}", "ENDIF",
                   f" | MOVE | {magnitude} | {digits}", f"'0' | CHECK | {digits} | {first}"]
        if edit == "Z":
            before += [f"IF {first} = 0", f"EVAL {digits} = *BLANKS", "ELSE",
                       f"IF {first} > 1", f"EVAL %SUBST({digits}:1:{first}-1) = *BLANKS", "ENDIF", "ENDIF"]
            return digits
        text = self.temp(width + 1 + bool(scale), kind="A")
        if scale:
            integer = width - scale
            fraction = f"'.' + %SUBST({digits}:{integer + 1}:{scale})"
            before += [f"IF {first} = 0 OR {first} > {integer}", f"EVAL {text} = {fraction}", "ELSE",
                       f"EVAL {text} = %SUBST({digits}:{first}:{integer}-{first}+1) + {fraction}", "ENDIF"]
        else:
            before += [f"IF {first} = 0", f"EVAL {first} = {width}", "ENDIF",
                       f" | SUBST(P) | {digits}:{first} | {text}"]
        before += [f"IF {number} < 0", f"EVAL {text} = '-' + %TRIMR({text})", "ENDIF"]
        return f"%TRIMR({text})"

    def lower_bif(self, command, arguments, before):
        if command in ("DIV", "REM"):
            dividend = self.factor(arguments[0], before, ("N", 15, 0))
            divisor = self.factor(arguments[1], before, ("N", 15, 0))
            quotient = self.temp()
            before.append(f"{dividend} | DIV | {divisor} | {quotient}")
            if command == "DIV":
                return quotient
            remainder = self.temp()
            before.append(f" | MVR | | {remainder}")
            return remainder
        if command in ("ABS", "INT"):
            shape = self.shape(arguments[0])
            if command == "ABS" and (shape is None or shape[0] != "N"):
                raise ValueError(f"unknown ABS operand: {arguments[0]!r}")
            result = self.temp(shape[1], shape[2]) if command == "ABS" else self.temp()
            before.append(f"EVAL {result} = {arguments[0]}")
            if command == "ABS":
                before += [f"IF {result} < 0", f"EVAL {result} = -{result}", "ENDIF"]
            return result
        if command == "LEN":
            match = re.fullmatch(r"%(TRIM|TRIMR)\(([A-Z][A-Z0-9]*)\)", arguments[0])
            if not match:
                raise ValueError(f"unsupported length argument: {arguments[0]!r}")
            return self.length(match[2], before, both=match[1] == "TRIM")
        if command == "SCAN":
            return self.scan(arguments, before)
        return self.edit(arguments[0], "CHAR" if command == "CHAR" else arguments[1].strip("'"), before)

    def expression(self, text, before):
        parts = []
        start = 0
        while match := BIF.search(text, start):
            parts.append(text[start:match.start()])
            kind = match[1]
            if kind is None:
                parts.append(match[0])
                start = match.end()
                continue
            end = close_paren(text, match.end())
            arguments = [self.expression(arg, before) for arg in operands(text[match.end():end])]
            rebuilt = f"%{kind}({':'.join(arguments)})"
            if kind in LOWERED and not (self.name == "OVSHEET.RPGLE" and kind in {"INT", "ABS"}):
                staged = []
                fields = len(self.temp_fields)
                try:
                    rebuilt = self.lower_bif(kind, arguments, staged)
                except ValueError:
                    # Leave surviving source visible to the final diagnostic pass.
                    for index in range(fields + 1, len(self.temp_fields) + 1):
                        self.fields.pop(f"V3T{index:03}")
                    del self.temp_fields[fields:]
                else:
                    before.extend(staged)
            parts.append(rebuilt)
            start = end + 1
        return "".join(parts) + text[start:]

    def results(self, line, operation):
        file = self.records.get(line[35:49].strip())
        if not file:
            return [line]
        position = {"FOUND": 70, "EOF": 74, "EQUAL": 74}
        sets = []
        after = []
        if operation in {"READ", "READP", "READE", "READPE", "READC"} and ("EOF", file) in self.status:
            sets.append("EOF")
        if operation in {"CHAIN", "SETLL", "SETGT", "DELETE"} and ("FOUND", file) in self.status:
            if operation == "DELETE" and not line[11:25].strip():
                after.append(f"EVAL *IN{self.status['FOUND', file]:02} = *OFF")
            else:
                sets.append("FOUND")
        if operation == "SETLL" and ("EQUAL", file) in self.status:
            sets.append("EQUAL")
        if operation in {"CHAIN", "SETLL", "SETGT"} and ("EOF", file) in self.status:
            found, eof = self.status["FOUND", file], self.status["EOF", file]
            after += [f"IF *IN{found:02} = *OFF", f"EVAL *IN{eof:02} = *OFF", "ENDIF"]
        if operation == "OPEN" and ("EOF", file) in self.status:
            after.append(f"EVAL *IN{self.status['EOF', file]:02} = *OFF")
        for flag in sets:
            start = position[flag]
            line = line.ljust(76)
            if line[start:start + 2].strip():
                raise ValueError(f"{self.name}: result-indicator collision: {line}")
            line = line[:start] + f"{self.status[flag, file]:02}" + line[start + 2:]
        # V3R2 requires the result slots even where the application never reads
        # the flag. Use an otherwise unused indicator, keeping error slots.
        if file in self.disk_files:
            required = {"CHAIN": 70, "READ": 74, "READP": 74, "READE": 74, "READPE": 74}.get(operation)
            if required is not None and not line[required:required + 2].strip():
                line = line.ljust(76)
                line = line[:required] + f"{self.discard:02}" + line[required + 2:]
        return [line.rstrip(), *self.emit("\n".join(after))]

    def rewrite(self, group):
        line = group[0]
        if line[5:6] == "H":
            control = line.replace("DFTACTGRP(*YES)", "").replace("H  ", "H ", 1).rstrip()
            return [] if control.strip() == "H" else [control]
        if self.quote and line[5:21].strip() == "DQTXT":
            return [line.replace("VARYING", "").rstrip()]
        if not is_calc(line):
            return group
        op = opcode(line)
        operation = op.split("(")[0]
        if op == "BEGSR":
            if self.subroutine:
                raise ValueError(f"{self.name}: nested RPG subroutine")
            self.subroutine = line[11:25].strip()
        elif op == "ENDSR":
            if not self.subroutine:
                raise ValueError(f"{self.name}: unmatched ENDSR")
            self.subroutine = ""
        if op == "TIME":
            target = line[49:63].strip()
            if self.fields.get(target, (None,))[0] == "Z":
                self.clock = True
                return self.emit(f"EXSR V3CLOCK\n | MOVE | NTCISO | {target}")
            if self.fields.get(target, (None,))[0] != "N":
                raise ValueError(f"{self.name}: unknown TIME result type: {target}")
        if self.quote and self.subroutine == "QUOTE" and op == "CLEAR" and line[49:63].strip() == "QTXT":
            return group + self.emit("EVAL V3QLEN = 0")
        if op not in EXTENDED:
            if operation in {"READ", "READP", "READE", "READPE", "READC", "CHAIN", "SETLL", "SETGT", "DELETE", "OPEN"}:
                return self.results(line, operation)
            return group
        text = " ".join(part[35:].strip() for part in group)
        before = []
        if self.quote:
            if self.subroutine == "QUOTE" and text.startswith("QTXT = QTXT + "):
                value = text[len("QTXT = QTXT + "):]
                return self.emit(f"EVAL V3QLEN = V3QLEN + 1\nEVAL %SUBST(QTXT:V3QLEN:1) = {value}")
            if self.subroutine != "QUOTE" and "QTXT" in text:
                text = re.sub(r"\bQTXT\b", "%TRIMR(QTXT)", text)
        text = STATUS.sub(lambda m: (
            f"(*IN{self.status[m[1], m[2]]:02} = {'*OFF' if m[1] == 'FOUND' else '*ON'})"
            if (m[1], m[2]) in self.status else m[0]
        ), text)
        text = self.expression(text, before)
        if op == "DOW" and before:
            # A lowered condition must be reevaluated on each iteration.
            return self.emit("\n".join(["DOW 1 = 1", *before, f"IF NOT ({text})", "LEAVE", "ENDIF"]))
        if op in {"DOU", "WHEN", "ELSEIF", "AND", "OR"} and before:
            raise ValueError(f"{self.name}: misplaced lowered conditional: {text}")
        if not before and text == " ".join(part[35:].strip() for part in group):
            return group
        return self.emit("\n".join([*before, f"{op} {text}"]))

    def lower_selects(self):
        """Expand SELECTs with expression preludes into lazy nested branches."""
        active = []
        blocks = {}
        for index, group in enumerate(self.groups):
            first = group[0]
            op = opcode(first) if is_calc(first) else ""
            if op == "SELECT":
                active.append((index, []))
            elif op in {"WHEN", "OTHER"}:
                active[-1][1].append(index)
            elif op == "ENDSL":
                begin, branches = active.pop()
                if any(re.search(r"%(?:DIV|REM|LEN|SCAN|CHAR|EDITC|ABS|INT)\(",
                                 " ".join(self.groups[branch])) for branch in branches):
                    blocks[begin] = (index, branches)
        replacements = {}
        for begin, (end, branches) in blocks.items():
            replacements[begin] = []
            count = 0
            for branch in branches:
                group = self.groups[branch]
                if opcode(group[0]) == "OTHER":
                    replacements[branch] = self.emit("ELSE")
                else:
                    condition = " ".join(line[35:].strip() for line in group)
                    replacements[branch] = self.emit(("ELSE\n" if count else "") + f"IF {condition}")
                    count += 1
            replacements[end] = self.emit("ENDIF\n" * count)
        self.groups = [
            single for index, group in enumerate(self.groups)
            for single in (statements(replacements[index]) if index in replacements else [group])
        ]

    def build(self, env):
        self.lower_selects()
        result = [line for group in self.groups for line in self.rewrite(group)]
        if self.subroutine:
            raise ValueError(f"{self.name}: unclosed RPG subroutine {self.subroutine}")
        if self.clock:
            clock_fields = [
                self.decl("NTCIN", 10, kw="INZ('*CURRENT')"),
                self.decl("NTCOUT", 10, kw="INZ('*YYMD')"),
                self.decl("NTCDUMMY", 1), self.decl("NTC17", 17), self.decl("NTCISO", 26),
                env["D"]("NTCERR", "S", 9, "B", 0),
            ]
            self.temp_fields.extend(clock_fields)
            result += self.emit(env["NOTE_CLOCK"].replace("GETTS | BEGSR", "V3CLOCK | BEGSR"))
        if self.quote:
            self.temp_fields.append(self.decl("V3QLEN", 5, 0))
        if self.temp_fields:
            first = next(i for i, line in enumerate(result) if is_calc(line))
            result[first:first] = self.temp_fields
        return result


def replace_subroutine(lines, name, body, emit):
    """Change one reviewed administrative operation without changing other options."""
    start = next(i for i, line in enumerate(lines) if line[11:25].strip() == name and opcode(line) == "BEGSR")
    end = next(i for i in range(start + 1, len(lines)) if opcode(lines[i]) == "ENDSR")
    lines[start + 1:end] = emit(body)


def bind_suite(src, env, library, menu, jobq, outq):
    """Bind the menu, profile creation and reminder control to one deployment."""
    emit, decl = env["rpg"], env["S"]
    src["OFFMNUC.CLLE"] = [
        "/* OFFMNUC - program behind the isolated OfficeVibes menu */",
        "PGM        PARM(&MNU &MNULIB &RTNCDE)",
        "  DCL        VAR(&MNU)    TYPE(*CHAR) LEN(10)",
        "  DCL        VAR(&MNULIB) TYPE(*CHAR) LEN(10)",
        "  DCL        VAR(&RTNCDE) TYPE(*CHAR) LEN(2)",
        f"  IF COND((&MNU *NE '{menu}') *OR (&MNULIB *NE '{library}')) THEN(DO)",
        "    SNDPGMMSG MSGID(CPF9898) MSGF(QSYS/QCPFMSG) +",
        "      MSGDTA('Unexpected OfficeVibes menu binding.') MSGTYPE(*ESCAPE)",
        "  ENDDO",
        f"  ADDLIBLE   LIB({library}) POSITION(*FIRST)",
        "  MONMSG     MSGID(CPF2103)",
        f"  CALL       PGM({library}/OFFMENU)",
        "  CHGVAR     VAR(&RTNCDE) VALUE(X'FFFF')",
        "ENDPGM",
    ]
    user = src["OVUSRM.RPGLE"]
    groups = statements(user)
    matches = 0
    for group in groups:
        if "INLMNU(OFFICE/OFFICE)" in " ".join(group):
            text = " ".join(line[35:].strip() for line in group)
            group[:] = emit("EVAL " + text.replace("INLMNU(OFFICE/OFFICE)", f"INLMNU({library}/{menu})"))
            matches += 1
    if matches != 1:
        raise ValueError("OVUSRM profile initial-menu binding disappeared")
    src["OVUSRM.RPGLE"] = [line for group in groups for line in group]

    admin = src["OVADM.RPGLE"]
    first = next(i for i, line in enumerate(admin) if is_calc(line))
    admin[first:first] = [decl("V3RACT", 1), decl("V3RGO", 1)]
    for name, action, tag, success, failure in (
        ("REMON", "O", "REMINDON", "Reminder service submitted.", "Reminder start refused. See the job log."),
        ("REMOFF", "C", "REMINDOFF", "Reminder shutdown requested.", "Reminder stop refused. See the job log."),
    ):
        replace_subroutine(admin, name, f"""
EVAL V3RACT = '{action}'
 | CALL | 'OVRCTL' | | 50
 | PARM | | V3RACT
 | PARM | | V3RGO
IF *IN50 = *ON
EVAL MSG = '{failure}'
ELSE
EVAL MSG = '{success}'
EVAL LACT = '{tag}'
EVAL LTXT = MSG
EXSR LOGIT
ENDIF
EVAL *IN50 = *OFF
EVAL CMD = *BLANKS
""", emit)
    reminder = src["OVREMD.RPGLE"]
    first = next(i for i, line in enumerate(reminder) if is_calc(line))
    reminder[first:first] = [decl("V3RACT", 1), decl("V3RGO", 1)]
    loop = next(i for i, line in enumerate(reminder) if opcode(line) == "DOW")
    reminder[loop + 1:loop + 1] = emit("""
EVAL V3RACT = 'R'
EVAL V3RGO = 'N'
 | CALL | 'OVRCTL' | | 50
 | PARM | | V3RACT
 | PARM | | V3RGO
IF *IN50 = *ON OR V3RGO <> 'Y'
LEAVE
ENDIF
""")
    delay_tail = emit("EVAL CMD = 'DLYJOB DLY(20)'\nEXSR RUNCMD\nEVAL *IN50 = *OFF\nENDDO")
    delays = [index for index, line in enumerate(reminder) if line == delay_tail[0]]
    if len(delays) != 1 or reminder[delays[0]:delays[0] + len(delay_tail)] != delay_tail:
        raise ValueError("OVREMD delay-loop tail changed")
    delay = delays[0]
    reminder[delay:delay + len(delay_tail)] = emit("""
EVAL CMD = 'DLYJOB DLY(20)'
EXSR RUNCMD
IF *IN50 = *ON
LEAVE
ENDIF
ENDDO
""")
    exit_line = next(i for i, line in enumerate(reminder) if "*INLR = *ON" in line)
    reminder[exit_line:exit_line] = emit("""
EVAL V3RACT = 'X'
 | CALL | 'OVRCTL' | | 50
 | PARM | | V3RACT
 | PARM | | V3RGO
""")
    # An installation owns the token; a stop changes it for cooperative shutdown.
    # Only the exact job reported by CPC1221 may poll or clear that token.
    state = f"{library}/OVREMID"
    src["OVRCTL.CLLE"] = f"""/* OVREMID is an exclusively owned CHAR(27) data area. */
PGM PARM(&ACT &GO)
  DCL VAR(&ACT) TYPE(*CHAR) LEN(1)
  DCL VAR(&GO) TYPE(*CHAR) LEN(1)
  DCL VAR(&OWN) TYPE(*CHAR) LEN(1) VALUE('N')
  DCL VAR(&STATE) TYPE(*CHAR) LEN(27)
  DCL VAR(&MSGID) TYPE(*CHAR) LEN(7)
  DCL VAR(&DATA) TYPE(*CHAR) LEN(256)
  DCL VAR(&JOB) TYPE(*CHAR) LEN(10)
  DCL VAR(&USER) TYPE(*CHAR) LEN(10)
  DCL VAR(&NBR) TYPE(*CHAR) LEN(6)
  DCL VAR(&SELF) TYPE(*CHAR) LEN(26)
  MONMSG MSGID(CPF0000 MCH0000) EXEC(GOTO CMDLBL(FAILED))
  CHGVAR VAR(&GO) VALUE('N')
  ALCOBJ OBJ(({state} *DTAARA *EXCL)) WAIT(10)
  CHGVAR VAR(&OWN) VALUE('Y')
  RTVDTAARA DTAARA({state} *ALL) RTNVAR(&STATE)
  IF COND(&ACT *EQ 'O') THEN(DO)
    IF COND(&STATE *NE ' ') THEN(GOTO CMDLBL(FAILED))
    CHGDTAARA DTAARA({state} *ALL) VALUE('P')
    SBMJOB CMD(CALL PGM({library}/OVREMD)) JOB(OVREMIND) +
      JOBQ({jobq}) INLLIBL(*CURRENT) MSGQ(*NONE) +
      OUTQ({library}/{outq})
    RCVMSG MSGTYPE(*COMP) RMV(*NO) MSGID(&MSGID) MSGDTA(&DATA)
    IF COND((&MSGID *NE 'CPC1221') *OR +
      (%SST(&DATA 1 10) *NE 'OVREMIND') *OR +
      (%SST(&DATA 11 10) *EQ ' ') *OR +
      (%SST(&DATA 21 6) *EQ ' ')) THEN(GOTO CMDLBL(FAILED))
    CHGDTAARA DTAARA({state} *ALL) +
      VALUE('R' *CAT %SST(&DATA 1 26))
  ENDDO
  ELSE CMD(IF COND(&ACT *EQ 'C') THEN(DO))
    IF COND(%SST(&STATE 1 1) *NE 'R') THEN(GOTO CMDLBL(FAILED))
    CHGDTAARA DTAARA({state} (1 1)) VALUE('S')
  ENDDO
  ELSE CMD(IF COND((&ACT *EQ 'R') *OR (&ACT *EQ 'X')) THEN(DO))
    RTVJOBA JOB(&JOB) USER(&USER) NBR(&NBR)
    CHGVAR VAR(&SELF) VALUE(&JOB *CAT &USER *CAT &NBR)
    IF COND((&JOB *EQ 'OVREMIND') *AND +
      (&SELF *EQ %SST(&STATE 2 26))) THEN(DO)
      IF COND((&ACT *EQ 'R') *AND (%SST(&STATE 1 1) *EQ 'R')) +
        THEN(CHGVAR +
        VAR(&GO) VALUE('Y'))
      IF COND((&ACT *EQ 'X') *OR (%SST(&STATE 1 1) *EQ 'S')) +
        THEN(CHGDTAARA +
        DTAARA({state} *ALL) VALUE(' '))
    ENDDO
  ENDDO
  ELSE CMD(GOTO CMDLBL(FAILED))
  DLCOBJ OBJ(({state} *DTAARA *EXCL))
  RETURN
FAILED:
  IF COND(&OWN *EQ 'Y') THEN(DO)
    DLCOBJ OBJ(({state} *DTAARA *EXCL))
    MONMSG MSGID(CPF0000 MCH0000)
  ENDDO
  SNDPGMMSG MSGID(CPF9898) MSGF(QSYS/QCPFMSG) +
    MSGDTA('Reminder control refused; reconcile OVREMID and the job log.') +
    MSGTYPE(*ESCAPE)
ENDPGM""".splitlines()


def guard_timed_reads(src, emit):
    """Reconcile both results before Chat or Games can process workstation input."""
    for name in ("OVCHAT", "OVGAME"):
        lines = src[f"{name}.RPGLE"]
        read = emit(f" | READ | {name} | | 5152")[0]
        old = emit("IF *IN51 = *ON\nEVAL *IN51 = *OFF")
        matches = [index for index, line in enumerate(lines) if line == read]
        if len(matches) != 1:
            raise ValueError(f"{name}: expected one timed workstation read")
        start = matches[0] + 1
        if lines[start:start + len(old)] != old:
            raise ValueError(f"{name}: timed workstation read guard changed")
        lines[start:start + len(old)] = emit("""
IF *IN51 = *ON OR *IN52 = *ON
EVAL *IN51 = *OFF
EVAL *IN52 = *OFF
""")


def guard_timed_writes(env):
    """Drain RC0412 input before the next workstation output."""
    src, emit = env["SRC"], env["rpg"]
    clear_write = "EVAL *IN53 = *OFF"
    dispatch = {
        "OVGAME": (("TETRIS", "FULLW"),),
        "OVCHAT": (("CHATSCR", None),),
        "OVCAL": (("PMENU", None), ("SAVR", "FULLS")),
    }
    for name, screens in dispatch.items():
        lines = src[f"{name}.RPGLE"]
        if any("*IN53" in line for line in lines) or any(
            "53" in line[70:76] for line in lines if is_calc(line) and opcode(line) not in EXTENDED
        ) or any(line[6:16].strip() == "DSPRC" for line in lines if line[5:6] == "D"):
            raise ValueError(f"{name}: invite recovery feedback or result already in use")
        cursor = next(i for i, line in enumerate(lines) if line.startswith("     D CSRLOC "))
        lines.insert(cursor + 1, env["D"](" DSPRC", "", 404, "A", frm=401))
        first_calc = next(i for i, line in enumerate(lines) if is_calc(line))
        field = env["D"]
        lines[first_calc:first_calc] = [
            field("DSPACT", "S", 13, "A"), field("DSPCODE", "S", 5, "A"),
            field("DSPTEXT", "S", 80, "A"), field("DSPLEN", "S", 9, "B", 0, kw="INZ(80)"),
            field("DSPMID", "S", 7, "A", kw="INZ(*BLANKS)"),
            field("DSPMSGF", "S", 20, "A", kw="INZ(*BLANKS)"),
            field("DSPTYPE", "S", 10, "A", kw="INZ('*DIAG')"),
            field("DSPQUEUE", "S", 10, "A", kw="INZ('*')"),
            field("DSPCNT", "S", 9, "B", 0, kw="INZ(0)"),
            field("DSPMKEY", "S", 4, "A"), field("DSPERR", "S", 9, "B", 0, kw="INZ(0)"),
        ]
        for screen, full in screens:
            write = lines.index(emit(f"WRITE {screen}")[0])
            invite = max(i for i in range(write) if lines[i] == emit("EVAL *IN45 = *ON")[0])
            blank = lines.index(emit("WRITE BLANK")[0], invite, write)
            if full and lines[write + 1] != emit(f"EVAL {full} = '0'")[0]:
                raise ValueError(f"{name}/{screen}: timed frame state changed")
            after_write = f"ELSE\nEVAL {full} = '0'\n" if full else ""
            lines[write:write + 1 + bool(full)] = emit(f"""
IF *IN53 = *OFF
EVAL DSPACT = 'WRITE {screen}'
 | WRITE | {screen} | | 53
ENDIF
* RC0412 means the preceding invited input must be read first.
IF *IN53 = *ON
IF DSPRC <> '0412'
EXSR DSPFAIL
LEAVE
ENDIF
{after_write}ENDIF
""")
            lines[blank:blank + 1] = emit("EVAL DSPACT = 'WRITE BLANK'\n | WRITE | BLANK | | 53")
            lines[invite:invite] = emit(clear_write)
            read = lines.index(emit(f" | READ | {name} | | 5152")[0], invite)
            read_guard = emit("IF *IN51 = *ON OR *IN52 = *ON\nEVAL *IN51 = *OFF\nEVAL *IN52 = *OFF")
            end_guard = read + 1 + len(read_guard)
            if lines[read + 1:end_guard] != read_guard:
                raise ValueError(f"{name}/{screen}: timed read guard changed")
            lines[end_guard:end_guard] = emit(f"""
IF *IN53 = *ON
EVAL DSPACT = 'READ {name}'
EXSR DSPFAIL
LEAVE
ENDIF
""")

        def replace(old, new):
            original = emit(old)
            matches = [i for i in range(len(lines)) if lines[i:i + len(original)] == original]
            if len(matches) != 1:
                raise ValueError(f"{name}: expected one timed input branch for {old!r}, got {len(matches)}")
            index = matches[0]
            lines[index:index + len(original)] = emit(new)

        if name == "OVGAME":
            replace("EXSR TETRS", "EXSR TETRS\nIF *IN53 = *ON\nLEAVE\nENDIF")
            replace("ITER\nENDIF\nELSE\nEVAL *IN45 = *OFF\nEVAL *IN46 = *OFF\nEXFMT TETRIS",
                    f"ITER\nENDIF\n{clear_write}\nELSE\nEVAL *IN45 = *OFF\nEVAL *IN46 = *OFF\nEXFMT TETRIS")
        else:
            replace("ELSE\nEVAL GOTKEY = '1'\nENDIF\nENDDO\nIF GOTKEY = '0'", f"""
ELSE
{clear_write}
EVAL GOTKEY = '1'
ENDIF
ENDDO
IF *IN53 = *ON
LEAVE
ENDIF
IF GOTKEY = '0'
""")
        if name == "OVCAL":
            replace("ITER\nENDIF\nLEAVE\nENDDO\nEVAL FRAME = 0", f"""
ITER
ENDIF
* Recovery before the first saver frame delivers a menu key.
IF *IN53 = *ON AND FULLS = '1'
EVAL GOTKEY = '1'
ENDIF
{clear_write}
LEAVE
ENDDO
EVAL FRAME = 0
""")
            saver_end = "EVAL FRAME = 0\nEVAL *IN45 = *OFF\nEVAL *IN46 = *OFF"
            replace(f"{saver_end}\nEVAL *IN03 = *OFF\nEVAL *IN12 = *OFF\n | ENDSR |",
                    f"{saver_end}\nIF GOTKEY = '0'\nEVAL *IN03 = *OFF\nEVAL *IN12 = *OFF\nENDIF\n | ENDSR |")

        lines.extend(emit(f"""
DSPFAIL | BEGSR
 | MOVE | DSPSTS | DSPCODE
EVAL DSPTEXT = '{name}: ' + %TRIMR(DSPACT) + ' failed. RPG status=' + DSPCODE + ' RC=' + DSPRC
 | CALL | 'QMHSNDPM'
 | PARM | | DSPMID
 | PARM | | DSPMSGF
 | PARM | | DSPTEXT
 | PARM | | DSPLEN
 | PARM | | DSPTYPE
 | PARM | | DSPQUEUE
 | PARM | | DSPCNT
 | PARM | | DSPMKEY
 | PARM | | DSPERR
 | ENDSR
"""))


def adapt(env, library, menu, jobq, outq):
    """Start the complete native build with the verified Notes/print payload preserved."""
    src = env["SRC"]
    repair_drift(src, env["rpg"])
    env["emit_v3r2_notes"]()
    env["emit_v3r2_notes_print"]()
    protected = {name: list(src[name]) for name in (
        "OVNOTE.RPGLE", "OVNOTE.DDS", "OVNOTEP.DDS", "OVPRT.RPGLE", "OVPRTF.DDS",
    )}
    bind_suite(src, env, library, menu, jobq, outq)
    guard_timed_reads(src, env["rpg"])
    for name in sorted(src):
        if name.endswith(".RPGLE") and name not in protected:
            src[name] = Member(name, src[name], src, env).build(env)
    del src["BLDOFF.CLLE"]
    return protected


def audit(src, protected, adapters, library, menu, jobq, outq):
    """Surface unresolved compiler constructs and record the installation binding."""
    for name, lines in protected.items():
        if src.get(name) != lines:
            raise ValueError(f"validated member changed: {name}")
    if "BLDOFF.CLLE" in src:
        raise ValueError("destructive upstream installer is excluded")
    findings = []
    for name, lines in sorted(src.items()):
        if name.endswith(".RPGLE"):
            for number, line in enumerate(lines, 1):
                if (line[5:6] == "H" and "DFTACTGRP(" in line) or (
                    line[5:6] == "D" and re.search(r"\bVARYING\b", line[43:])
                ):
                    findings.append({"file": name, "line": number, "code": "unlowered-specification"})
                if not is_calc(line):
                    continue
                if opcode(line) in {"+", "EVALR"}:
                    findings.append({"file": name, "line": number, "code": "unlowered-opcode",
                                     "opcode": opcode(line)})
                tokens = {m[1] for m in BIF.finditer(line[35:]) if m[1]} & (LOWERED | {"FOUND", "EOF", "EQUAL", "OPEN"})
                if tokens:
                    findings.append({"file": name, "line": number, "code": "unlowered-bif", "operands": sorted(tokens)})
    for module in ("gv3mail", "gv3apps"):
        if module not in adapters:
            findings.append({"code": "missing-adapter", "module": module})
    return {"release": "V3R2M0", "stage": "offline candidate; host compile and runtime required", "library": library,
            "menu": menu, "outq": f"{library}/{outq}", "reminder_jobq": jobq,
            "reminder_state": f"{library}/OVREMID CHAR(27) blank initially",
             "excluded": ["BLDOFF.CLLE"], "adapters": adapters,
            "members": sorted(src),
            "source_sha256": {name: hashlib.sha256(("\n".join(lines) + "\n").encode("ascii")).hexdigest()
                              for name, lines in sorted(src.items())},
            "target_gates": ["qualified source readback and compiler listings for every active member",
                             "decimal edit, overflow and signed division/remainder cases",
                             "Calendar, Chat and Games timed workstation I/O",
                             "first-user enrollment and ordinary-user feature/authority matrix",
                             "private reminder queue, exact submit receipt and cooperative stop"],
            "blockers": findings}
