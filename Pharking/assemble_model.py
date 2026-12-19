"""Join the Pharking Release parts locally and install a checksum-pinned local runtime from a supplied ZIP."""
from pathlib import Path
from release_models import ADAPTER, BASES, PART, checksum
import argparse
import json
import hashlib
import zipfile
import shutil

RUNTIME = "llama-b13510-bin-win-vulkan-x64.zip"
DIGEST = "f288210368dac329a668946bad78b0254bdb6c24dcfc99fca26930bbb59a67b0"


def assemble(root, fmt, *, verify_only=False):
    expected = BASES[fmt]
    name = f"Qwen3.5-4B-{fmt}-head.gguf"
    data = json.loads((root/(fmt+".json")).read_text("utf8"))
    if (data["name"] != name or data["sha256"] != expected or
            data["adapter_sha256"] != ADAPTER or checksum(root/"Pharking-R5-F32.gguf") != ADAPTER):
        raise ValueError("模型清单或微调参数不匹配")
    if len(data["parts"]) != (4 if fmt=="Q8_0" else 7):
        raise ValueError("请下载全部分片")
    h = hashlib.sha256()
    target = root/name
    write = not verify_only and not target.exists()
    tmp = root/(name+".joining")
    out = tmp.open("wb") if write else None
    try:
        for i,part in enumerate(data["parts"],1):
            file = root/(name+f".part{i:02d}")
            if file.name!=part["file"] or file.stat().st_size!=part["bytes"] or not 0<part["bytes"]<=PART:
                raise ValueError("分片名或长度不符")
            digest=hashlib.sha256()
            with file.open("rb") as f:
                for b in iter(lambda:f.read(4194304),b""):
                    h.update(b)
                    digest.update(b)
                    if out:
                        out.write(b)
            if digest.hexdigest()!=part["sha256"]:
                raise ValueError("请重新下载 "+file.name)
            print("Verified",file.name,flush=True)
    finally:
        if out:
            out.close()
    if h.hexdigest()!=expected or (target.exists() and checksum(target)!=expected):
        raise ValueError("合并校验失败，请核对版本")
    if verify_only:
        return
    if write:
        tmp.replace(target)
    receipt = "verified.json" if fmt=="Q8_0" else "verified-bf16.json"
    (root/receipt).write_text(json.dumps(dict(local_base=expected,local_adapter=ADAPTER)),encoding="utf8")
    if checksum(root/RUNTIME)!=DIGEST:
        raise ValueError("请从 llama.cpp 的 b13510 发布页获取原版 Windows Vulkan x64 压缩包")
    runtime = root/"llama-vulkan"
    runtime.mkdir(exist_ok=True)
    with zipfile.ZipFile(root/RUNTIME) as archive:
        for member in archive.infolist():
            if Path(member.filename).name == member.filename and (
                    member.filename.endswith(".dll") or member.filename=="llama-server.exe"):
                with archive.open(member) as inp,(runtime/member.filename).open("wb") as dst:
                    shutil.copyfileobj(inp,dst)
    if not (runtime/"llama-server.exe").is_file():
        raise ValueError("运行库不完整")
    print("完成。请双击 "+("start-bf16-api.cmd" if fmt=="BF16" else "start-model-api.cmd"))


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("format",choices=BASES)
    parser.add_argument("--root",type=Path,default=Path(__file__).resolve().parent)
    parser.add_argument("--verify-only",action="store_true")
    args=parser.parse_args()
    assemble(args.root,args.format,verify_only=args.verify_only)
