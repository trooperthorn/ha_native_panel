// Browser half of the geometry check (PLAN.md 14.2). Paste it into the developer console of a
// browser that shows the dashboard's main view at the panel's logical width. It reads the page
// and downloads hapanel-browser-geometry.json; it changes nothing and sends nothing.
// The file holds card paths, card types, visibility and rectangles: no text, no entity id.
// Element and property names were read from the frontend source at tag 20260826.7; the pinned
// 20261125.5 is UNVERIFIED.
(() => {
  // Children of a node in the composed tree: the shadow tree when there is one, slots resolved.
  const kids = (node) => {
    if (node.localName === "slot") {
      const assigned = node.assignedElements();
      return assigned.length ? assigned : [...node.children];
    }
    return node.shadowRoot ? [...node.shadowRoot.children] : [...node.children];
  };
  const findAll = (node, test, out = []) => {
    for (const child of kids(node)) {
      if (test(child)) out.push(child);
      else findAll(child, test, out);
    }
    return out;
  };
  // The nearest hui-card elements below a card. Custom containers create plain card elements
  // instead: then the first element whose children are one card element per configured card.
  const childCards = (card, count) => {
    const native = findAll(card, (el) => el.localName === "hui-card");
    if (native.length) return native;
    const isCard = (el) => typeof el.setConfig === "function";
    const holder = findAll(card, (el) => {
      const inner = kids(el);
      return inner.length === count && inner.every(isCard);
    })[0];
    return holder ? kids(holder) : [];
  };

  const views = findAll(document.documentElement, (el) => el.localName === "hui-sections-view");
  const view = views.find((el) => el.getBoundingClientRect().width > 0);
  if (!view) throw new Error("no sections view is on screen");
  const origin = view.getBoundingClientRect();
  const cards = [];
  const add = (path, type, el) => {
    const r = el.getBoundingClientRect();
    cards.push({
      path, type, visible: r.width > 0 && r.height > 0,
      x: r.left - origin.left, y: r.top - origin.top, width: r.width, height: r.height,
    });
  };
  const walk = (path, config, el) => {
    add(path, String((config && config.type) || "unknown"), el);
    const list = config && Array.isArray(config.cards) ? config.cards : null;
    if (list && list.length) {
      const found = childCards(el, list.length);
      if (found.length !== list.length) {
        console.warn(`${path}: ${list.length} cards configured, ${found.length} found, skipped`);
        return;
      }
      found.forEach((child, i) => walk(`${path}.cards[${i}]`, list[i], child));
    } else if (config && config.card && typeof config.card === "object") {
      const found = childCards(el, 1);
      if (found.length === 1) walk(`${path}.card`, config.card, found[0]);
    }
  };

  const root = `views[${view.index}]`;
  const badges = findAll(view, (el) => el.localName === "hui-view-badges")[0];
  if (badges) add(`${root}.badges`, "badges", badges);
  view.sections.forEach((section, s) => {
    const grid = findAll(section, (el) => el.localName === "hui-grid-section")[0];
    if (!grid) return;
    grid.cards.forEach((card, c) =>
      walk(`${root}.sections[${s}].cards[${c}]`, card.config, card));
  });

  const text = JSON.stringify(
    { source: "browser", version: 1, viewport_width: origin.width, cards }, null, 1);
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([text], { type: "application/json" }));
  link.download = "hapanel-browser-geometry.json";
  link.click();
  URL.revokeObjectURL(link.href);
  console.log(`hapanel geometry: ${cards.length} cards, view width ${origin.width}`);
})();
