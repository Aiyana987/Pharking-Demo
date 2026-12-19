"""One local file per invocation. Never extract an archive on disk or fetch links."""
import io
import json
import hashlib
import math
import posixpath
import re
import stat
import sys
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

LOCAL = Path(__file__).resolve().parent / ".local" / "ocr"
if LOCAL.is_dir():
    sys.path.insert(0, str(LOCAL))

MAX = 8 * 1024**2
MAX_TEXT = 120000
EXTENTS = ("范围未注明", "摘要", "正文节选", "全文")
ALLOWED = {"txt","md","markdown","pdf","docx","pptx","png","jpg","jpeg"}
OFFICE = {"docx","pptx"}
DEFAULT = "范围未注明"


def block(loc, text="", method="native", error=None):
    text = text.replace("\x00","").strip()
    if not text:
        error = error or "没有读到文字，请核对原件"
        method = "unread"
    return dict(location=loc, text=text, method=method, error=error)


def suffix(name):
    return PurePosixPath(name).suffix.lower()[1:]


def bad_entry(z, office):
    name = z.orig_filename
    path = name.rstrip("/")
    if (not path or len(path)>240 or re.search(r'[:\\\x00-\x1f]',name)
            or any(s in ("",".","..") or s.rstrip(". ")!=s for s in path.split("/"))):
        return "路径不安全或过长"
    mode = stat.S_IFMT(z.external_attr >> 16)
    if mode not in (0, stat.S_IFDIR, stat.S_IFREG) or (z.external_attr & 0x400):
        return "不允许链接或特殊条目"
    if z.flag_bits & 1:
        return "不允许加密条目"
    if z.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        return "不支持此压缩方式"
    if z.file_size > (16*1024**2 if office else MAX) or z.file_size > max(z.compress_size,1)*(250 if office else 100):
        return "单项大小或压缩比超限"
    if not office and not z.is_dir() and suffix(path) not in ALLOWED:
        return "不支持的格式或嵌套压缩包"
    return None


def directory(z, office=False):
    entries = z.infolist()
    if len(entries) > (1024 if office else 64) or sum(i.file_size for i in entries)>32*1024**2:
        raise ValueError("压缩包超限，请减至 64 项、解压总量 32 MB 以内")
    members = []
    seen = set()
    for i, info in enumerate(entries):
        reason = bad_entry(info,office)
        key = info.filename.casefold()
        if key in seen:
            reason = "重复名称"
        seen.add(key)
        if office and reason:
            raise ValueError("Office 内部条目不可用，"+reason)
        if not info.is_dir() or reason:
            members.append(dict(index=i,name=info.filename[:241],size=info.file_size,error=reason))
    return members


def xml(z, path):
    try:
        from defusedxml import ElementTree
    except ImportError:
        raise ValueError("缺少 defusedxml，请安装导入组件")
    raw = z.read(path)
    return ElementTree.fromstring(raw, forbid_dtd=True, forbid_entities=True, forbid_external=True)


def local(tag):
    return tag.rsplit("}",1)[-1]


