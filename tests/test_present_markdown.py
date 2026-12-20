"""The markdown card's view, delta and template refresh in the presenter (M3.6 part 1)."""

from typing import Any

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityStore
from hapanel.engine.ha.templates import TemplateResult
from hapanel.engine.importer.model import CardNode
from hapanel.engine.markdown import MdBlock, MdWord
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.views import (
    NO_RECT,
    TEMPLATE_ERROR,
    MarkdownView,
    markdown_view,
)
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import

TOKENS = ThemeTokens()
ROOT = "views[0].sections[0].cards[0]"
TEMPLATED = "Console is {{ states('input_select.console_state') }}"
HOSTILE = (
    "<script>x</script> <img src=x onerror=y> [a](http://127.0.0.1/p) ![i](http://127.0.0.1/q)\n"
    "<a href=\"http://127.0.0.1/z\">z</a> &lt;b&gt;"
)
SERVER_TEXT = "TemplateError: secret-server-text"


def _raw(*cards: dict[str, Any]) -> dict[str, Any]:
    return {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": list(cards)}]}]}


def _node(**fields: Any) -> CardNode:
    model, _digest = _import(_raw({"type": "markdown", **fields}), Registries(), {})
    return model.views[0].sections[0].cards[0]


def _result(text: str | None, error: str | None = None, stale: bool = False) -> TemplateResult:
    return TemplateResult(text, error, 0, stale)


def _view(result: TemplateResult | None = None, **fields: Any) -> MarkdownView:
    return markdown_view(_node(**fields), NO_RECT, True, TOKENS, result)


def _words(view: MarkdownView) -> list[str]:
    return [w.text for block in view.blocks for w in block.words]


class Rig:
    """One presenter over a model, with a template result the test can change."""

    def __init__(self, cards: tuple[dict[str, Any], ...], result: TemplateResult | None) -> None:
        self.result = result
        self.updates: list[PresenterUpdate] = []
        self.calls: list[str] = []
        self.presenter = Presenter(
            EntityStore(), Registries(), TOKENS, 1000.0, self.updates.append,
            template_lookup=self._lookup,
        )
        model, digest = _import(_raw(*cards), Registries(), {})
        self.presenter.on_model(model, digest)
        self.full = self.updates.pop()

    def _lookup(self, node: CardNode) -> TemplateResult | None:
        self.calls.append(node.path)
        return self.result

    def refresh(self) -> tuple[bool, dict[str, dict[str, Any]]]:
        self.updates.clear()
        sent = self.presenter.refresh_templates()
        return sent, {d.path: dict(d.changes) for u in self.updates for d in u.deltas}


# --- the views -------------------------------------------------------------------------------


def test_a_literal_card_is_tokenized_as_given_and_never_asks_for_a_result() -> None:
    view = _view(content="# Title\n\nHello **world**", title=" Notes ")
    assert view.type == "markdown" and view.interactive is False
    assert view.title == "Notes"
    assert view.template_stale is False and view.error_text == ""
    assert view.blocks == (
        MdBlock("h1", "left", 0, "", (MdWord("Title"),)),
        MdBlock("p", "left", 0, "", (MdWord("Hello "), MdWord("world", bold=True))),
    )
    assert view.style.background == TOKENS.card_background


def test_a_templated_card_shows_its_result_text() -> None:
    view = _view(_result("Console is normal"), content=TEMPLATED)
    assert _words(view) == ["Console ", "is ", "normal"]
    assert view.template_stale is False and view.error_text == ""


def test_a_stale_result_keeps_the_last_text_and_only_the_mark_changes() -> None:
    fresh = _view(_result("Console is normal"), content=TEMPLATED)
    stale = _view(_result("Console is normal", stale=True), content=TEMPLATED)
    assert stale.blocks == fresh.blocks and stale.error_text == ""
    assert stale.template_stale is True
    changed = {k for k, v in stale.fields().items() if fresh.fields()[k] != v}
    assert changed == {"template_stale"}


def test_an_error_result_has_no_blocks_and_the_fixed_text_only() -> None:
    view = _view(_result(None, error=SERVER_TEXT), content=TEMPLATED)
    assert view.blocks == () and view.error_text == TEMPLATE_ERROR == "Template error"
    assert view.template_stale is False
    assert SERVER_TEXT not in repr(view) and SERVER_TEXT not in repr(view.fields())


def test_a_card_with_no_result_yet_waits() -> None:
    view = _view(None, content=TEMPLATED)
    assert view.blocks == () and view.error_text == "" and view.template_stale is True


def test_text_only_is_transparent_and_show_empty_is_not_evaluated() -> None:
    assert _view(content="x", text_only=True).style.background == "transparent"
    empty = _view(_result(""), content=TEMPLATED, show_empty=False)
    assert empty.visible is True and empty.blocks == ()


def test_a_hostile_result_is_only_literal_words() -> None:
    view = _view(_result(HOSTILE), content=TEMPLATED)
    shown = "".join(_words(view))
    for literal in ("<script>x</script>", "<img", "[a](http://127.0.0.1/p)", "![i](",
                    "<a", "href=", "<b>"):
        assert literal in shown
    assert all(isinstance(w, MdWord) for b in view.blocks for w in b.words)
    assert not any(b.kind not in {"h1", "h2", "h3", "p", "li", "code"} for b in view.blocks)


# --- the presenter ---------------------------------------------------------------------------


def test_a_template_result_change_emits_only_the_blocks_delta() -> None:
    rig = Rig(({"type": "markdown", "content": TEMPLATED},), _result("one"))
    (first,) = rig.full.views
    assert isinstance(first, MarkdownView) and _words(first) == ["one"]
    rig.result = _result("two words")
    sent, deltas = rig.refresh()
    assert sent is True
    assert list(deltas) == [ROOT] and list(deltas[ROOT]) == ["blocks"]
    assert [w.text for b in deltas[ROOT]["blocks"] for w in b.words] == ["two ", "words"]


def test_an_equal_result_emits_nothing() -> None:
    rig = Rig(({"type": "markdown", "content": TEMPLATED},), _result("one"))
    rig.result = _result("one")
    sent, deltas = rig.refresh()
    assert sent is False and deltas == {} and rig.updates == []


def test_going_stale_then_failing_changes_only_the_marker_fields() -> None:
    rig = Rig(({"type": "markdown", "content": TEMPLATED},), _result("one"))
    rig.result = _result("one", stale=True)
    assert rig.refresh()[1] == {ROOT: {"template_stale": True}}
    rig.result = _result(None, error=SERVER_TEXT)
    _sent, deltas = rig.refresh()
    assert deltas == {ROOT: {"blocks": (), "template_stale": False, "error_text": TEMPLATE_ERROR}}
    assert SERVER_TEXT not in repr(rig.updates)


def test_only_markdown_cards_are_rebuilt() -> None:
    rig = Rig(
        ({"type": "tile", "entity": "light.a"}, {"type": "markdown", "content": TEMPLATED}),
        _result("one"),
    )
    rig.calls.clear()
    rig.refresh()
    assert rig.calls == ["views[0].sections[0].cards[1]"]


def test_without_a_lookup_or_a_model_nothing_happens() -> None:
    updates: list[PresenterUpdate] = []
    bare = Presenter(EntityStore(), Registries(), TOKENS, 1000.0, updates.append)
    assert bare.refresh_templates() is False
    model, digest = _import(_raw({"type": "markdown", "content": TEMPLATED}), Registries(), {})
    bare.on_model(model, digest)
    (view,) = updates.pop().views
    assert isinstance(view, MarkdownView) and view.template_stale is True
    updates.clear()
    assert bare.refresh_templates() is False and updates == []


def test_a_markdown_card_nested_in_a_stack_is_drawn() -> None:
    rig = Rig(
        ({"type": "vertical-stack", "cards": [
            {"type": "tile", "entity": "light.a"},
            {"type": "markdown", "content": "# Hi"}]},),
        None,
    )
    assert rig.full.tree is not None
    assert rig.full.tree.types == ("container", "tile", "markdown")
    nested = rig.full.views[-1]
    assert isinstance(nested, MarkdownView) and _words(nested) == ["Hi"]
    assert nested.visible and nested.rect.height > 0


def test_a_measured_height_replaces_the_fallback_and_settles() -> None:
    rig = Rig(({"type": "markdown", "content": "text"},), None)
    path = rig.full.views[0].path
    width = rig.full.views[0].rect.width
    before = rig.full.views[0].rect.height
    rig.presenter.report_height(path, width, before + 40.0)
    assert rig.presenter.relayout() is True
    assert rig.updates[-1].deltas[0].changes[0][1].height == before + 40.0
    rig.presenter.report_height(path, width, before + 40.5)  # under 1 px: ignored
    assert rig.presenter.relayout() is False
