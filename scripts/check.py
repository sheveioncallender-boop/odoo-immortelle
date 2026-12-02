"""Offline checks only. This does not replace Odoo/Woo staging integration tests."""
import ast
import pathlib
import subprocess
import sys
from lxml import etree

root = pathlib.Path(__file__).resolve().parents[1]
for path in root.rglob('*.py'):
    ast.parse(path.read_text(), filename=str(path))
for path in root.rglob('*.xml'):
    etree.parse(str(path))
print('Python syntax and XML parsing passed.', flush=True)
subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', str(root / 'tests'), '-v'], check=True)
