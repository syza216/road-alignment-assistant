"""Trusted local AutoCAD conversion of a fixed-name copy, with bounded owned processes."""
import ctypes,json,os,shutil,subprocess
from hashlib import sha256
from pathlib import Path
import psutil

from runtime_paths import RUNTIME
from retrieval_common import atomic_json,workspace_lock
from cad_geometry import CadError

from local_settings import settings as local_settings
DEFAULT_EXE=Path(os.environ.get('PROGRAMFILES','C:/Program Files'))/'Autodesk/AutoCAD 2021/accoreconsole.exe'
KNOWN_DWG=RUNTIME/'examples/example.dwg'

def binary_version(path):
    if os.name!='nt':return None
    try:
        from ctypes import wintypes
        api=ctypes.windll.version
        api.GetFileVersionInfoSizeW.argtypes=[wintypes.LPCWSTR,ctypes.POINTER(wintypes.DWORD)]
        api.GetFileVersionInfoW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p]
        api.VerQueryValueW.argtypes=[ctypes.c_void_p,wintypes.LPCWSTR,ctypes.POINTER(ctypes.c_void_p),ctypes.POINTER(ctypes.c_uint)]
        size=api.GetFileVersionInfoSizeW(str(path),None)
        if not size:return None
        buffer=ctypes.create_string_buffer(size);pointer=ctypes.c_void_p();length=ctypes.c_uint()
        if not api.GetFileVersionInfoW(str(path),0,size,buffer):return None
        if not api.VerQueryValueW(buffer,'\\',ctypes.byref(pointer),ctypes.byref(length)):return None
        fields=ctypes.cast(pointer,ctypes.POINTER(ctypes.c_uint32));ms,ls=fields[2],fields[3]
        return '.'.join(map(str,[ms>>16,ms&65535,ls>>16,ls&65535]))
    except (OSError,ValueError,AttributeError):return None

def converter_info():
    configured=RUNTIME/'cad-config.json'
    settings=json.loads(configured.read_text(encoding='utf-8')) if configured.is_file() else {}
    path=Path(local_settings().get('converter_executable',settings.get('converter_executable',DEFAULT_EXE)))
    exists=os.name=='nt' and path.is_absolute() and path.is_file() and path.name.lower()=='accoreconsole.exe'
    return {'available':bool(exists),'kind':'AUTOCAD_CORE_CONSOLE','path':str(path),
        'version':binary_version(path) if exists else None,
        'executable_sha256':sha256(path.read_bytes()).hexdigest() if exists else None,
        'notice':'使用本机已有AutoCAD，不安装或下载转换软件；缺失时可在CAD中另存为DXF。'}

def terminate_owned(process):
    """Only this subprocess tree; never a global AutoCAD/VPN process-name kill."""
    stopped=[]
    try:
        root=psutil.Process(process.pid);created=root.create_time();children=root.children(recursive=True)
        for child in reversed(children):
            try:
                if child.create_time()>=created:child.terminate();stopped.append(child.pid)
            except psutil.Error:pass
        root.terminate();stopped.append(root.pid)
        process.wait(timeout=8)
    except (psutil.Error,subprocess.TimeoutExpired):
        if process.poll() is None:process.kill();process.wait(timeout=8)
    return stopped

def convert(original,work,timeout=180,info=None):
    info=info or converter_info()
    if not info['available']:raise CadError('本机DWG转换器不可用。请在CAD中另存为DXF后上传；任务和原文件已保留。')
    work=Path(work);work.mkdir(parents=True,exist_ok=True);original=Path(original)
    before=sha256(original.read_bytes()).hexdigest();source=work/'input.dwg';shutil.copy2(original,source)
    for sub in ['temp','profile']:(work/sub).mkdir(exist_ok=True)
    script=work/'convert.scr'
    script.write_bytes(b'FILEDIA\n0\nCMDECHO\n0\nSECURELOAD\n2\nLEGACYCODESEARCH\n0\n_.DXFOUT\noutput.dxf\n16\n_.QUIT\n_N\n')
    env=os.environ.copy();env.update(TEMP=str(work/'temp'),TMP=str(work/'temp'))
    args=[info['path'],'/i',str(source),'/s',str(script),'/isolate','cad-m5-'+work.parent.name,str(work/'profile'),'/readonly']
    record={'converter':info,'input_sha256':before,'copy_sha256_before':sha256(source.read_bytes()).hexdigest(),
            'timeout_seconds':timeout,'arguments':args,'script_sha256':sha256(script.read_bytes()).hexdigest(),
            'status':'QUEUED','exit_code':None,'terminated_owned_pids':[]}
    atomic_json(work/'conversion.json',record)
    # Isolate SDK/CLI work from another simultaneous personal conversion.
    with workspace_lock(RUNTIME/'cad-converter.lock',timeout=240):
        with (work/'converter-console.log').open('wb') as log:
            process=subprocess.Popen(args,cwd=work,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            record.update(status='RUNNING',pid=process.pid,process_created=psutil.Process(process.pid).create_time())
            atomic_json(work/'conversion.json',record)
            try:record['exit_code']=process.wait(timeout=timeout);record['status']='FINISHED'
            except subprocess.TimeoutExpired:record['terminated_owned_pids']=terminate_owned(process);record['status']='TIMEOUT'
    record.update(original_sha256_after=sha256(original.read_bytes()).hexdigest(),copy_sha256_after=sha256(source.read_bytes()).hexdigest())
    record['original_unchanged']=record['original_sha256_after']==before
    atomic_json(work/'conversion.json',record)
    if not record['original_unchanged']:raise CadError('上传原件摘要在转换期间变化，停止使用输出。')
    if record['status']=='TIMEOUT':raise CadError('DWG转换超时，已结束本次转换进程；保留输入与日志，可显式重试。')
    if record['exit_code']!=0 or not (work/'output.dxf').is_file():raise CadError('DWG转换未生成有效输出文件，请查看转换记录或另存为DXF。')
    if (work/'output.dxf').stat().st_size>128*1024*1024:raise CadError('转换后的DXF超过128MB，请在CAD中导出局部图纸。')
    return work/'output.dxf',record
