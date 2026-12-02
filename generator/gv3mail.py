"""Adapt the native mail, messages, group and directory RPG members after the V3R2 common pass."""

from __future__ import annotations

import re

MEMBERS = ("OVMAIL.RPGLE", "OVMSGS.RPGLE", "OVGRPM.RPGLE", "OVUSRL.RPGLE")

RECORD_FILES = {
    "MAILREC": "OVMAILP",
    "MSGREC": "OVMSGP",
    "GRPREC": "OVGRPP",
    "USERREC": "OVUSERP",
}
EOF_INDICATORS = {"OVMAILP": "52", "OVMSGP": "52", "OVGRPP": "55", "OVUSERP": "56"}
READ_OPS = {"READ", "READP", "READE", "READPE"}
FILE_STATUS_OPS = READ_OPS | {"CHAIN", "SETLL"}
EXPRESSION_OPS = {"", "DOW", "DOU", "ELSEIF", "EVAL", "EVALR", "FOR", "IF", "WHEN"}
RESULT_STARTS = (70, 72, 74)
SPARE_INDICATORS = tuple(str(number) for number in (*range(57, 60), *range(81, 100)))
LITERAL_INDICATOR = re.compile(r"\*IN([0-9]{2})(?![0-9])")
DYNAMIC_INDICATOR = re.compile(r"\*IN\s*\(([^()]*)\)")
DDS_KEY_INDICATOR = re.compile(r"C[AF][0-9]{2}\(\s*([0-9]{2})(?![0-9])")
STATUS = re.compile(r"(NOT )?%(EOF|FOUND|EQUAL)\(([A-Z0-9]+)\)")
# OVUSERP supplies 10A user ID, 30A name and 20A department with two separators.
DIRECTORY_SEARCH_WIDTH = 10 + 30 + 20 + 2
DIRECTORY_FILTER = (
    "     C                   IF        USSTAT = 'A' AND (UNEED = *BLANKS OR",
    "     C                             %SCAN(%TRIMR(UNEED):ULINE) > 0)",
)
DIRECTORY_CHECK = (
    "     C                   EVAL      POS = 1",
    "     C                   IF        UNEED <> *BLANKS",
    "     C     ' '           CHECKR    UNEED         NLEN",
    "     C                   EVAL      POS = 0",
    "     C     UNEED:NLEN    SCAN      ULINE         POS",
    "     C                   ENDIF",
    "     C                   IF        USSTAT = 'A' AND POS > 0",
)
NOTIFY_START = "     C                   EVAL      CMD = 'SNDMSG MSG(''' + QTXT + ''') TOUSR(' +"
NOTIFY_START_FIXED = (
    "     C                   EVAL      CMD = 'SNDMSG MSG(''' + %TRIMR(QTXT) +",
    "     C                             ''') TOUSR(' +",
)


def _operation(line: str) -> tuple[str, str]:
    """Read the operation and file operand from a generated C specification.

    :param line: One unsequenced, fixed-format RPG source line.
    :return: The base opcode and resolved physical file name or operand.
    """
    if line[5:6] != "C":
        return "", ""
    opcode = line[25:35].strip().partition("(")[0]
    operand = line[35:49].strip()
    return opcode, RECORD_FILES.get(operand, operand)


def _emit_indicator(lines: list[str], index: int, start: int, fallback: str) -> str:
    """Use an existing result indicator or write one into the selected columns.

    :param lines: The member being adapted.
    :param index: Index of the matching I/O operation.
    :param start: Zero-based index of the first result column.
    :param fallback: Result indicator to use when the columns are empty.
    :return: The indicator number in the final operation.
    """
    line = lines[index].ljust(76)
    indicator = line[start : start + 2].strip() or fallback
    if not re.fullmatch(r"[0-9]{2}", indicator):
        raise ValueError(f"Unsupported RPG result indicator {indicator!r}: {lines[index]}")
    if any(line[other : other + 2] == indicator for other in RESULT_STARTS if other != start):
        raise ValueError(f"Conflicting RPG result indicator {indicator}: {lines[index]}")
    lines[index] = (line[:start] + indicator + line[start + 2 :]).rstrip()
    return indicator


