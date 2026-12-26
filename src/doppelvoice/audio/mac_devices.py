"""Read CoreAudio output metadata and coalesce notifications for the existing UI tick."""
import ctypes as C
import itertools
import sys
import threading
import time


def _code(value):
    return int.from_bytes(value, 'big')


_SYSTEM = 1  # kAudioObjectSystemObject
_UInt = C.c_uint32
_Address = _UInt * 3  # selector, scope, main element
_Listener = C.CFUNCTYPE(C.c_int32, _UInt, _UInt, C.POINTER(_Address), C.c_void_p)
_ca = None
if sys.platform == 'darwin':
    _ca = C.CDLL('/System/Library/Frameworks/CoreAudio.framework/CoreAudio')
    _cf = C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    _ca.AudioObjectGetPropertyData.argtypes = (
        _UInt, C.POINTER(_Address), _UInt, C.c_void_p, C.POINTER(_UInt), C.c_void_p)
    for _fn in (_ca.AudioObjectAddPropertyListener, _ca.AudioObjectRemovePropertyListener):
        _fn.argtypes = (_UInt, C.POINTER(_Address), _Listener, C.c_void_p)
    _cf.CFStringGetCString.argtypes = (C.c_void_p, C.c_char_p, C.c_long, _UInt)
    _cf.CFStringGetCString.restype = C.c_bool
    _cf.CFRelease.argtypes = (C.c_void_p,)
    _cf.CFRelease.restype = None


def _read(obj, selector, result, scope=b'glob'):
    address = _Address(_code(selector), _code(scope), 0)
    size = _UInt(C.sizeof(result))
    status = _ca.AudioObjectGetPropertyData(obj, C.byref(address), 0, None, C.byref(size), C.byref(result))
    return 0 if status else size.value


def _number(obj, selector):
    result = _UInt()
    return result.value if _read(obj, selector, result) == C.sizeof(result) else 0


def _name(device):
    ref = C.c_void_p()
    if not _read(device, b'lnam', ref) or not ref.value:
        return ''
    try:
        buf = C.create_string_buffer(4096)
        if _cf.CFStringGetCString(ref, buf, len(buf), 0x08000100):  # kCFStringEncodingUTF8
            return buf.value.decode('utf-8')
        return ''
    finally:
        _cf.CFRelease(ref)


def _headphones(device):
    # Bluetooth alone also includes speakers. Require one physical output stream
    # explicitly identified as headphones (CoreAudio 'hdph' or USB Audio 0x0302).
    if _number(device, b'tran') not in {_code(t) for t in (b'blue', b'blea', b'bltn', b'usb ')}:
        return False
    streams = (_UInt * 2)()
    if _read(device, b'stm#', streams, b'outp') != C.sizeof(_UInt):
        return False
    return _number(streams[0], b'term') in (_code(b'hdph'), 0x0302)


def default_output() -> tuple[str, bool]:
    """Return the exact output name and whether automatic monitoring is safe."""
    if _ca is None or not (device := _number(_SYSTEM, b'dOut')):
        return '', False
    name = _name(device)
    headphones = _headphones(device)
    if not name or device != _number(_SYSTEM, b'dOut'):
        return '', False  # route changed during the query
    return name, headphones


def built_in_input(names):
    """Only recommend a real built-in input present in the current device table."""
    if _ca is None:
        return None
    devices = (_UInt * 256)()
    count = _read(_SYSTEM, b'dev#', devices) // C.sizeof(_UInt)
    for device in devices[:count]:
        if _number(device, b'tran') == _code(b'bltn') and _read(device, b'stm#', (_UInt * 16)(), b'inpt'):
            name = _name(device)
            if name and name in names:
                return name
    return None


def bluetooth_input(selected=None) -> str:
    """Identify the selected microphone by transport, without opening an audio stream."""
    if _ca is None:
        return ''
    if selected:
        devices = (_UInt * 256)()
        count = _read(_SYSTEM, b'dev#', devices) // C.sizeof(_UInt)
        candidates = devices[:count]
    else:
        candidates = [_number(_SYSTEM, b'dIn ')]
    for device in candidates:
        if not device or _number(device, b'tran') not in (_code(b'blue'), _code(b'blea')):
            continue
        name = _name(device)
        if name and (not selected or name == selected) and _read(device, b'stm#', (_UInt * 16)(), b'inpt'):
            return name
    return ''


# CoreAudio may dispatch an already queued callback after removal. Keep the C
# trampoline alive and pass only a generation number, never a Python pointer.
_tokens = itertools.count(1)
_lock = threading.Lock()
_pending = {}


@_Listener
def _changed(obj, count, addresses, token):
    with _lock:
        if token in _pending:
            _pending[token] = time.monotonic() + 0.35
    return 0


class DeviceWatcher:
    def __init__(self):
        self._token = None
        self._addresses = []

    def start(self) -> bool:
        if _ca is None:
            return False
        if self._token is not None:
            return True
        self._token = next(_tokens)
        with _lock:
            _pending[self._token] = None
        for selector in (b'dev#', b'dOut', b'dIn '):
            address = _Address(_code(selector), _code(b'glob'), 0)
            if _ca.AudioObjectAddPropertyListener(_SYSTEM, C.byref(address), _changed, self._token):
                self.close()
                return False
            self._addresses.append(address)
        return True

    def close(self):
        with _lock:
            _pending.pop(self._token, None)
        for address in self._addresses:
            _ca.AudioObjectRemovePropertyListener(_SYSTEM, C.byref(address), _changed, self._token)
        self._addresses.clear()
        self._token = None

    def consume(self) -> bool:
        with _lock:
            due = _pending.get(self._token)
            if due is None or time.monotonic() < due:
                return False
            _pending[self._token] = None
            return True
