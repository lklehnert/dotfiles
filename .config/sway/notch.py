"""Fit complete swaybar fields around the internal panel's camera cutout."""

import json
import sys
from math import ceil
from pathlib import Path

import dbus
import gi
import i3ipc

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo


def safe_edges(width):
    """Convert the panel's native safe regions to Sway's logical pixels."""
    for path in Path("/sys/class/drm").glob("card*-eDP-1/panel_geometry"):
        if path.with_name("notch").read_text().strip() != "shown":
            return None
        geometry = {}
        for line in path.read_text().splitlines():
            name, *values = line.split()
            geometry[name] = list(map(int, values))
        scale = width / geometry["panel_width"][0]
        x, _, w, _ = geometry["safe_area_top_left"]
        right = geometry["safe_area_top_right"][0]
        return int((x + w) * scale) - 16, ceil(right * scale) + 16
    return None


def tray_count(bus):
    name = "org.kde.StatusNotifierWatcher"
    try:
        watcher = bus.get_object(name, "/StatusNotifierWatcher", introspect=False)
        items = watcher.Get(name, "RegisteredStatusNotifierItems",
                            dbus_interface="org.freedesktop.DBus.Properties")
        return len(items)
    except dbus.DBusException:
        return 0


def arrange(fields, measure, available, gap):
    """Pack from the clock backwards, leaving room for separators."""
    widths = [measure(field) for field in fields]
    minimum = measure("00")
    split = len(fields)
    space = available
    while split and space - widths[split - 1] >= (len(fields) - split) * minimum:
        split -= 1
        space -= widths[split]

    blocks = []
    if split:
        blocks.append(dict(full_text=" | ".join(fields[:split]), separator=False,
                           separator_block_width=gap))
    count = len(fields) - split
    if not count:
        # The clock itself no longer fits. Reserve the entire right side.
        blocks.append(dict(full_text=" ", min_width=max(0, available)))
        return blocks

    # Spread spare pixels evenly instead of leaving a hole beside the notch.
    spacing, remainder = divmod(space, max(1, count - 1))
    for i, text in enumerate(fields[split:]):
        block = dict(full_text=text, min_width=widths[split + i])
        if count == 1:
            block.update(min_width=available, align="right")
        elif i < count - 1:
            block["separator_block_width"] = spacing + (i < remainder)
        blocks.append(block)
    return blocks


def main():
    sway = i3ipc.Connection()
    bus = dbus.SessionBus()
    context = PangoCairo.FontMap.get_default().create_context()
    context.set_round_glyph_positions(False)
    layout = Pango.Layout.new(context)

    def measure(text):
        layout.set_text(text, -1)
        return layout.get_pixel_size()[0]

    print('{"version":1}\n[')
    for line in sys.stdin:
        fields = [text for text in json.loads(line) if text]
        width = next((o.rect.width for o in sway.get_outputs()
                      if o.name == "eDP-1" and o.active), 0)
        edges = safe_edges(width) if width else None
        if edges:
            left, right = edges
            bar = sway.get_bar_config("bar-0")
            layout.set_font_description(Pango.FontDescription.from_string(bar.font))
            layout.set_text("0", -1)
            height = bar.bar_height or layout.get_pixel_size()[1] + 2 * bar.status_padding
            available = width - right - bar.status_edge_padding - tray_count(bus) * height
            blocks = arrange(fields, measure, available, right - left)
        else:
            blocks = [dict(full_text=" | ".join(fields))]
        print(json.dumps(blocks, ensure_ascii=False) + ",")


if __name__ == "__main__":
    main()