def office(data, fmt):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        directory(z,True)
        names = z.namelist()
        if "[Content_Types].xml" not in names:
            raise ValueError("Office 文件结构不完整")
        types = [n.get("ContentType","").lower() for n in xml(z,"[Content_Types].xml")]
        main = "wordprocessingml.document" if fmt=="docx" else "presentationml.presentation"
        if not any(t.endswith(main+".main+xml") for t in types):
            raise ValueError("内部格式与扩展名不一致")
        if any(re.search(r'macroenabled|vba|activex|oleobject',t) for t in types):
            raise ValueError("拒绝包含宏或嵌入对象的文档")
        rels = {}
        for path in names:
            printer_settings=re.fullmatch(r'(?:ppt|word)/printerSettings/printerSettings\d+\.bin',path)
            if (re.search(r'(?i)(?:^|/)(?:embeddings|activex|externallinks)/|vbaproject',path)
                    or (path.lower().endswith(".bin") and not printer_settings)):
                raise ValueError("不读取宏、外链或嵌入对象")
            if not path.lower().endswith(".rels"):
                continue
            rels[path] = {}
            for e in xml(z,path):
                url = unquote(e.get("Target","")).strip()
                if (e.get("TargetMode","").lower() not in ("","internal")
                        or re.search(r'(^//|:|\\|\x00)',url)
                        or re.search("(?i)vba|oleobject|activex|attachedtemplate",e.get("Type",""))):
                    raise ValueError("包含外部关系或活动对象，请先移除外链、宏和嵌入对象")
                rels[path][e.get("Id")] = url
        meta = {}
        if "docProps/core.xml" in names:
            for n in xml(z,"docProps/core.xml"):
                if local(n.tag) in ("creator","title") and n.text:
                    meta["author" if local(n.tag)=="creator" else "title"]=n.text.strip()
        blocks = []
        if fmt=="docx":
            body=xml(z,"word/document.xml").find("{*}body")
            if body is None:
                raise ValueError("未找到 Word 正文")
            counter = tables = 0
            def paragraph(n):
                return "".join((t.text or "") if local(t.tag)=="t" else
                               {"tab":"\t","br":"\n","cr":"\n"}.get(local(t.tag),"")
                               for t in n.iter()).strip()
            for part in body:
                if local(part.tag)=="p":
                    counter+=1
                    text=paragraph(part)
                    if text:
                        blocks.append(block(f"第 {counter} 段",text))
                elif local(part.tag)=="tbl":
                    tables+=1
                    for r,row in enumerate(part.findall("{*}tr"),1):
                        line=" | ".join(" ".join(paragraph(p) for p in c.findall(".//{*}p"))
                                        for c in row.findall("{*}tc"))
                        if line.strip(" |"):
                            blocks.append(block(f"表 {tables} 第 {r} 行",line))
            warnings=["仅解析正文段落和表格行，未读取页眉页脚、批注、图片及其他嵌入内容。"]
        else:
            pres=xml(z,"ppt/presentation.xml")
            links=rels.get("ppt/_rels/presentation.xml.rels",{})
            slides=pres.findall("./{*}sldIdLst/{*}sldId")
            if len(slides)>160:
                raise ValueError("幻灯片不能超过 160 张")
            for i,node in enumerate(slides,1):
                key=next((v for k,v in node.attrib.items() if k.endswith("}id")),None)
                target=links.get(key,"")
                part=posixpath.normpath(posixpath.join("ppt",target)).lstrip("/")
                if not re.fullmatch(r"ppt/slides/[^/]+\.xml",part) or part not in names:
                    blocks.append(block(f"幻灯片 {i}",error="幻灯片关系缺失"))
                    continue
                root=xml(z,part)
                hidden=root.get("show","1").lower() in ("0","false")
                lines=["".join(t.text or "" for t in p.findall(".//{*}t")) for p in root.findall(".//{*}p")]
                blocks.append(block(f"幻灯片 {i}"+("（隐藏）" if hidden else ""),"\n".join(lines)))
            warnings=["按演示顺序提取文字，隐藏页保留并标记。图片、母版及备注未读取。"]
    return blocks, meta, warnings


def plain(data, fmt):
    if data.startswith((b"\xff\xfe",b"\xfe\xff")):
        enc="utf-16"
    else:
        try:
            data.decode("utf-8-sig")
            enc="utf-8-sig"
        except UnicodeDecodeError:
            enc="gb18030"
    try:
        text=data.decode(enc)
    except UnicodeError:
        raise ValueError("无法解码，请使用 UTF-8、带 BOM 的 UTF-16 或 GB18030")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", text):
        raise ValueError("发现二进制内容，不能作为文本导入")
    text=text.replace("\r\n","\n").replace("\r","\n")
    out=[block(f"第 {i} 段",p) for i,p in enumerate(re.split(r"\n[ \t]*\n+",text),1) if p.strip()]
    notes=["按 GB18030 读取，请核对编码。"] if enc=="gb18030" else []
    if fmt in ("md","markdown"):
        notes.append("保留 Markdown 原文，不渲染脚本或访问链接。")
    return out,{},notes


class OCR:
    reader = None

    def read(self, image, location, fallback=""):
        try:
            import numpy as np
            from rapidocr_onnxruntime import RapidOCR
            if self.reader is None:
                self.reader=RapidOCR()
            image.thumbnail((2000,2000))
            arr=np.asarray(image.convert("RGB"))[:,:,::-1].copy()
            parts,_=self.reader(arr)
            text="\n".join(str(t[1]) for t in parts or () if str(t[1]).strip())
            if not text.strip():
                raise ValueError()
            return block(location,text,"ocr")
        except ImportError:
            reason="缺少本地 OCR 组件，请安装 requirements-ocr.txt"
        except Exception:
            reason="OCR 未读到可靠文本，请核对原件或换用更清晰的扫描件"
        return block(location,fallback,"native",reason)


