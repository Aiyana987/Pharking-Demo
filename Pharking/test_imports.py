"""Local-only import tests. Optional modules are required for Office and PDF tests."""
import base64
import csv
import io
import json
import threading
import tempfile
import unittest
import zipfile
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

import file_reader as reader
import previews
import server as srv


def bundle(pairs):
    handle=io.BytesIO()
    with zipfile.ZipFile(handle,"w",compression=zipfile.ZIP_DEFLATED) as out:
        for name,data in pairs:
            out.writestr(name,data)
    return handle.getvalue()


def office(fmt,extra=None):
    word=fmt=="docx"
    main="wordprocessingml.document" if word else "presentationml.presentation"
    items=[("[Content_Types].xml",'<Types><Override ContentType="application/vnd.openxmlformats-officedocument.'+main+'.main+xml"/></Types>')]
    if word:
        items+=[("word/document.xml",'<document><body><p><r><t>Title</t></r></p><tbl><tr><tc><p><t>甲</t></p></tc><tc><p><t>乙</t></p></tc></tr></tbl><p><t>末段</t></p></body></document>')]
    else:
        items+=[("ppt/presentation.xml",'<presentation xmlns:r="urn:id"><sldIdLst><sldId r:id="b"/><sldId r:id="a"/></sldIdLst></presentation>'),
                ("ppt/_rels/presentation.xml.rels",'<Relationships><Relationship Id="a" Target="slides/slide1.xml"/><Relationship Id="b" Target="slides/slide2.xml"/></Relationships>'),
                ("ppt/slides/slide1.xml",'<sld show="0"><p><r><t>First</t></r></p></sld>'),
                ("ppt/slides/slide2.xml",'<sld><p><r><t>Second</t></r></p></sld>')]
    return bundle(items+(extra or []))


def encoded(name,raw,**params):
    return dict(op="preview",name=name,data=base64.b64encode(raw).decode(),**params)


