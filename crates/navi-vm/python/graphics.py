"""Probe the guest render node in a child. Never infer GPU use from a PCI name."""
def graphics():
    import sys
    try:
        child = subprocess.run([sys.executable, "-I", "-B", "-u", "-c", GL_PROBE],
                               timeout=35, capture_output=True, check=False)
        if child.returncode:
            return "probe failed (%d)" % child.returncode
        return child.stdout.decode("ascii", errors="replace").strip()[:384]
    except subprocess.TimeoutExpired as exc:
        return (exc.stdout or b"").decode("ascii", errors="replace")[:384] + " timed out"
    except OSError:
        return "probe unavailable"


GL_PROBE = r"""
import ctypes as c, os
from pathlib import Path
P, I = c.c_void_p, c.c_int
def fn(lib, name, ret, *args):
    f = getattr(lib, name)
    f.argtypes, f.restype = args, ret
    return f
def run():
    nodes = sorted(Path('/dev/dri').glob('renderD*'))
    drivers = [x.resolve().name for x in Path('/sys/class/drm').glob('card*/device/driver')]
    print('DRM',drivers, [x.name for x in nodes])
    if not nodes:
        return
    fd = os.open(nodes[0], os.O_RDWR)
    print('render node opened')
    gbm = c.CDLL('libgbm.so.1')
    egl = c.CDLL('libEGL.so.1')
    gles = c.CDLL('libGLESv2.so.2')
    dev = fn(gbm,'gbm_create_device',P,I)(fd)
    if not dev: raise ValueError('GBM unavailable')
    print('GBM ready')
    d = fn(egl,'eglGetPlatformDisplay',P,I,P,P)(0x31D7,dev,None)
    if not d or not fn(egl,'eglInitialize',I,P,P,P)(d,None,None):
        raise ValueError('EGL display unavailable')
    print('EGL ready')
    cfg, num = P(), I()
    attrs=(I*5)(0x3040,4,0x3033,0,0x3038)
    if not fn(egl,'eglChooseConfig',I,P,P,P,I,P)(d,attrs,c.byref(cfg),1,c.byref(num)) or not num.value:
        raise ValueError('No GLES2 config')
    ctx=fn(egl,'eglCreateContext',P,P,P,P,P)(d,cfg,None,(I*3)(0x3098,2,0x3038))
    if not ctx or not fn(egl,'eglMakeCurrent',I,P,P,P,P)(d,None,None,ctx):
        raise ValueError('EGL context unavailable')
    print('renderer',fn(gles,'glGetString',c.c_char_p,I)(0x1F01))
    fb, rb = I(), I()
    fn(gles,'glGenFramebuffers',None,I,P)(1,c.byref(fb))
    fn(gles,'glBindFramebuffer',None,I,I)(0x8D40,fb)
    fn(gles,'glGenRenderbuffers',None,I,P)(1,c.byref(rb))
    fn(gles,'glBindRenderbuffer',None,I,I)(0x8D41,rb)
    fn(gles,'glRenderbufferStorage',None,I,I,I,I)(0x8D41,0x8056,4,4)
    fn(gles,'glFramebufferRenderbuffer',None,I,I,I,I)(0x8D40,0x8CE0,0x8D41,rb)
    if fn(gles,'glCheckFramebufferStatus',I,I)(0x8D40)!=0x8CD5:
        raise ValueError('incomplete framebuffer')
    fn(gles,'glClearColor',None,*([c.c_float]*4))(0,1,0,1)
    fn(gles,'glClear',None,I)(0x4000)
    pixel=(c.c_ubyte*4)()
    fn(gles,'glReadPixels',None,I,I,I,I,I,I,P)(0,0,1,1,0x1908,0x1401,pixel)
    print('pixel',list(pixel))
try:run()
except (ValueError, OSError, AttributeError) as exc: print(str(exc))
"""
