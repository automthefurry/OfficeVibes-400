/* Private OVSHEET ILE C PGM. See the fixed-width argv contract in README. */
#include <float.h>
#include <limits.h>
#include <math.h>
#include <string.h>

#if CHAR_BIT != 8 || FLT_RADIX != 2 || DBL_MANT_DIG != 53 || DBL_MAX_EXP != 1024
#error Binary64 double required
#endif
#if '0' > CHAR_MAX
#error Select unsigned plain char for the native text buffers
#endif
typedef char binary64_size[sizeof(double) == 8 ? 1 : -1];

#define ROWS 99
#define COLS 8
#define CELLS (ROWS * COLS)
#define TEXT 30

struct sheet {
    const char *text;
    char *types;
    char *values;
};

struct parser {
    const char *text;
    int pos;
    int end;
    const struct sheet *sheet;
};

static double abs_value(double value)
{
    return value < 0.0 ? -value : value;
}

static int finite_value(double value)
{
    return value == value && value <= DBL_MAX && value >= -DBL_MAX;
}

static int calculate(char op, double a, double b, double *out)
{
    double aa = abs_value(a), ab = abs_value(b);
    volatile double next;

    if (!finite_value(a) || !finite_value(b))
        return 0;
    if (op == '+' || op == '-') {
        if (op == '-')
            b = -b;
        if (((a > 0.0 && b > 0.0) || (a < 0.0 && b < 0.0))
                && aa > DBL_MAX - ab)
            return 0;
        next = a + b;
    } else if (op == '*') {
        if (ab > 1.0 && aa > DBL_MAX / ab)
            return 0;
        next = a * b;
    } else if (op == '/') {
        if (b == 0.0 || (ab < 1.0 && aa > DBL_MAX * ab))
            return 0;
        next = a / b;
    } else {
        return 0;
    }
    if (!finite_value(next))
        return 0;
    *out = next;
    return 1;
}

static double read_value(const char *bytes)
{
    double value;
    memcpy(&value, bytes, 8);
    return value;
}

static void write_cell(struct sheet *sheet, int index, char kind, double value)
{
    sheet->types[index] = kind;
    memcpy(sheet->values + index * 8, &value, 8);
}

static char peek(const struct parser *p)
{
    return p->pos < p->end ? p->text[p->pos] : '\0';
}

