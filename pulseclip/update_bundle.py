"""Integrity-checked local release staging. No remote auto-execution.
Manifest checks integrity only, NOT publisher authenticity."""
from __future__ import annotations
import hashlib,json,re,stat,zipfile,tempfile,shutil
from pathlib import Path,PurePosixPath

NAME="release_manifest.json"
MAX_SIZE=1024*1024*1024
SOURCE_SIZE=80*1024*1024
MAX_FILES=18000
def version(value):
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}",value):raise ValueError("Неверная версия")
    return tuple(map(int,value.split(".")))

def inspect(path,current):
    with zipfile.ZipFile(path) as z:
        info=z.infolist()
        if len(info)>MAX_FILES or sum(x.file_size for x in info)>MAX_SIZE:raise ValueError("Архив слишком большой")
        names={}
        for i in info:
            if i.is_dir():continue
            n=i.filename;p=PurePosixPath(n)
            if (not n.startswith("PulseClipAI/") or "\\" in n or ":" in n or
               any(x in (".","..","") or x.endswith((".", " ")) or x.split(".")[0].upper() in {"CON","PRN","AUX","NUL",*(f"COM{j}" for j in range(1,10)),*(f"LPT{j}" for j in range(1,10))} for x in n.split("/"))
               or stat.S_ISLNK(i.external_attr>>16) or n.casefold() in names):
                raise ValueError("Небезопасный путь в архиве")
            names[n.casefold()]=n
        manifest_name="PulseClipAI/"+NAME
        if manifest_name.casefold() not in names:raise ValueError("Нет манифеста обновления; используйте обычную установку")
        if z.getinfo(manifest_name).file_size>4*1024*1024:raise ValueError("Манифест слишком большой")
        m=json.loads(z.read(manifest_name))
        if m.get("product")!="PulseClip AI" or version(m.get("version"))<=version(current):raise ValueError("Это не более новая версия PulseClip AI")
        files=m.get("files")
        if not isinstance(files,dict) or set("PulseClipAI/"+k for k in files)!=set(names.values())-{manifest_name}:raise ValueError("Состав архива не совпадает с манифестом")
        kind=m.get("kind","source")
        common=("Install_or_Update.bat","installer/setup_worker.ps1","installer/setup_gui.ps1")
        if kind=="source":
            required=("Install_or_Update.bat","pulseclip/__init__.py","installer/setup_worker.ps1")
            if sum(x.file_size for x in info)>SOURCE_SIZE:raise ValueError("Исходный архив слишком большой")
        elif kind=="windows-x64":
            required=common+("app/PulseClipAI.exe","app/PulseClipWorker.exe","app/release_channel.json")
        else:raise ValueError("Неизвестный тип обновления")
        if not all(k in files for k in required):raise ValueError("Отсутствуют файлы установщика")
        for h in files.values():
            if not isinstance(h,str) or not re.fullmatch("[0-9a-f]{64}",h):raise ValueError("Некорректная контрольная сумма")
        return m

def stage(path,current,root,stop=None,progress=lambda p,s:None):
    from . import core
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    m=inspect(path,current)
    with zipfile.ZipFile(path) as z:
        required=sum(x.file_size for x in z.infolist())
    if shutil.disk_usage(root).free<required+64*1024*1024:raise ValueError("Недостаточно места для распаковки обновления")
    folder=Path(tempfile.mkdtemp(prefix="pulseclip_update_",dir=root))
    try:
        with zipfile.ZipFile(path) as z:
            for i,(name,expected) in enumerate(sorted(m["files"].items())):
                core.check_cancel(stop)
                dest=folder/name;dest.parent.mkdir(parents=True,exist_ok=True)
                h=hashlib.sha256()
                with z.open("PulseClipAI/"+name) as source,dest.open("xb") as out:
                    while True:
                        core.check_cancel(stop);block=source.read(1024*1024)
                        if not block:break
                        h.update(block);out.write(block)
                if h.hexdigest()!=expected:raise ValueError("Контрольная сумма не совпадает: "+name)
                progress((i+1)/len(m["files"]),"Проверка локального обновления")
        return {"version":m["version"],"kind":m.get("kind","source"),"installer":str(folder/"Install_or_Update.bat")}
    except BaseException:
        shutil.rmtree(folder,ignore_errors=True);raise

def discover(folder,current):
    results=[]
    for p in Path(folder).glob("PulseClipAI_v*_Windows.zip"):
        try:
            m=inspect(p,current);results.append((version(m["version"]),str(p),m["version"]))
        except (OSError,ValueError,TypeError,KeyError,zipfile.BadZipFile):continue
    return max(results,default=None)