def image_file(data,fmt,reader):
    try:
        from PIL import Image,ImageOps
        with Image.open(io.BytesIO(data)) as img:
            if img.format not in ("PNG","JPEG") or img.width*img.height>16000000 or max(img.size)>10000:
                raise ValueError()
            return [reader.read(ImageOps.exif_transpose(img),"图片 1")],{},[]
    except ImportError:
        raise ValueError("缺少 Pillow，请安装图片组件")
    except Exception:
        raise ValueError("无法解析图片，请使用 1600 万像素以内的 PNG 或 JPEG")


def pdf(data,reader):
    from pypdf import PdfReader
    doc=PdfReader(io.BytesIO(data))
    if doc.is_encrypted:
        raise ValueError("PDF 已加密，请先解锁副本")
    if len(doc.pages)>80:
        raise ValueError("PDF 超过 80 页，请分段处理")
    meta={}
    if doc.metadata:
        meta={"title":doc.metadata.title,"author":doc.metadata.author}
    blocks=[]
    raster=None
    try:
        for i,page in enumerate(doc.pages):
            loc=f"第 {i+1} 页"
            try:
                text=(page.extract_text() or "").strip()
            except Exception:
                text=""
            try:
                resources=page.get("/Resources")
                objects=resources.get_object().get("/XObject") if resources else None
                image=bool(objects) and any(o.get_object().get("/Subtype") in ("/Image","/Form")
                                            for o in objects.get_object().values())
            except Exception:
                # A malformed image reference must not discard native text.
                image=True
            bad=bool(re.search(r"[\x00-\x08]|\ufffd|\(cid:\d+\)",text))
            if text and not bad and not (image and len(re.sub(r"\s","",text)) < 90):
                blocks.append(block(loc,text))
                continue
            try:
                import pypdfium2 as pdfium
                if raster is None:
                    raster=pdfium.PdfDocument(data)
                pg=raster[i]
                try:
                    w,h=pg.get_size()
                    if not all(math.isfinite(a) and 0<a<=16000 for a in (w,h)):
                        raise ValueError()
                    bmp=pg.render(scale=min(2.4,2000/max(w,h)))
                    try:
                        canvas=bmp.to_pil().convert("RGB")
                    finally:
                        bmp.close()
                finally:
                    pg.close()
                if canvas.convert("L").getextrema()[0]>249:
                    blocks.append(block(loc,error="空白页，未读取到文字"))
                else:
                    blocks.append(reader.read(canvas,loc,text if not bad else ""))
            except ImportError:
                blocks.append(block(loc,text if not bad else "",error="该页需要 PDFium 和本地 OCR 组件"))
            except Exception:
                blocks.append(block(loc,text if not bad else "",error="该页渲染失败，请检查原件"))
    finally:
        if raster is not None:
            raster.close()
    return blocks,meta,["按原页保留位置。未恢复复杂表格或多栏顺序，文字与图片混排页请核对原件。"]


def bibliography(name,blocks,meta):
    first="\n".join(b["text"][:1800] for b in blocks[:6])[:1800]
    lead=re.split(r"(?im)^\s*#*\s*(?:参考文献|references|bibliography|文献引用)\b",first,maxsplit=1)[0]
    vals={}
    basis={}
    for key,value in meta.items():
        if isinstance(value,str) and value.strip().lower() not in ("","untitled","anonymous","unknown","user","administrator","python-docx"):
            vals[key]=" ".join(value.split())[:140]
            basis[key]="文件属性"
    pattern={"title":"title|标题|题名","author":"author[s]?|作者","journal":"journal|期刊|刊名",
             "year":"year|published|年份|出版年|发表年份","doi":"doi"}
    for key,label in pattern.items():
        m=re.search(r"(?im)^[ \t#*]*(?:"+label+r")[ *]*[:：][ *]*([^\n]{1,180})",lead)
        if not m:
            continue
        v=m[1].strip().strip("*")
        if key=="year":
            y=re.match(r"(?:19|20)\d{2}(?!\d)",v)
            if not y:continue
            v=y[0]
        if key=="doi":
            doi=re.match(r"(?:https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/[^\s]+)",v,re.I)
            if not doi:continue
            v=doi[1].rstrip(".,;，。")
        if v and (key!="title" or key not in vals):
            vals[key]=v[:150]
            basis[key]="文首明确标记"
    if "title" not in vals:
        line=lead.strip().split("\n")[0].strip()
        if (2<=len(line)<=140 and not re.search(r"[:：。！？.!?]$|[:：]|^---",line)
                and (line.startswith("#") or "\n" in lead.strip())):
            vals["title"]=line.lstrip("# ").strip() or PurePosixPath(name).stem[:150]
            basis["title"]="正文首行，待核"
        else:
            vals["title"]=PurePosixPath(name).stem[:150] or "未命名"
            basis["title"]="文件名"
    m=re.search(r"(?m)^\s*(?:原文范围|范围)[：:]\s*(摘要|正文节选|全文)\s*$",lead)
    extent=m[1] if m else DEFAULT
    basis["extent"]="文首明确标记" if m else "未知"
    cite=" · ".join(vals[k] for k in ("author","journal","year","doi") if k in vals)[:500]
    return dict(title=vals["title"],metadata={k:vals.get(k) for k in pattern},basis=basis,
                citation=cite,extent=extent)


