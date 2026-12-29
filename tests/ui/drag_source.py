"""A small window that files can be dragged from, as from Explorer. Arguments: its left and top, the process whose windows may get the files, and the files, which are in one folder.

It prints what the window under the mouse would do (0: nothing, 1: copy), and at the end whether that took the files. A line on its input cancels the drag.
"""

import ctypes as C
import ctypes.wintypes as W
import pathlib
import sys
import threading
import tkinter

import comtypes

shell32, ole32, user32 = C.windll.shell32, C.windll.ole32, C.windll.user32
shell32.ILCreateFromPathW.restype = shell32.ILFindLastID.restype = user32.WindowFromPoint.restype = C.c_void_p
shell32.ILCreateFromPathW.argtypes, shell32.ILFindLastID.argtypes = [C.c_wchar_p], [C.c_void_p]
user32.WindowFromPoint.argtypes = [W.POINT]
left, top, allowed, *files = sys.argv[1:]
GO_ON, DROP, CANCEL, USUAL_CURSORS = 0, 0x40100, 0x40101, 0x40102


class IDropSource(comtypes.IUnknown):
    _iid_ = comtypes.GUID("{00000121-0000-0000-C000-000000000046}")
    _methods_ = [comtypes.STDMETHOD(C.HRESULT, "QueryContinueDrag", [W.BOOL, W.DWORD]), comtypes.STDMETHOD(C.HRESULT, "GiveFeedback", [W.DWORD])]


class Source(comtypes.COMObject):
    """Drops only on a window of the allowed process, wherever the mouse is when its button goes up."""
    _com_interfaces_ = [IDropSource]
    canceled, said = False, None

    def IDropSource_QueryContinueDrag(self, _, escape, keys):
        if escape or Source.canceled:
            return CANCEL
        if keys & 1:  # The left button is still down.
            return GO_ON
        place, pid = W.POINT(), W.DWORD()
        user32.GetCursorPos(C.byref(place))
        user32.GetWindowThreadProcessId(C.c_void_p(user32.WindowFromPoint(place)), C.byref(pid))
        return DROP if pid.value == int(allowed) else CANCEL

    def IDropSource_GiveFeedback(self, _, effect):
        if effect & 7 != self.said:
            self.said = effect & 7
            print(self.said, flush=True)
        return USUAL_CURSORS


def listen():
    for _ in sys.stdin:
        Source.canceled = True
        print("canceled", flush=True)


def drag(_):
    Source.canceled = False
    folder = shell32.ILCreateFromPathW(str(pathlib.Path(files[0]).parent))
    items = (C.c_void_p * len(files))(*(shell32.ILFindLastID(shell32.ILCreateFromPathW(file)) for file in files))
    kind, data, effect = comtypes.GUID("{0000010E-0000-0000-C000-000000000046}"), C.c_void_p(), W.DWORD()
    if shell32.SHCreateDataObject(C.c_void_p(folder), len(files), items, None, C.byref(kind), C.byref(data)):
        return print("no data", flush=True)
    result = shell32.SHDoDragDrop(C.c_void_p(window.winfo_id()), data, Source().QueryInterface(IDropSource), 1, C.byref(effect))  # 1: a copy
    print("dropped" if result == DROP and effect.value else "not dropped", flush=True)


ole32.OleInitialize(None)
window = tkinter.Tk()
window.overrideredirect(True)
window.attributes("-topmost", True)
window.geometry(f"60x30+{left}+{top}")
window.configure(background="orange")
window.bind("<ButtonPress-1>", drag)
threading.Thread(target=listen, daemon=True).start()
window.after(0, lambda: print("ready", flush=True))
window.mainloop()
