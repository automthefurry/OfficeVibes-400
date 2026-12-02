#!/usr/bin/env python3
"""Generate OfficeVibes sources. Use --target v3r2 for the V3R2M0 port."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil

ORDER = ['g1.py', 'gh.py', 'gl.py', 'g2.py', 'g3.py', 'gcal.py', 'gcal2.py', 'g4.py', 'g5.py', 'g6.py', 'g7.py']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', choices=['v3r2'])
    parser.add_argument('--output', type=Path, help='new directory for V3R2 sources')
    parser.add_argument('--library', help='fresh OV-prefixed V3R2 installation library')
    parser.add_argument('--jobq', help='qualified batch queue for calendar reminders')
    args = parser.parse_args()
    if args.target:
        if not args.output or not args.library or not args.jobq:
            parser.error('--target v3r2 requires --output, --library and --jobq')
        if not re.fullmatch(r'OV[A-Z0-9]{1,8}', args.library):
            parser.error('--library must be an uppercase OV-prefixed native object name')
        if not re.fullmatch(r'[A-Z][A-Z0-9]{0,9}/[A-Z][A-Z0-9]{0,9}', args.jobq):
            parser.error('--jobq must be a qualified uppercase queue name')
        output = args.output.absolute()
        if os.path.lexists(output):
            parser.error(f'output already exists: {output}')
    elif args.output or args.library or args.jobq:
        parser.error('--output, --library and --jobq require --target v3r2')

    os.chdir(Path(__file__).resolve().parent)
    ns = {}
    for module in ORDER:
        exec(compile(Path(module).read_text(), module, 'exec'), ns)

    if args.target:
        import gv3apps
        import gv3build
        import gv3core
        import gv3mail
        import gv3sheet_double

        notes = Path('gnotesv3r2.py')
        exec(compile(notes.read_text(), str(notes), 'exec'), ns)
        protected = gv3core.adapt(ns, args.library, 'OFFICE', args.jobq, 'OQ')
        src = ns['SRC']
        gv3mail.adapt(src)
        gv3apps.adapt(src, sheet_numeric=gv3sheet_double.adapt_sealed_sheet)
        sheet = gv3sheet_double.add_members(src, args.library)
        gv3core.guard_timed_writes(ns)
        report = gv3core.audit(src, protected, ['gv3mail', 'gv3apps'], args.library, 'OFFICE', args.jobq, 'OQ')
        if report['blockers']:
            raise ValueError(report['blockers'])
        report['sheet_build'] = sheet
        driver = gv3build.build_driver(src, args.library)
        ns['OUT'] = str(output) + os.sep
        output.mkdir()
        try:
            ns['flush'](newline='\n')
            (output / 'OVF64BLD.CLP').write_bytes(driver)
            (output / 'V3R2-REPORT.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
            shutil.copyfile('../LICENSE', output / 'LICENSE')
        except Exception:
            shutil.rmtree(output)
            raise
    else:
        os.makedirs(ns['OUT'], exist_ok=True)
        ns['flush']()
    print(len(ns['SRC']), 'files,', sum(len(v) for v in ns['SRC'].values()), 'lines written to', ns['OUT'])


if __name__ == '__main__':
    main()