class Files(unittest.TestCase):
    def test_encoding_and_bibliography(self):
        article="# 示例题名\n作者：甲\n期刊：期刊乙\n年份：2024\nDOI: 10.1234/ABC\n\n药物甲。"
        for enc in ("utf8","utf-16","gb18030"):
            x=reader.parse("a.md",article.encode(enc))["files"][0]
            self.assertEqual(x["title"],"示例题名")
            self.assertEqual(x["extent"],"范围未注明")
            self.assertEqual(x["citation"],"甲 · 期刊乙 · 2024 · 10.1234/ABC")
            self.assertEqual(x["blocks"][-1]["location"],"第 2 段")
        x=reader.parse("paper.txt",b"This happened in 1990.\nReferences\nDOI: 10.9999/xyz")["files"][0]
        self.assertFalse(x["citation"])
        self.assertIsNone(x["metadata"]["year"])

    def test_zip_limits(self):
        sym=zipfile.ZipInfo("shortcut.txt")
        sym.external_attr=0o120777 << 16
        entries=[("good/a.txt",b"User text"),("bad.pdf",b"non-pdf"),("../x.txt",b"x"),
                 ("bad.zip",b"PK"),("/a.md",b"1"),(sym,b"file"),("bomb.md",b"0"*110000),
                 ("f.docm",b"file"),("nested.docx",bundle([("a.txt",b"x")]))]
        pack=bundle(entries)
        first=reader.parse("batch.zip",pack)
        self.assertFalse(first["files"])
        self.assertTrue(all(m["error"] for m in first["members"][2:8]))
        x=reader.parse("batch.zip",pack,0)["files"][0]
        self.assertEqual((x["archive"],x["name"]),("batch.zip","good/a.txt"))
        for i in range(1,len(entries)):
            self.assertTrue(reader.safe_parse("batch.zip",pack,i)["files"][0]["error"])
        self.assertRaises(ValueError,reader.parse,"batch.zip",bundle([(f"{n}.txt",b"x") for n in range(65)]))
        z=zipfile.ZipInfo("x.txt")
        z.flag_bits=1
        self.assertIn("加密",reader.bad_entry(z,False))

    def test_office(self):
        item=reader.parse("test.docx",office("docx"))["files"][0]
        self.assertEqual([b["text"] for b in item["blocks"]],["Title","甲 | 乙","末段"])
        item=reader.parse("test.pptx",office("pptx",[("ppt/printerSettings/printerSettings1.bin",b"settings")]))["files"][0]
        self.assertEqual([b["text"] for b in item["blocks"]],["Second","First"])
        self.assertIn("隐藏",item["blocks"][1]["location"])
        for entry in [("word/vbaProject.bin",b"bad"),("word/_rels/document.xml.rels",
            b'<Relationships><Relationship TargetMode="External" Target="https://example.org"/></Relationships>'),
            ("docProps/core.xml",b'<!DOCTYPE doc><doc/>')]:
            self.assertTrue(reader.safe_parse("test.docx",office("docx",[entry]))["files"][0]["error"])

    def test_pdf_blank_and_encrypted(self):
        from pypdf import PdfWriter
        for protected in (True,False):
            writer=PdfWriter()
            writer.add_blank_page(width=100,height=100)
            if protected:writer.encrypt("demo-only")
            handle=io.BytesIO()
            writer.write(handle)
            item=reader.safe_parse("a.pdf",handle.getvalue())["files"][0]
            self.assertTrue(item["error"])
            if protected:self.assertIn("加密",item["error"])
            else:self.assertEqual(item["blocks"][0]["method"],"unread")

    def test_cache_expiration_and_timeout(self):
        item=previews.preview(encoded("a.txt",b"example"))["files"][0]
        self.assertTrue(item["id"])
        with patch.object(previews,"TTL",-1):
            with self.assertRaises(ValueError):previews.lookup(item["id"])
        with patch.object(previews.subprocess,"run",side_effect=previews.subprocess.TimeoutExpired("local",120)):
            with self.assertRaisesRegex(ValueError,"120"):previews.preview(encoded("a.txt",b"example"))

    def test_ocr_unavailable(self):
        with patch.dict("sys.modules",{"rapidocr_onnxruntime":None}):
            result=reader.OCR().read(None,"第 2 页")
            self.assertEqual(result["method"],"unread")
            self.assertIn("缺少",result["error"])
            result=reader.OCR().read(None,"第 1 页","Header")
            self.assertEqual(result["text"],"Header")
            self.assertTrue(result["error"])
        with self.assertRaisesRegex(ValueError,"未读"):
            previews.source_fields({"extent":"全文"},dict(name="test",incomplete=True))

    def test_local_scan(self):
        from importlib.util import find_spec
        if not all(find_spec(m) for m in ("rapidocr_onnxruntime","PIL","pypdfium2")):
            self.skipTest("需要本机 OCR 依赖")
        from PIL import Image,ImageDraw,ImageFont
        img=Image.new("RGB",(820,170),"white")
        ImageDraw.Draw(img).text((35,50),"Drug Study 2026",fill="black",font=ImageFont.load_default(size=58))
        handle=io.BytesIO()
        img.save(handle,format="PDF",resolution=110)
        item=reader.parse("scan.pdf",handle.getvalue())["files"][0]
        self.assertIsNone(item["error"])
        self.assertEqual(item["blocks"][0]["method"],"ocr")
        self.assertIn("2026",item["blocks"][0]["text"])

    def test_page_offsets_partial_and_export(self):
        # Freeze the OCR output so this also tests the no-GPU / no-OCR install.
        blocks=[reader.block("第 1 页","句末。\n  患者使用药物甲后出现皮疹。"),
                reader.block("第 2 页",error="未读页"),
                reader.block("第 3 页","🔎患者使用药物乙后出现头痛。  第二句。","ocr")]
        item=dict(id="pages",name="研究/附件.pdf",archive="病例.zip",format="pdf",
                  title="测试",citation="",extent=reader.DEFAULT,metadata={},basis={},
                  sha256="a"*64,warnings=["未读页"],blocks=blocks)
        with patch.object(previews,"lookup",return_value=item):
            doc=srv.create(dict(preview_id="pages"))
            with self.assertRaisesRegex(ValueError,"未读"):
                srv.create(dict(preview_id="pages",extent="全文"))
        self.assertEqual(doc["empty_pages"],[2])
        self.assertEqual([(s["page"],s["start"]) for s in doc["segs"]],
                         [(1,0),(1,6),(3,0),(3,blocks[2]["text"].index("第二句"))])
        for seg in doc["segs"]:
            b=blocks[seg["page"]-1]
            self.assertEqual((seg["location"],seg["method"]),(b["location"],b["method"]))
            self.assertEqual(b["text"][seg["start"]:seg["start"]+len(seg["text"])],seg["text"])
        rows=list(csv.DictReader(io.StringIO(srv.table(doc).decode("utf-8-sig"))))
        self.assertTrue(all(r["文件名"]=="研究/附件.pdf" and r["ZIP 来源"]=="病例.zip" for r in rows))
        self.assertEqual(next(r["字段原件位置"] for r in rows if r["复核状态"]=="empty_page"),"第 2 页")
        row=next(r for r in rows if r["字段"]=="头痛")
        self.assertEqual([row[k] for k in ("药物原件位置","字段原件位置","字段识别方式")],["第 3 页","第 3 页","ocr"])
        self.assertEqual(row["字段原句"][int(row["字段起点"]):int(row["字段终点"])],"头痛")
        with tempfile.TemporaryDirectory() as tmp, patch.object(srv,"DB",Path(tmp)/"review.db"):
            srv.setup()
            with srv.conn(True) as db:
                srv.insert(db,doc)
                with self.assertRaisesRegex(ValueError,"未读"):
                    srv.mutate(db,dict(op="consent",doc=doc["id"],rev=0,allow=True))

    def test_loopback_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(srv,"DB",Path(tmp)/"review.db"):
            srv.setup()
            with srv.LocalServer(("127.0.0.1",0),srv.Handler) as http:
                thread=threading.Thread(target=http.serve_forever,daemon=True)
                thread.start()
                def call(body=None,url="/api",status=200):
                    c=HTTPConnection("127.0.0.1",http.server_port,timeout=12)
                    try:
                        c.request("POST" if body else "GET",url,json.dumps(body).encode() if body else None,
                                  {"Content-Type":"application/json"})
                        r=c.getresponse()
                        raw=r.read()
                        self.assertEqual(r.status,status,raw[:200])
                        return raw if url.endswith(".csv") else json.loads(raw)
                    finally:c.close()
                try:
                    raw=bundle([("study/one.md","# 研究题名\n作者：甲\n\n患者使用药物甲后出现皮疹。".encode()),
                                ("study/two.txt","患者主诉头痛。".encode())])
                    listing=call(encoded("paper.zip",raw))
                    self.assertEqual(len(listing["members"]),2)
                    result=call(encoded("paper.zip",raw,member=0))["files"][0]
                    self.assertEqual(len(call({"op":"read"})["library"]),1)
                    request={"op":"create","preview_id":result["id"]}
                    doc=call(request)["doc"]
                    self.assertEqual(doc["name"],"研究题名")
                    self.assertEqual(doc["segs"][-1]["location"],"第 2 段")
                    self.assertEqual(doc["segs"][-1]["method"],"native")
                    self.assertEqual(doc["rows"][0]["term"]["text"],"皮疹")
                    self.assertEqual(len(call(request)["library"]),2)
                    call(dict(request,text="override"),status=400)
                    edit=dict(op="source",doc=doc["id"],rev=0,name="新题名",citation="修改后",extent="摘要")
                    state=call(edit)
                    self.assertEqual(state["history"][0]["before"]["citation"],"甲")
                    self.assertFalse(state["doc"]["consent"])
                    call(edit,status=400)
                    url="/export/"+doc["id"]
                    rows=list(csv.DictReader(io.StringIO(call(url=url+".csv").decode("utf-8-sig"))))
                    self.assertEqual(rows[0]["字段原件位置"],"第 2 段")
                    self.assertEqual(rows[0]["文献出处"],"修改后")
                    self.assertEqual(rows[0]["文件名"],"study/one.md")
                    self.assertEqual(rows[0]["ZIP 来源"],"paper.zip")
                    self.assertEqual(call(url=url+".json")["document"]["source"]["detected"]["title"],"研究题名")
                finally:
                    http.shutdown()
                    thread.join(3)