static char upper(char ch)
{
    static const char lower[] = "abcdefghijklmnopqrstuvwxyz";
    static const char caps[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";
    const char *where = ch ? strchr(lower, ch) : NULL;
    return where ? caps[where - lower] : ch;
}

static int digit(char ch)
{
    return ch >= '0' && ch <= '9';
}

static int column(char ch)
{
    static const char cols[] = "ABCDEFGH";
    const char *where = ch ? strchr(cols, upper(ch)) : NULL;
    return where ? (int)(where - cols) : -1;
}

static int number(struct parser *p, double *out)
{
    double value = 0.0;
    double scale = 0.0;
    double term;
    int negative = peek(p) == '-';
    int dot = 0, seen = 0;
    char ch;

    if (negative)
        ++p->pos;
    while ((ch = peek(p)) != '\0') {
        if (digit(ch)) {
            seen = 1;
            if (dot) {
                if (!calculate('*', (double)(ch - '0'), scale, &term)
                        || !calculate('+', value, term, &value)
                        || !calculate('/', scale, 10.0, &scale))
                    return 0;
            } else {
                /* Preserve the original 1-based SCAN digit arithmetic. */
                if (!calculate('*', value, 10.0, &term)
                        || !calculate('+', term, (double)(ch - '0' + 1), &term)
                        || !calculate('-', term, 1.0, &value))
                    return 0;
            }
        } else if (ch == '.' && !dot) {
            dot = 1;
            scale = 0.1;
        } else {
            break;
        }
        ++p->pos;
    }
    *out = negative ? 0.0 - value : value;
    return seen;
}

static int reference(struct parser *p, int *row, int *col)
{
    *col = column(peek(p));
    *row = 0;
    if (*col < 0)
        return 0;
    ++p->pos;
    if (digit(peek(p)))
        *row = p->text[p->pos++] - '0';
    if (digit(peek(p)))
        *row = *row * 10 + (p->text[p->pos++] - '0');
    return *row >= 1 && *row <= ROWS;
}

static int take(struct parser *p, char ch)
{
    if (peek(p) != ch)
        return 0;
    ++p->pos;
    return 1;
}

static int range_value(struct parser *p, double *out)
{
    char fn[6];
    int n = 0, row, col, first_row, last_row, first_col, last_col, count = 0;
    int index;
    double value, sum = 0.0, min = 0.0, max = 0.0;
    int total_ok = 1;
    char ch;

    while (n < 5 && (ch = upper(peek(p))) != '\0'
            && strchr("ABCDEFGHIJKLMNOPQRSTUVWXYZ", ch)) {
        fn[n++] = ch;
        ++p->pos;
    }
    fn[n] = '\0';
    if (!n || !take(p, '(') || !reference(p, &first_row, &first_col)
            || !take(p, ':') || !reference(p, &last_row, &last_col)
            || !take(p, ')'))
        return 0;
    for (row = first_row; row <= last_row; ++row) {
        for (col = first_col; col <= last_col; ++col) {
            index = (row - 1) * COLS + col;
            if (p->sheet->types[index] != '1')
                continue;
            value = read_value(p->sheet->values + index * 8);
            if (total_ok)
                total_ok = calculate('+', sum, value, &sum);
            if (++count == 1 || value < min)
                min = value;
            if (count == 1 || value > max)
                max = value;
        }
    }
    if (strcmp(fn, "SUM") == 0 && total_ok)
        *out = sum;
    else if (strcmp(fn, "AVG") == 0 && total_ok && count)
        return calculate('/', sum, (double)count, out);
    else if (strcmp(fn, "MIN") == 0)
        *out = min;
    else if (strcmp(fn, "MAX") == 0)
        *out = max;
    else if (strcmp(fn, "COUNT") == 0)
        *out = (double)count;
    else
        return 0;
    return 1;
}

static int operand(struct parser *p, double *out)
{
    char ch;
    int row, col, index;

    while (peek(p) == ' ')
        ++p->pos;
    ch = peek(p);
    if (digit(ch) || ch == '.' || ch == '-')
        return number(p, out);
    if (column(ch) >= 0 && p->pos + 1 < p->end
            && digit(p->text[p->pos + 1])) {
        if (!reference(p, &row, &col))
            return 0;
        index = (row - 1) * COLS + col;
        if (p->sheet->types[index] == 'E')
            return 0;
        *out = p->sheet->types[index] == '1'
             ? read_value(p->sheet->values + index * 8) : 0.0;
        return 1;
    }
    return range_value(p, out);
}

static int formula(struct parser *p, double *out)
{
    double sum = 0.0, term, right;
    char pending = '+', op;

    if (!operand(p, &term))
        return 0;
    while ((op = peek(p)) != '\0') {
        ++p->pos;
        if (op == ' ')
            continue;
        if ((op != '+' && op != '-' && op != '*' && op != '/')
                || !operand(p, &right))
            return 0;
        if (op == '*' || op == '/') {
            if (!calculate(op, term, right, &term))
                return 0;
        } else {
            if (!calculate(pending, sum, term, &sum))
                return 0;
            term = right;
            pending = op;
        }
    }
    return p->pos == p->end && calculate(pending, sum, term, out);
}

static void recalculate(struct sheet *sheet)
{
    int pass, index, ok;
    double value;
    struct parser p;

    p.sheet = sheet;
    for (pass = 0; pass < 6; ++pass) {
        for (index = 0; index < CELLS; ++index) {
            p.text = sheet->text + index * TEXT;
            p.end = TEXT;
            p.pos = 0;
            while (p.end && p.text[p.end - 1] == ' ')
                --p.end;
            if (!p.end) {
                write_cell(sheet, index, '0', 0.0);
            } else if (p.text[0] == '=') {
                p.pos = 1;
                ok = formula(&p, &value);
                write_cell(sheet, index, ok ? '1' : 'E', ok ? value : 0.0);
            } else if (pass == 0) {
                ok = number(&p, &value) && p.pos == p.end;
                write_cell(sheet, index, ok ? '1' : '0', ok ? value : 0.0);
            }
        }
    }
}

static void digits(char *out, int width, double whole)
{
    double quotient;
    int i;
    for (i = width - 1; i >= 0; --i) {
        quotient = floor(whole / 10.0);
        out[i] = (char)('0' + (int)(whole - quotient * 10.0));
        whole = quotient;
    }
}

static char decimal_output(char op, double value, char *out)
{
    double magnitude = abs_value(value), whole, frac;
    int cents;

    if (op == 'F' && (value > 9999999.0 || value < -999999.0))
        return 'W';
    if (magnitude >= 100000000000.0)
        return 'W';
    /* Split before rounding so the caption is tested after cent carry. */
    frac = modf(magnitude, &whole);
    cents = (int)(frac * 100.0);
    if (frac >= ((double)cents + 0.5) / 100.0)
        ++cents;
    if (cents == 100) {
        whole += 1.0;
        cents = 0;
    }
    if (whole >= 100000000000.0)
        return 'W';
    digits(out, 11, whole);
    digits(out + 11, 2, (double)cents);
    out[13] = value < 0.0 && (whole != 0.0 || cents) ? '-' : '+';
    return '0';
}

int main(int argc, char *argv[])
{
    char op;
    double a, b, magnitude, result;
    int marks;
    struct sheet sheet;

    if (argc != 6)
        return 1;
    op = argv[1][0];
    argv[5][0] = '0';
    if (op == 'R') {
        sheet.text = argv[2];
        sheet.types = argv[3];
        sheet.values = argv[4];
        recalculate(&sheet);
        return 0;
    }
    if (op == 'C') {
        memcpy(argv[4], argv[2], 8);
        return 0;
    }
    a = read_value(argv[2]);
    if (!finite_value(a)) {
        argv[5][0] = 'E';
        return 0;
    }
    if (op == 'F' || op == 'K') {
        argv[5][0] = decimal_output(op, a, argv[4]);
        return 0;
    }
    b = read_value(argv[3]);
    if (!finite_value(b)) {
        argv[5][0] = 'E';
        return 0;
    }
    if (op == 'M') {
        magnitude = abs_value(b);
        result = a > magnitude ? a : magnitude;
    } else if (op == 'B') {
        magnitude = abs_value(b);
        marks = 0;
        if (a > 0.0 && magnitude > 0.0) {
            if (magnitude >= a) {
                marks = 50;
            } else {
                result = magnitude > DBL_MAX / 50.0
                       ? magnitude / a * 50.0 : magnitude * 50.0 / a;
                marks = result >= 50.0 ? 50 : (int)result;
            }
            if (!marks)
                marks = 1;
        }
        digits(argv[4], 2, (double)marks);
        argv[4][2] = b < 0.0 ? '-' : '+';
        return 0;
    } else if (!calculate(op, a, b, &result)) {
        argv[5][0] = op == '/' && b == 0.0 ? 'Z' : 'E';
        return 0;
    }
    memcpy(argv[4], &result, 8);
    return 0;
}
