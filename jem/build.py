"""Small content-addressed C build cache; mutable models get unique DLL images.

No cache in an authored project. Preprocess user C to include transitive header
contents and predefined macros in the key. Only trusted model code reaches
this layer. Cached binaries live in a private, user-controlled directory.
"""
from collections import OrderedDict
import ctypes as ct
import hashlib
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from .project import ValidationError

_LIBS=OrderedDict()
_COMPILERS={}
MAX_CACHE_BYTES=128*1024*1024
MAX_ENTRIES=64
MAX_BINARY=32*1024*1024
ENV_KEYS=("PATH","CPATH","C_INCLUDE_PATH","CPLUS_INCLUDE_PATH","LIBRARY_PATH","COMPILER_PATH","GCC_EXEC_PREFIX",
          "SDKROOT","MACOSX_DEPLOYMENT_TARGET","SOURCE_DATE_EPOCH","LD_LIBRARY_PATH","DYLD_LIBRARY_PATH")

def sha(data):return hashlib.sha256(data).hexdigest()

def command():
    raw=os.environ.get("CC")
    if raw is not None:
        compiler=shlex.split(raw,posix=os.name!="nt")
        if os.name=="nt":
            compiler=[p[1:-1] if len(p)>=2 and p[0]==p[-1] and p[0] in "\"'" else p for p in compiler]
        if not compiler:raise ValidationError("CC is empty")
        return compiler
    for candidate in ("cc","gcc","clang"):
        if shutil.which(candidate):return [candidate]
    return ["cc"]

def invoke(args):
    try:return subprocess.run(args,capture_output=True,timeout=60)
    except (OSError,subprocess.TimeoutExpired) as e:raise ValidationError(f"Compiler unavailable or timed out: {e}") from e

def compiler_identity(compiler=None):
    compiler=compiler or command()
    path=shutil.which(compiler[0])
    if path is None:raise ValidationError("C compiler not found: "+compiler[0])
    path=Path(path).resolve();s=path.stat()
    env=tuple((k,os.environ.get(k)) for k in ENV_KEYS)
    key=(tuple(compiler),str(path),s.st_size,s.st_mtime_ns,env,sys.platform)
    if key not in _COMPILERS:
        res=invoke(compiler+["--version"])
        if res.returncode:raise ValidationError("Unable to identify C compiler")
        _COMPILERS[key]=sha(repr(key).encode()+res.stdout+res.stderr)
    return _COMPILERS[key]

def cache_root():
    if os.environ.get("JEM_CACHE","").lower() in ("0","off","false"):return None
    root=Path(os.environ.get("JEM_CACHE_DIR") or Path(os.environ.get("XDG_CACHE_HOME") or Path.home()/".cache")/"jem"/"native-v1")
    try:
        if root.is_symlink():return None
        root.mkdir(parents=True,exist_ok=True,mode=0o700)
        info=root.stat()
        if not stat.S_ISDIR(info.st_mode) or (os.name=="posix" and (info.st_uid!=os.getuid() or info.st_mode&0o077)):return None
        return root
    except OSError:return None

def load_cached(root,key):
    if root is None:return None
    p=root/(key+".bin")
    try:
        if p.is_symlink() or p.stat().st_size>MAX_BINARY+65:return None
        raw=p.read_bytes()
        checksum,sep,binary=raw.partition(b"\n")
        if sep and checksum==sha(binary).encode():
            try:os.utime(p,None)
            except OSError:pass
            return binary
    except OSError:pass
    return None

def save_cached(root,key,binary):
    if root is None or len(binary)>MAX_BINARY:return
    tmp=None
    try:
        fd,tmp=tempfile.mkstemp(dir=root,prefix=".native-")
        with os.fdopen(fd,"wb") as f:f.write(sha(binary).encode()+b"\n"+binary)
        os.replace(tmp,root/(key+".bin"));tmp=None
        entries=[]
        for p in root.glob("*.bin"):
            try:
                if not p.is_symlink():
                    s=p.stat();entries.append((s.st_mtime_ns,s.st_size,p))
            except OSError:pass
        total=sum(x[1] for x in entries);remaining=len(entries)
        for _,size,p in sorted(entries):
            if remaining<=MAX_ENTRIES and total<=MAX_CACHE_BYTES:break
            try:p.unlink();total-=size;remaining-=1
            except OSError:pass
    except OSError:pass # cache failure cannot prevent ordinary builds
    finally:
        if tmp is not None:
            try:os.unlink(tmp)
            except OSError:pass

