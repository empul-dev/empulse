"""Rules for the source code that a reviewer would otherwise have to look for."""

import ast
import re
from pathlib import Path

SOURCE = Path(__file__).parent.parent / "empulse"


def test_templates_link_static_files_with_asset_url():
    found = [
        f"{path.relative_to(SOURCE)}:{number}"
        for path in SOURCE.glob("templates/**/*.html")
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if re.search(r"""["'(]/static/""", line)
    ]
    assert not found, f"Use asset_url(), or browsers keep an old file: {found}"


def test_total_changes_is_only_read_in_sql():
    found = [
        f"{path.relative_to(SOURCE)}:{node.lineno}"
        for path in SOURCE.glob("**/*.py")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Attribute) and node.attr == "total_changes"
    ]
    assert not found, f"Can deadlock with the SQL functions, see db/cached.py: {found}"
