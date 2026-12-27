"""Rules for the source code that a reviewer would otherwise have to look for."""

import ast
import re
from pathlib import Path

from empulse.stream_kind import STREAM_KINDS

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


def test_queries_only_give_links_the_user_may_see():
    found = []
    for path in SOURCE.glob("db/*.py"):
        if path.name == "movies.py":  # stores the links
            continue
        text = path.read_text()
        found += [
            f"{path.relative_to(SOURCE)}:{node.name}"
            for node in ast.parse(text).body
            if isinstance(node, ast.AsyncFunctionDef)
            and "link_id" in (source := ast.get_source_segment(text, node)) and "with_visible_links(" not in source
        ]
    assert not found, f"link_id can lead to a server the user may not see, use with_visible_links(): {found}"


def test_every_stream_kind_has_its_colours():
    style = (SOURCE / "static/css/style.css").read_text()
    styled = set(re.findall(r'\[data-kind="(\w+)"\][^{}]*\{ --kind:', style))
    script = (SOURCE / "templates/partials/stream_charts_script.html").read_text()
    in_charts = set(re.findall(r"^\s*(\w+):", re.search(r"STREAM_COLORS = \{(.*?)\}", script, re.S)[1], re.M))
    grey = {"Transcode"}  # the default of [data-kind] is meant for it
    assert not (missing := STREAM_KINDS.keys() - styled - grey), f"No colour in style.css, so shown like an unknown kind: {missing}"
    assert not (missing := STREAM_KINDS.keys() - in_charts), f"No colour in STREAM_COLORS, so shown like an unknown kind: {missing}"
