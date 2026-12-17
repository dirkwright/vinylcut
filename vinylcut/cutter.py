"""Find the Titan 3 (SAGA Cutter Plotter) on USB and stream HPGL to it.

The cutter is a USB printer-class device (Windows driver: usbprint). We find it through SetupAPI's
GUID_DEVINTERFACE_USBPRINT interface list and write to it like a file. Writes block while the
cutter's buffer is full, so sending runs on a worker thread and can be cancelled.
"""
import ctypes, ctypes.wintypes as wt, threading, time, sys

CUTTER_IDS = ("vid_0483&pid_5750",)     # SAGA Cutter Plotter (USCutter Titan 3)
IS_WIN = sys.platform == "win32"


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("InterfaceClassGuid", GUID), ("Flags", wt.DWORD),
                ("Reserved", ctypes.c_void_p)]


GUID_USBPRINT = GUID(0x28d78fad, 0x5a12, 0x11d1, (ctypes.c_ubyte * 8)(0xae, 0x5b, 0x00, 0x00, 0xf8, 0x03, 0xa8, 0xc2))


def list_usb_printers():
    """Device paths of present USB printer-class interfaces."""
    if not IS_WIN:
        return []
    sa = ctypes.WinDLL("setupapi", use_last_error=True)
    sa.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    sa.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wt.LPCWSTR, wt.HWND, wt.DWORD]
    sa.SetupDiEnumDeviceInterfaces.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(GUID),
                                               wt.DWORD, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
    sa.SetupDiGetDeviceInterfaceDetailW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
                                                    ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    sa.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
    h = sa.SetupDiGetClassDevsW(ctypes.byref(GUID_USBPRINT), None, None, 0x12)  # PRESENT | DEVICEINTERFACE
    if not h or h == ctypes.c_void_p(-1).value:
        return []
    paths = []
    try:
        i = 0
        while True:
            d = SP_DEVICE_INTERFACE_DATA()
            d.cbSize = ctypes.sizeof(SP_DEVICE_INTERFACE_DATA)
            if not sa.SetupDiEnumDeviceInterfaces(h, None, ctypes.byref(GUID_USBPRINT), i, ctypes.byref(d)):
                break
            i += 1
            need = wt.DWORD(0)
            sa.SetupDiGetDeviceInterfaceDetailW(h, ctypes.byref(d), None, 0, ctypes.byref(need), None)
            buf = ctypes.create_string_buffer(need.value)
            ctypes.cast(buf, ctypes.POINTER(wt.DWORD))[0] = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            if sa.SetupDiGetDeviceInterfaceDetailW(h, ctypes.byref(d), buf, need, None, None):
                paths.append(ctypes.wstring_at(ctypes.addressof(buf) + 4))
    finally:
        sa.SetupDiDestroyDeviceInfoList(h)
    return paths


def find_cutter():
    for p in list_usb_printers():
        if any(i in p.lower() for i in CUTTER_IDS):
            return p
    return None


class Sender:
    """Streams data to the cutter on a thread. progress(sent, total) and done(ok, message) are called
    from the worker thread; the GUI should marshal them to its own thread."""
    CHUNK = 256

    def __init__(self, data, progress=None, done=None, path=None):
        self.data = data.encode("ascii")
        self.progress, self.done = progress, done
        self.path = path
        self._cancel = False
        self._thread_handle = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def cancel(self):
        self._cancel = True
        if self._thread_handle:            # unblock a write stuck waiting on the cutter
            ctypes.windll.kernel32.CancelSynchronousIo(self._thread_handle)

    def _run(self):
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wt.HANDLE
        k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE]
        k32.OpenThread.restype = wt.HANDLE
        k32.WriteFile.argtypes = [wt.HANDLE, ctypes.c_char_p, wt.DWORD, ctypes.POINTER(wt.DWORD), wt.LPVOID]
        self._thread_handle = k32.OpenThread(0x0001, False, threading.get_native_id())  # THREAD_TERMINATE
        path = self.path or find_cutter()
        if not path:
            return self._finish(False, "Cutter not found. Check the USB cable and that the cutter is on.")
        h = k32.CreateFileW(path, 0xC0000000, 3, None, 3, 0, None)
        if h in (None, wt.HANDLE(-1).value):
            return self._finish(False, f"Could not open the cutter (Windows error {ctypes.get_last_error()}). "
                                       "Close VinylMaster's spooler if it is running.")
        total, sent = len(self.data), 0
        try:
            while sent < total:
                if self._cancel:
                    return self._finish(False, "Stopped. The cutter will finish the moves already in its buffer.")
                chunk = self.data[sent:sent + self.CHUNK]
                n = wt.DWORD(0)
                if not k32.WriteFile(h, chunk, len(chunk), ctypes.byref(n), None):
                    if self._cancel:
                        return self._finish(False, "Stopped. The cutter will finish the moves already in its buffer.")
                    return self._finish(False, f"Sending failed (Windows error {ctypes.get_last_error()}). "
                                               "Is the cutter still connected?")
                sent += n.value
                if self.progress:
                    self.progress(sent, total)
        finally:
            k32.CloseHandle(h)
        self._finish(True, "All data sent.")

    def _finish(self, ok, msg):
        if self._thread_handle:
            ctypes.windll.kernel32.CloseHandle(self._thread_handle)
            self._thread_handle = None
        if self.done:
            self.done(ok, msg)