def compile_lib(source,build,cache=False,stats=None):
    """cache=True additionally allows sharing a loaded *immutable* library."""
    start=time.perf_counter()
    source=Path(source).resolve()
    suffix=".dylib" if sys.platform=="darwin" else ".dll" if os.name=="nt" else ".so"
    compiler=command();toolchain=compiler_identity(compiler)
    include=Path(__file__).with_name("include")
    flags=["-std=c11","-O2","-shared","-I",str(include)]+([] if os.name=="nt" else ["-fPIC"])
    link=[] if os.name=="nt" else ["-lm"]
    prefix=repr((toolchain,flags,link,sys.platform,"jem-cache-v1")).encode()
    root=cache_root()
    memory_key=None
    if cache and root is not None:
        # Only bundled kernel and generated expression translation units use
        # the handle cache. Headers are included in the in-process key.
        sources=[source,*sorted(include.glob("*.h"))]
        if source.name=="kernel.c":sources=sorted(source.parent.glob("*.c"))+sorted(include.glob("*.h"))
        memory_key=sha(prefix+b"".join(f.name.encode()+b"\0"+f.read_bytes()+b"\0" for f in sources))
        if memory_key in _LIBS:
            _LIBS.move_to_end(memory_key)
            if stats is not None:stats.append({"source":source.name,"cache":"memory","wall_seconds":time.perf_counter()-start,"build_key":memory_key})
            return _LIBS[memory_key]
    build=Path(build);build.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(suffix=suffix,dir=build);os.close(fd)
    # Preprocess user includes on every build. Compile exactly the byte stream
    # that was hashed; no stale cache from changing relative/transitive headers.
    binary=None;key=None
    if root is not None:
        r=invoke(compiler+flags+["-E","-P",str(source)])
        if r.returncode:raise ValidationError(f"Compiler failed for {source.name}:\n{r.stderr.decode(errors='replace')}")
        key=sha(prefix+r.stdout);binary=load_cached(root,key)
    hit=binary is not None
    def compile_fresh():
        if root is not None:
            fd,pre=tempfile.mkstemp(suffix=".i",dir=build)
            with os.fdopen(fd,"wb") as f:f.write(r.stdout)
            res=invoke(compiler+flags+[pre,"-o",tmp]+link)
            # Report normal source/line diagnostics if the preprocessed build fails.
            if res.returncode:res=invoke(compiler+flags+[str(source),"-o",tmp]+link)
            elif key is not None:save_cached(root,key,Path(tmp).read_bytes())
        else:res=invoke(compiler+flags+[str(source),"-o",tmp]+link)
        if res.returncode:raise ValidationError(f"Compiler failed for {source.name}:\n{res.stderr.decode(errors='replace')}")
    if hit:Path(tmp).write_bytes(binary)
    else:compile_fresh()
    try:lib=ct.CDLL(tmp)
    except OSError as e:
        if not hit:raise ValidationError(f"Cannot load compiled {source.name}: {e}") from e
        # A copied artifact may depend on a changed dynamic library. Retry
        # compilation once rather than treating a cache hit as authoritative.
        hit=False;compile_fresh()
        try:lib=ct.CDLL(tmp)
        except OSError as retry:raise ValidationError(f"Cannot load compiled {source.name}: {retry}") from retry
    if memory_key is not None:
        _LIBS[memory_key]=lib
        if len(_LIBS)>16:_LIBS.popitem(last=False)
    if stats is not None:stats.append({"source":source.name,"cache":"disk" if hit else "compiled","wall_seconds":time.perf_counter()-start,"build_key":key})
    return lib
