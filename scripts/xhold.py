import ctypes, time, sys
x = ctypes.CDLL("libX11.so.6")
x.XOpenDisplay.restype = ctypes.c_void_p
x.XOpenDisplay.argtypes = [ctypes.c_char_p]
while True:
    d = x.XOpenDisplay(b":0")
    if d:
        break
    time.sleep(0.2)
try:
    open("/tmp/xhold.ok", "w").write("1")
except Exception:
    pass
while True:
    time.sleep(3600)
