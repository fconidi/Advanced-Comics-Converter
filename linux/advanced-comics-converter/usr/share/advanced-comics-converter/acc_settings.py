"""Versioned, non-destructive preferences; never remember replacement permission."""
import json
import os
from pathlib import Path
import stat
import tempfile


def settings_path():
    root=Path(os.environ.get('XDG_CONFIG_HOME',Path.home()/'.config'))
    if not root.is_absolute():
        root=Path.home()/'.config'
    return root/'advanced-comics-converter'/'preferences.json'


def validated(values):
    result={}
    for key,value in values.items():
        valid=False
        if key=='language': valid=value in ('auto','en','it','es','de','fr')
        elif key=='jobs': valid=type(value) is int and 0<=value<=64
        elif key=='timeout_seconds': valid=type(value) in (int,float) and 0<value<=86400
        elif key=='jpeg_quality': valid=value is None or (type(value) is int and 1<=value<=100)
        elif key=='recursive': valid=type(value) is bool
        elif key=='output_directory': valid=value is None or (isinstance(value,str) and '\0' not in value)
        if valid: result[key]=value
    return result


def read_document(path):
    descriptor=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        info=os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>65536:
            raise ValueError('Unsafe preferences destination')
        with os.fdopen(descriptor,'r',encoding='utf-8',closefd=False) as stream:
            text=stream.read(65537)
        if len(text)>65536:
            raise ValueError('Preferences document too large')
        data=json.loads(text)
        if not isinstance(data,dict) or data.get('schema')!=1:
            raise ValueError('Invalid preferences destination')
        return data,info
    finally:
        os.close(descriptor)


def load_settings():
    try:
        data,_=read_document(settings_path())
        return validated(data)
    except (OSError,ValueError,TypeError):
        return {}


def save_settings(values):
    path=settings_path()
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    try:
        info=path.lstat()
    except FileNotFoundError: info=None
    if info and (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1):
        raise ValueError('Unsafe preferences destination')
    # Never overwrite a file whose bytes are not our own preference document.
    if info:
        _,verified=read_document(path)
        if (info.st_dev,info.st_ino)!=(verified.st_dev,verified.st_ino):
            raise ValueError('Preferences destination changed')
    descriptor,temporary=tempfile.mkstemp(prefix='.preferences-',dir=path.parent)
    try:
        with os.fdopen(descriptor,'w',encoding='utf-8') as stream:
            json.dump(dict(schema=1,**validated(values)),stream,ensure_ascii=True,indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        if info and (path.lstat().st_dev,path.lstat().st_ino,path.lstat().st_mtime_ns,path.lstat().st_size)!=(info.st_dev,info.st_ino,info.st_mtime_ns,info.st_size):
            raise ValueError('Preferences destination changed')
        if info:
            os.replace(temporary,path)
        else:
            os.link(temporary,path)
        directory=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try: os.fsync(directory)
        finally: os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)
