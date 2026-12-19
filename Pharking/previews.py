"""Run parsers with a time limit. Keep short-lived previews out of the library."""
import base64
import copy
import json
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

READER=Path(__file__).with_name("file_reader.py")
MAX=8*1024**2
TTL=15*60
ITEMS=32
_lock=threading.Lock()
_slots=threading.BoundedSemaphore(2)
_cache={}


def prune():
    for key in list(_cache):
        if time.monotonic()-_cache[key][0] >= TTL:
            del _cache[key]


def lookup(key):
    with _lock:
        prune()
        if not isinstance(key,str) or key not in _cache:
            raise ValueError("预览不存在或已过期，请重新预览文件")
        return copy.deepcopy(_cache[key][1])


def preview(p):
    name=p.get("name")
    if not isinstance(name,str) or not 0<len(name)<=240 or re.search(r'[/\\:\x00-\x1f]',name):
        raise ValueError("请选择有效文件")
    try:
        data=base64.b64decode(p["data"],validate=True)
    except (KeyError,TypeError,ValueError):
        raise ValueError("文件读取不完整，请重新选择")
    if not data or len(data)>MAX:
        raise ValueError("文件为空或超过 8 MB")
    member=p.get("member")
    if member is not None and (type(member)!=int or not 0<=member<64):
        raise ValueError("无效包内编号")
    if not _slots.acquire(timeout=2):
        raise ValueError("本地解析器正忙，请稍后重试该文件")
    try:
        head=(json.dumps([name,member])+"\n").encode()
        res=subprocess.run([sys.executable,"-B","-X","utf8",str(READER)],input=head+data,
                           stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=120,check=True)
        parsed=json.loads(res.stdout)
    except subprocess.TimeoutExpired:
        raise ValueError("文件解析超过 120 秒，请分段或重试")
    except (OSError,subprocess.CalledProcessError,ValueError):
        raise ValueError("本地文件解析器未完成，请检查文件或依赖后重试")
    finally:
        _slots.release()
    for item in parsed["files"]:
        item["id"]=None
        if item["error"] is None:
            with _lock:
                prune()
                while len(_cache)>=ITEMS:
                    del _cache[next(iter(_cache))]
                item["id"]=uuid.uuid4().hex
                _cache[item["id"]]=(time.monotonic(),copy.deepcopy(item))
    return parsed


def source_fields(p,original):
    edited={}
    for name,size in (("name",150),("citation",500),("extent",12)):
        value=p.get(name,original.get(name,""))
        if not isinstance(value,str) or len(value.strip())>size:
            raise ValueError("标题、出处或范围过长")
        edited[name]=value.strip()
    if not edited["name"]:
        edited["name"]=original.get("name") or "未命名"
    edited["extent"]=edited["extent"] or "范围未注明"
    if edited["extent"] not in ("范围未注明","摘要","正文节选","全文"):
        raise ValueError("原文范围无效")
    if edited["extent"]=="全文" and original.get("incomplete"):
        raise ValueError("存在未读内容，请先补齐或选择其他范围")
    return edited