def parse(name,data,member=None,archive=None):
    if not data or len(data)>MAX:
        raise ValueError("文件为空或超过 8 MB")
    fmt=suffix(name)
    reader=OCR()
    if member is not None and fmt!="zip":
        raise ValueError("只有 ZIP 可选择成员")
    if fmt=="zip" and not archive:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            members=directory(z)
            if not members:
                raise ValueError("ZIP 中没有文件")
            if member is None:
                return {"files":[],"members":members}
            item=next((x for x in members if type(member)==int and x["index"]==member),None)
            if not item or item["error"]:
                raise ValueError("无效或受限制的压缩包成员")
            info=z.infolist()[member]
            with z.open(info) as f:
                raw=f.read(MAX+1)
            if len(raw)!=info.file_size:
                raise ValueError("包内文件大小不一致")
            return parse(item["name"],raw,archive=name)
    if fmt not in ALLOWED:
        raise ValueError("暂不支持该文件类型")
    if data.startswith(b"%PDF-") and fmt=="pdf":
        blocks,meta,notes=pdf(data,reader)
    elif fmt in OFFICE and data.startswith(b"PK\x03\x04"):
        blocks,meta,notes=office(data,fmt)
    elif (fmt=="png" and data.startswith(b"\x89PNG\r\n\x1a\n")) or (fmt in ("jpg","jpeg") and data.startswith(b"\xff\xd8\xff")):
        blocks,meta,notes=image_file(data,fmt,reader)
    elif fmt in ("md","markdown","txt") and not data.startswith((b"%PDF",b"PK",b"MZ\x90",b"\xff\xd8\xff")):
        blocks,meta,notes=plain(data,fmt)
    else:
        raise ValueError("文件内容与扩展名不符，请检查格式")
    if len(blocks)>2600 or sum(len(b["text"]) for b in blocks)>MAX_TEXT:
        raise ValueError("文献超出 2600 个区块或 12 万字符，请拆分")
    bib=bibliography(name,blocks,meta)
    warnings=notes+[b["location"]+" · "+b["error"] for b in blocks if b["error"]]
    if any(b["error"] for b in blocks):
        bib["extent"]=DEFAULT
        bib["basis"]["extent"]="存在未读内容"
    if any(b["method"]=="ocr" for b in blocks):
        warnings.append("OCR 按图像识别，请逐字核对药名、数字、单位和否定。")
    readable=any(b["text"] for b in blocks)
    return {"files":[dict(name=name,format=fmt,blocks=blocks,archive=archive,
                          sha256=hashlib.sha256(data).hexdigest(),warnings=warnings,
                          error=None if readable else "未读到可用文字，请检查原件或 OCR 组件",**bib)]}


def safe_parse(name,data,member=None):
    try:
        return parse(name,data,member)
    except ImportError:
        reason="缺少本地解析组件，请安装对应依赖"
    except ValueError as ex:
        reason=str(ex)[:180] or "格式错误"
    except Exception:
        reason="文件结构异常或受保护，请检查原件后重试"
    return {"files":[dict(name=name,format=suffix(name),error=reason,warnings=[],blocks=[],
                          title="",citation="",extent=DEFAULT,id=None)]}


if __name__=="__main__":
    from contextlib import redirect_stdout
    name,member=json.loads(sys.stdin.buffer.readline().decode("utf8"))
    with redirect_stdout(sys.stderr):
        result=safe_parse(name,sys.stdin.buffer.read(MAX+1),member)
    sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False).encode("utf8"))
