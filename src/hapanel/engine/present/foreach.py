"""An expanded `for_each` card as the stack or grid it is drawn as.

The importer keeps the card (`custom:decluttering-card`) with its generated children and their
layout facts (`ForEachNode`). `drawable(model)` gives the same model with each such card, at any
depth, in the shape of a native container, so the layout, the visibility and the presenter need no
rule of their own for it: `layout: stack` is a vertical-stack, `layout: grid` a grid that is not
square. With `group_by` each labelled group is a heading above its cards. A card that matched
nothing shows its `empty_message` as a small heading, or nothing. The children keep their paths;
the stored model and its hash do not change. The gaps are those of the native stack and grid
(UNVERIFIED against the fork's own style)."""

from dataclasses import replace

from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import CardNode, Dashboard, GridOptions

STACK: str = "vertical-stack"
GRID: str = "grid"


def _made(node: CardNode, path: str, type_: str, fields: dict[str, object],
          children: tuple[CardNode, ...] = ()) -> CardNode:
    """A part the card does not have in the model: a group's heading or its grid."""
    return CardNode(
        path=path, type=type_, grid_options=GridOptions(), fields=fields, children=children,
        entity_refs=(), candidate_sets=(), actions=(), visibility=(), disabled=False,
        card_class=CardClass.NATIVE, reason="", provenance=node.provenance,
    )


def _heading(node: CardNode, path: str, text: str) -> CardNode:
    return _made(node, path, "heading", {"heading": text, "heading_style": "subtitle"})


def drawable_card(node: CardNode) -> CardNode:
    """The node with every `for_each` card in it as a container; itself when there is none."""
    children = tuple(drawable_card(child) for child in node.children)
    spec = node.for_each
    if spec is None or node.card_class is not CardClass.NATIVE or node.type in (STACK, GRID):
        if all(a is b for a, b in zip(children, node.children, strict=True)):
            return node
        return replace(node, children=children)
    kind = GRID if spec.layout == "grid" else STACK
    fields: dict[str, object] = {"columns": spec.columns, "square": False} if kind == GRID else {}
    if not children:
        note = (_heading(node, f"{node.path}.empty", spec.empty_message),
                ) if spec.empty_message else ()
        return replace(node, type=STACK, fields={}, children=note)
    if not spec.grouped:
        return replace(node, type=kind, fields=fields, children=children)
    drawn = {child.path: child for child in children}
    parts: list[CardNode] = []
    for index, group in enumerate(spec.groups):
        cards = tuple(drawn[card.path] for card in group.cards)
        path = f"{node.path}.groups[{index}]"
        if group.label:
            parts.append(_heading(node, f"{path}.heading", group.label))
        parts.append(_made(node, path, kind, fields, cards))
    return replace(node, type=STACK, fields={}, children=tuple(parts))


def drawable(model: Dashboard) -> Dashboard:
    """The model with every `for_each` card of its views in the shape it is drawn in."""
    return replace(model, views=tuple(
        replace(view, sections=tuple(
            replace(section, cards=tuple(drawable_card(card) for card in section.cards))
            for section in view.sections
        ))
        for view in model.views
    ))
