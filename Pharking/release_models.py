"""Local staging only. No remote release, credentials, logs or sample text."""
from pathlib import Path
import argparse
import hashlib
import json
import shutil

PART = 1536*1024*1024
BLOCK = 4*1024*1024
BASES = {"Q8_0": "fc7919651684c702f093d86229e2108a636a463b8b234d353328020a0528f57e",
         "BF16": "af6de15631649dc13c7ce021b0d464bbb8f8ca8fbe258a2082598061b130912a"}
ADAPTER = "a17678d9a4b357ed79cb15f531fb808005c05d4cc451e7f51bd4b5f721f04b79"


def checksum(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def stage(source, out):
    out.mkdir(parents=True, exist_ok=True)
    lora = source/"Pharking-R5-F32.gguf"
    if checksum(lora) != ADAPTER:
        raise ValueError("Unexpected adapter")
    shutil.copyfile(lora,out/lora.name)
    if checksum(out/lora.name) != ADAPTER:
        raise ValueError("Copy error")
    for fmt,expected in BASES.items():
        model = source/f"Qwen3.5-4B-{fmt}-head.gguf"
        h, pieces = hashlib.sha256(), []
        with model.open("rb") as original:
            for i in range((model.stat().st_size+PART-1)//PART):
                name = model.name+f".part{i+1:02d}"
                piece = hashlib.sha256()
                temp = out/(name+".writing")
                with temp.open("wb") as f:
                    for _ in range(PART//BLOCK):
                        b = original.read(BLOCK)
                        if not b:
                            break
                        f.write(b)
                        h.update(b)
                        piece.update(b)
                if checksum(temp) != piece.hexdigest():
                    raise ValueError("Staged bytes differ")
                temp.replace(out/name)
                pieces.append(dict(file=name,bytes=(out/name).stat().st_size,sha256=piece.hexdigest()))
                print("Verified",name,flush=True)
        if h.hexdigest()!=expected:
            raise ValueError("Unexpected base model")
        manifest = dict(name=model.name,sha256=expected,adapter=lora.name,adapter_sha256=ADAPTER,parts=pieces)
        (out/f"{fmt}.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf8")
        print("Complete",fmt,flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("destination",type=Path)
    args=parser.parse_args()
    stage(args.source,args.destination)
