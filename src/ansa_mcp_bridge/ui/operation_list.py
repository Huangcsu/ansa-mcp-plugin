"""ANSA native operation table. Selection is local to one visible panel."""
from html import escape

FILTERS = ["全部操作", "仅读取", "仅写入", "需处理"]


def _matches(row, index):
    if index == 1:
        return row["access"] == "读取"
    if index == 2:
        return row["access"] in ("写入", "显示")
    return bool(row["attention"]) if index == 3 else True


def _fill(gui, item, cells):
    for column, value in enumerate(cells):
        gui.BCListViewItemSetText(item, column, value)
        gui.BCListViewItemSetToolTip(item, column, escape(value))


def _show_selection(gui, context, selected):
    widgets = context["widgets"]
    current = context.get("selected")
    if current == selected:
        return
    view = widgets["properties"]
    gui.BCListViewClear(view)
    if selected:
        for pair in selected["details"]:
            _fill(gui, gui.BCListViewAddTopLevelItem(view), pair)
    context["selected"] = selected


def refresh(gui, context, rows, current_id):
    """Keep a manual selection by task ID. Never tie an action to a row number."""
    filtered = [r for r in rows if _matches(r, context.get("filter_index", 0))]
    by_id = {r["id"]: r for r in filtered}
    pinned = context.get("pinned")
    if pinned not in by_id:
        context["pinned"] = pinned = None
    chosen = pinned or current_id
    selected = by_id.get(chosen) or next(iter(filtered), None)
    widgets = context["widgets"]
    view = widgets["operations"]
    context["updating"] = True
    try:
        previous = context.get("visible_rows", {})
        if list(previous) != list(by_id):
            gui.BCListViewClear(view)
            # Viewport text replaces painting even when the list has items.
            gui.BCListViewSetViewportText(view, "" if filtered else "暂无匹配的操作")
            context["items"] = {}
            for key, row in by_id.items():
                item = gui.BCListViewAddTopLevelItem(view)
                context["items"][key] = item
                gui.BCListViewItemSetUserData(item, key)
                _fill(gui, item, row["cells"])
                gui.BCListViewItemSetToolTip(item, 0, escape(row["cells"][0] + "\n任务编号 " + key))
            gui.BCListViewSetColumnAlignment(view, 3, gui.constants.BCAlignRight)
            context["highlight"] = None
        else:
            for key, row in by_id.items():
                if row["cells"] != previous[key]["cells"]:
                    _fill(gui, context["items"][key], row["cells"])
        context["visible_rows"] = by_id
        if selected and context.get("highlight") != selected["id"]:
            item = context["items"][selected["id"]]
            gui.BCListViewSetSelected(view, item, True)
            context["highlight"] = selected["id"]
        _show_selection(gui, context, selected)
        count = f"显示 {len(filtered)} / {len(rows)} 项"
        gui.BCLabelSetText(widgets["count"], count + ("　已固定选择" if pinned else "　跟随当前"))
        gui.BCSetVisible(context["buttons"]["follow"], bool(pinned))
    finally:
        context["updating"] = False
