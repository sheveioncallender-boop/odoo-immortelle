"""Fail CI if Odoo silently discovers zero tests or reports a test failure."""
import pathlib
import re
import sys

text = pathlib.Path(sys.argv[1]).read_text()
summaries = re.findall(r'(\d+) failed, (\d+) error\(s\) of (\d+) tests', text)
if not summaries or not any(int(total) >= 20 for _, _, total in summaries):
    raise SystemExit('Expected at least 20 native Odoo tests; inspect discovery and logs.')
if any(int(failed) or int(errors) for failed, errors, _ in summaries):
    raise SystemExit('Native Odoo transaction tests failed.')
print('Native Odoo test discovery and failure counts verified.')
