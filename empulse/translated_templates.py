"""Templates that are compiled once per language, with its texts already in them.

A page has about a hundred texts. Looking them up for every request took a third of the time of the page.
"""

from jinja2 import Environment, nodes
from jinja2.visitor import NodeTransformer
from markupsafe import Markup

from empulse.i18n import t


class _FillInTexts(NodeTransformer):
    """Replaces ``_("Paused")`` by its translation. A text with values stays, because they differ each time."""

    def visit_Call(self, node: nodes.Call, *args, **kwargs) -> nodes.Node:
        self.generic_visit(node, *args, **kwargs)
        is_fixed = (
            isinstance(node.node, nodes.Name) and node.node.name == "_"
            and len(node.args) == 1 and isinstance(node.args[0], nodes.Const)
            and not (node.kwargs or node.dyn_args or node.dyn_kwargs)
        )
        if not is_fixed:
            return node
        # As Jinja does it: trusted as HTML, and %% is a percent sign
        return nodes.Const(Markup(t(node.args[0].value)) % {}, lineno=node.lineno)


class TranslatedEnvironment(Environment):
    """Compiles for the language of the request, so each language needs its own one: see for_language()."""

    def for_language(self, name: str) -> Environment:
        by_language = self.__dict__.setdefault("_by_language", {})
        if name not in by_language:
            by_language[name] = self.overlay()  # with the same filters and globals, but its own compiled templates
        return by_language[name]

    def _generate(self, source: nodes.Template, *args, **kwargs) -> str:  # the hook that Jinja has for this
        return super()._generate(_FillInTexts().visit(source), *args, **kwargs)