# Optional HTTPS release channel. No default endpoint is shipped: the developer
# needs to host a trusted feed and ZIP. Same-origin redirects are permitted;
# HTTPS verifies transport, SHA256 verifies exact artifact, not publisher identity.
def https_url(url):
    from urllib.parse import urlsplit
    p=urlsplit(url)
    if p.scheme!="https" or not p.hostname or p.username or p.password or p.fragment:
        raise ValueError("Нужен доверенный HTTPS URL без логина, пароля и фрагмента")
    if len(url)>2048:raise ValueError("URL слишком длинный")
    return p

def origin(url):
    p=https_url(url);return p.hostname.lower(),p.port or 443

def github_release_repo(url):
    p=https_url(url)
    if origin(url)!=("github.com",443):return None
    match=re.fullmatch(r"/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)/releases/(?:latest/download|download/[^/]+)/[A-Za-z0-9_.-]+",p.path)
    if not match or p.query:return None
    return tuple(x.casefold() for x in match.groups())
def valid_redirect(url,origin_url):
    repo=github_release_repo(origin_url)
    if repo:
        # GitHub release downloads can redirect from latest to a versioned
        # path, then to a signed asset URL on GitHub's dedicated CDN.
        if origin(url)==("github.com",443):return github_release_repo(url)==repo
        return origin(url) in {("release-assets.githubusercontent.com",443),("objects.githubusercontent.com",443)}
    return origin(url)==origin(origin_url)

def _open(url,origin_url):
    import urllib.request
    class SameOrigin(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,req,fp,code,msg,headers,newurl):
            if not valid_redirect(newurl,origin_url):raise ValueError("Переход на недоверенный сервер обновлений запрещён")
            return super().redirect_request(req,fp,code,msg,headers,newurl)
    if origin(url)!=origin(origin_url):raise ValueError("Архив должен находиться на том же HTTPS сервере")
    return urllib.request.build_opener(SameOrigin()).open(urllib.request.Request(url,headers={"User-Agent":"PulseClipAI-Update/1","Accept-Encoding":"identity"}),timeout=15)

def remote_check(feed,current,opener=_open):
    from urllib.parse import urljoin
    https_url(feed)
    with opener(feed,feed) as response:
        raw=response.read(65537)
    if len(raw)>65536:raise ValueError("Слишком большой манифест канала")
    data=json.loads(raw)
    if data.get("product")!="PulseClip AI":raise ValueError("Неизвестный продукт")
    if version(data.get("version"))<=version(current):return None
    url=urljoin(feed,data["archive"])
    if origin(url)!=origin(feed) or (github_release_repo(feed) and github_release_repo(url)!=github_release_repo(feed)):raise ValueError("Архив должен находиться в том же канале обновлений")
    size=data.get("size");digest=data.get("sha256")
    if type(size) is not int or not 1<=size<=(MAX_SIZE if data.get("kind")=="windows-x64" else SOURCE_SIZE) or not isinstance(digest,str) or not re.fullmatch("[0-9a-f]{64}",digest):
        raise ValueError("Неверные размер/контрольная сумма канала")
    return {"version":data["version"],"url":url,"size":size,"sha256":digest,"feed":feed,"kind":data.get("kind","source")}

def remote_stage(feed,current,root,stop=None,progress=lambda p,s:None,opener=_open):
    from . import core
    data=remote_check(feed,current,opener)
    if data is None:raise ValueError("Новых версий нет")
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(root).free<data["size"]+64*1024*1024:raise ValueError("Недостаточно места для загрузки обновления")
    with tempfile.TemporaryDirectory(dir=root,prefix="download_") as folder:
        dest=Path(folder)/"release.zip";h=hashlib.sha256();n=0
        with opener(data["url"],feed) as response,dest.open("wb") as out:
            while True:
                core.check_cancel(stop)
                raw=response.read(256*1024)
                if not raw:break
                n+=len(raw)
                if n>data["size"]:raise ValueError("Размер архива превышает заявленный")
                out.write(raw);h.update(raw);progress(.65*n/data["size"],"Загрузка обновления")
        if n!=data["size"] or h.hexdigest()!=data["sha256"]:raise ValueError("Контрольная сумма загруженного архива не совпадает")
        manifest=inspect(dest,current)
        if manifest["version"]!=data["version"] or manifest.get("kind","source")!=data["kind"]:raise ValueError("Версия или тип архива отличается от канала")
        return stage(dest,current,root,stop,lambda p,s:progress(.65+.35*p,s))

def installed_channel():
    """Only build-time generated channel in the installed application directory."""
    import sys
    p=Path(sys.executable).parent/"release_channel.json"
    if not getattr(sys,"frozen",False):return ""
    try:
        data=json.loads(p.read_text(encoding="utf-8-sig"))
        url=data["feed"]
        if data.get("product")=="PulseClip AI" and github_release_repo(url) and url.endswith("/releases/latest/download/release_feed.json"):return url
    except (OSError,ValueError,TypeError,KeyError):pass
    return ""