def _active_indicators(lines: list[str], display: list[str]) -> set[str]:
    """Collect RPG and associated DDS indicators before assigning file results."""
    used = set()
    for line in lines:
        used.update(LITERAL_INDICATOR.findall(line))
        # The pinned dynamic uses select or clear only the list indicators 61-80.
        # An unrecognized index makes the fallback pool unsafe to allocate.
        for index in DYNAMIC_INDICATOR.findall(line):
            if not re.fullmatch(r"60\s*\+\s*(?:I|ROW)", index.strip()):
                used.update(str(number) for number in range(1, 100))
        if line[5:6] == "C":
            used.add(line[9:11])
            opcode, _ = _operation(line)
            if opcode not in EXPRESSION_OPS:
                results = [line[start : start + 2] for start in RESULT_STARTS]
                assigned = [indicator for indicator in results if indicator.isdigit()]
                if opcode in FILE_STATUS_OPS and len(assigned) != len(set(assigned)):
                    raise ValueError(f"Conflicting RPG result indicators: {line}")
                used.update(assigned)
    for line in display:
        if line[5:6] == "A" and line[6:7] != "*":
            used.update(re.findall(r"[0-9]{2}", line[6:16]))
            used.update(DDS_KEY_INDICATOR.findall(line[44:]))
    return used


def _adapt_member(lines: list[str], display: list[str]) -> None:
    """Lower residual file-status and native directory expressions.

    :param lines: The generated member to mutate in place.
    :param display: DDS for the WORKSTN file associated with the member.
    """
    active = _active_indicators(lines, display)
    allocated: dict[str, str] = {}

    def available_indicator(preferred: str) -> str:
        """Reuse the adapter's matching status role or reserve an unused indicator."""
        if preferred not in allocated:
            for indicator in (preferred, *SPARE_INDICATORS):
                if indicator not in active:
                    allocated[preferred] = indicator
                    active.add(indicator)
                    break
            else:
                raise ValueError(f"No unused RPG file-status indicator for slot {preferred}")
        return allocated[preferred]

    operations = [_operation(line) for line in lines]
    by_file = {
        file: [i for i, (opcode, operand) in enumerate(operations) if operand == file and opcode in READ_OPS]
        for file in EOF_INDICATORS
    }

    for index, line in enumerate(lines):

        def replace_status(match: re.Match[str]) -> str:
            """Lower the matched expression using its linked RPG I/O result."""
            negated, bif, file = match.groups()
            if bif == "EOF":
                reads = by_file[file]
                if not reads:
                    raise ValueError(f"No sequential read for {file}: {line}")
                # Keep both the priming read and loop-tail read on the same indicator.
                assigned = {lines[i][74:76].strip() for i in reads} - {""}
                if len(assigned) > 1:
                    raise ValueError(f"Inconsistent sequential result indicators for {file}: {sorted(assigned)}")
                indicator = next(iter(assigned)) if assigned else available_indicator(EOF_INDICATORS[file])
                for i in reads:
                    _emit_indicator(lines, i, 74, indicator)
                on = not negated
            else:
                opcode, column, fallback = ("CHAIN", 70, "53") if bif == "FOUND" else ("SETLL", 74, "54")
                if index == 0 or operations[index - 1] != (opcode, file):
                    raise ValueError(f"Expected {opcode} on {file} immediately before: {line}")
                existing = lines[index - 1][column : column + 2].strip()
                indicator = _emit_indicator(lines, index - 1, column, existing or available_indicator(fallback))
                on = bool(negated) if bif == "FOUND" else not negated
            return f"*IN{indicator} = {'*ON' if on else '*OFF'}"

        if line[5:6] == "C" and line[25:35].strip() in {"IF", "DOW"}:
            lines[index] = STATUS.sub(replace_status, line)
    for index in range(len(lines) - 1):
        if tuple(lines[index : index + 2]) == DIRECTORY_FILTER:
            lines[index : index + 2] = DIRECTORY_CHECK
            break
    if NOTIFY_START in lines:
        index = lines.index(NOTIFY_START)
        lines[index : index + 1] = NOTIFY_START_FIXED


def adapt(src: dict[str, list[str]]) -> None:
    """Adapt the four native RPG members in a generated source mapping.

    The common pass owns shared H-spec, clock, string/number conversion and bounded
    command quoting. This pass fills residual mail-family I/O indicators, the
    directory's compound search and fixed-buffer notification composition when
    those expressions still exist.

    :param src: Generated source members keyed by filename, mutated in place.
    """
    for name in MEMBERS:
        _adapt_member(src[name], src.get(name.replace(".RPGLE", ".DDS"), []))

    directory = src["OVUSRL.RPGLE"]
    for index, line in enumerate(directory):
        if line[5:6] == "D" and line[6:21].strip() == "ULINE" and int(line[32:39]) < DIRECTORY_SEARCH_WIDTH:
            directory[index] = f"{line[:32]}{DIRECTORY_SEARCH_WIDTH:7}{line[39:]}"
            break
