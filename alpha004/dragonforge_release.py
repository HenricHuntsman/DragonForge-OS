"""Small, strict data-only signed release format for DragonForge Alpha004."""
import hashlib, json, os, re, stat, subprocess, tempfile, zipfile
from pathlib import Path

FORMAT="dragonforge-alpha004-release-v1"
FILES=("release.json","release-notes.txt")
ENTRIES={"manifest.json","manifest.sig",*FILES}
LIMIT=128*1024

def require(ok,msg):
    if not ok: raise ValueError(msg)

def canonical(obj):
    return (json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=True)+"\n").encode()

def digest(data): return hashlib.sha256(data).hexdigest()

def release_data(revision, notes):
    require(type(revision) is int and 0<=revision<=999999,"Invalid revision")
    require(isinstance(notes,str) and 0<len(notes.encode())<=32768,"Invalid notes")
    return {"release.json":canonical({"project":"DragonForge OS","series":"Alpha004","revision":revision,"version":f"Alpha004.{revision}","update_channel":"local-signed"}),
            "release-notes.txt":(notes.rstrip()+"\n").encode()}

def key_init(folder):
    folder=Path(folder)
    folder.mkdir(mode=0o700,parents=True,exist_ok=False)
    secret=folder/"private.pem"; public=folder/"public.pem"
    subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",str(secret)],check=True,stdout=subprocess.DEVNULL)
    secret.chmod(0o600)
    subprocess.run(["openssl","pkey","-in",str(secret),"-pubout","-out",str(public)],check=True,stdout=subprocess.DEVNULL)
    public.chmod(0o644)
    return digest(public.read_bytes())

def signing(public, expected):
    require(public.is_file() and not public.is_symlink() and digest(public.read_bytes())==expected,"Trusted public key changed")

def create_bundle(output, private, public, expected, before, after, notes):
    signing(public,expected)
    require(type(before) is int and type(after) is int and after==before+1,"Release must be next revision")
    require(private.is_file() and not private.is_symlink() and stat.S_IMODE(private.stat().st_mode)==0o600,"Private signing key missing or not private (0600)")
    payload=release_data(after,notes)
    manifest=canonical({"format":FORMAT,"from":before,"to":after,"files":{k:{"bytes":len(v),"sha256":digest(v)} for k,v in payload.items()}})
    with tempfile.TemporaryDirectory() as t:
        tmp=Path(t); (tmp/"manifest").write_bytes(manifest)
        subprocess.run(["openssl","pkeyutl","-sign","-rawin","-inkey",str(private),"-in",str(tmp/"manifest"),"-out",str(tmp/"sig")],check=True)
        signature=(tmp/"sig").read_bytes()
        verify_signature(public,manifest,signature)
    with zipfile.ZipFile(output,"x",zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json",manifest); z.writestr("manifest.sig",signature)
        for name, data in payload.items(): z.writestr(name,data)
    return verify_bundle(output,public,expected,before)

def verify_signature(public,manifest,signature):
    require(len(signature)==64,"Expected Ed25519 signature")
    with tempfile.TemporaryDirectory() as t:
        tmp=Path(t); (tmp/"manifest").write_bytes(manifest); (tmp/"sig").write_bytes(signature)
        r=subprocess.run(["openssl","pkeyutl","-verify","-rawin","-pubin","-inkey",str(public),"-in",str(tmp/"manifest"),"-sigfile",str(tmp/"sig")],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        require(r.returncode==0,"Invalid release signature")

def verify_bundle(path,public,expected,revision):
    signing(public,expected)
    require(Path(path).is_file() and Path(path).stat().st_size<=LIMIT*2,"Release missing or oversized")
    with zipfile.ZipFile(path,"r") as z:
        info=z.infolist()
        require(len(info)==len(ENTRIES) and {x.filename for x in info}==ENTRIES,"Unexpected, duplicate or missing archive entry")
        for x in info:
            mode=x.external_attr>>16
            require(not x.is_dir() and not stat.S_ISLNK(mode) and 0<x.file_size<=LIMIT,"Invalid archive member")
        manifest=z.read("manifest.json")
        verify_signature(public,manifest,z.read("manifest.sig"))
        obj=json.loads(manifest)
        require(isinstance(obj,dict) and set(obj)=={"format","from","to","files"} and obj["format"]==FORMAT,"Wrong release format")
        require(type(obj["from"]) is int and type(obj["to"]) is int and obj["from"]==revision and obj["to"]==revision+1 and obj["to"]<=999999,"Wrong release sequence or already installed")
        require(isinstance(obj["files"],dict) and set(obj["files"])==set(FILES),"Unexpected payload")
        data={}
        for name in FILES:
            content=z.read(name); meta=obj["files"][name]
            require(isinstance(meta,dict) and set(meta)=={"bytes","sha256"} and type(meta["bytes"]) is int and meta["bytes"]==len(content) and meta["sha256"]==digest(content),"Payload hash mismatch: "+name)
            data[name]=content
        require(data["release.json"]==release_data(obj["to"],"placeholder")["release.json"],"Inconsistent release identity")
        notes=data["release-notes.txt"].decode("utf-8")
        require(0<len(notes.encode())<=32769 and "\x00" not in notes,"Invalid release notes")
        return obj,data
