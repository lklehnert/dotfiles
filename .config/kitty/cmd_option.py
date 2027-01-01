"""Kitty on macOS: try the layout's symbol for unbound Command+Option keys."""

import ctypes as ct
import sys
import unicodedata
from pathlib import Path


def make_translator():
    carbon = ct.CDLL('/System/Library/Frameworks/Carbon.framework/Carbon')
    ptr, u16, u32 = ct.c_void_p, ct.c_uint16, ct.c_uint32

    def bind(name, result, *args):
        f = getattr(carbon, name)
        f.restype, f.argtypes = result, args
        return f

    current = bind('TISCopyCurrentKeyboardLayoutInputSource', ptr)
    release = bind('CFRelease', None, ptr)
    prop = bind('TISGetInputSourceProperty', ptr, ptr, ptr)
    layout_key = ptr.in_dll(carbon, 'kTISPropertyUnicodeKeyLayoutData')
    bytes_ptr = bind('CFDataGetBytePtr', ptr, ptr)
    keyboard = bind('LMGetKbdType', ct.c_ubyte)
    translate = bind('UCKeyTranslate', ct.c_int32, ptr, u16, u16, u32, u32,
                     u32, ct.POINTER(u32), u32, ct.POINTER(u32), ct.POINTER(u16))
    # Carbon modifier byte, (cmdKey | optionKey) >> 8.
    cmd_option = 0x09

    def symbol(native_key):
        # Keep the source alive until UCKeyTranslate has finished with its bytes.
        source = current()
        if not source:
            return
        try:
            data = prop(source, layout_key)
            if not data:
                return
            layout = bytes_ptr(data)
            if not layout:
                return
            state, count, buf = u32(), u32(), (u16 * 16)()
            status = translate(layout, native_key, 0, cmd_option, keyboard(), 0,
                               ct.byref(state), len(buf), ct.byref(count), buf)
            if not status and not state.value and count.value == 1:
                if unicodedata.category(chr(buf[0]))[0] in ('P', 'S'):
                    return buf[0]
        finally:
            release(source)

    return symbol


def on_load(boss, data):
    if sys.platform != 'darwin':
        return
    from kitty.fast_data_types import (GLFW_MOD_ALT, GLFW_MOD_SUPER, KeyEvent,
                                       get_options)
    from kitty.keys import Mappings, get_shortcut, mod_mask
    from kitty.utils import log_error

    # This internal hook is version-dependent. Wrap only once per process.
    dispatch = Mappings.dispatch_possible_special_key
    if getattr(dispatch, '_cmd_option_symbols', False):
        return
    symbol = make_translator()
    watcher = Path(__file__).name
    cmd_option = GLFW_MOD_SUPER | GLFW_MOD_ALT

    def resolve(mapping, ev):
        if (ev.mods & mod_mask != cmd_option or mapping.keyboard_mode_stack
                or watcher not in get_options().watcher or not 0 <= ev.native_key < 128):
            return ev
        keys = mapping.keyboard_modes[''].keymap
        if get_shortcut(keys, ev) is not None:
            return ev
        if mapping.global_shortcuts_map and get_shortcut(mapping.global_shortcuts_map, ev) is not None:
            return ev
        cp = symbol(ev.native_key)
        if cp:
            candidate = KeyEvent(mods=GLFW_MOD_SUPER, key=cp, action=ev.action)
            if get_shortcut(keys, candidate) is not None:
                return candidate
        return ev

    def handle(mapping, ev):
        try:
            ev = resolve(mapping, ev)
        except Exception as exc:
            # Leave normal input intact if a kitty update changes the API.
            Mappings.dispatch_possible_special_key = dispatch
            log_error(f'Command+Option symbol lookup disabled: {exc}')
        return dispatch(mapping, ev)

    handle._cmd_option_symbols = True
    Mappings.dispatch_possible_special_key = handle
