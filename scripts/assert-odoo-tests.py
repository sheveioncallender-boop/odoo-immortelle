"""Fail CI if Odoo silently discovers zero tests or reports a test failure."""
import pathlib
import re
import sys
import ast

text = pathlib.Path(sys.argv[1]).read_text()
summaries = re.findall(r'(\d+) failed, (\d+) error\(s\) of (\d+) tests', text)
root = pathlib.Path(__file__).resolve().parents[1]
expected = sum(
    isinstance(node, ast.FunctionDef) and node.name.startswith('test_')
    for path in (root / 'immortelle_woo_bridge/tests').glob('test_*.py')
    for node in ast.walk(ast.parse(path.read_text()))
)
if not expected or not summaries or not any(int(total) >= expected for _, _, total in summaries):
    raise SystemExit(f'Expected all {expected} native Odoo tests; inspect discovery and logs.')
if any(int(failed) or int(errors) for failed, errors, _ in summaries):
    raise SystemExit('Native Odoo transaction tests failed.')
print('Native Odoo test discovery and failure counts verified.')
