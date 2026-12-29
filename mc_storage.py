"""World paths, archive integrity and instance metadata shared by the launcher."""
import json
import re
import shutil
import zipfile
from pathlib import Path


def number(value, default, low, high):
    try:
        n = int(value)
        if low <= n <= high:
            return n
    except (TypeError, ValueError, OverflowError):
        pass
    return default


def properties(folder):
    import mc_quick_server as core
    path = folder / "server.properties"
    if not path.exists():
        return {}
    values = {}
    for line in core._read_props_text(path).splitlines():
        match = re.match(r"^\s*([^#!:=\s]+)(?:\s*[:=]\s*|\s+)(.*)$", line)
        if match:
            values[match[1]] = core._decode_properties_unicode(match[2].strip())
    return values


def world_path(folder):
    name = properties(folder).get("level-name", "world")
    path = folder / name
    if (not name or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.endswith((" ", "."))
            or name.lower() in {"backups", "logs", "libraries", "versions", "config", "mods"}
            or name.startswith(".") or path.is_reserved() or path.is_symlink()
            or path.is_junction() or path.resolve().parent != folder.resolve()):
        raise ValueError("世界目录无效，请检查 level-name，需使用实例内独立的世界文件夹")
    return path


def jar_version(jar):
    try:
        with zipfile.ZipFile(jar) as z:
            if z.getinfo("version.json").file_size < 1024 * 1024:
                data = json.loads(z.read("version.json"))
                return str(data.get("id") or data.get("name") or "")
    except (OSError, ValueError, KeyError, AttributeError, zipfile.BadZipFile, RuntimeError):
        pass
    return ""


def normalize(folder, raw):
    meta = dict(raw or {})
    props = properties(folder)
    jar = folder / "server.jar"
    meta.update(folder=folder.name, path=folder, name=str(meta.get("name") or folder.name))
    if not isinstance(meta.get("version"), str) or not meta["version"]:
        meta["version"] = jar_version(jar) if jar.is_file() else ""
    if jar.is_file() and "custom_core" not in meta and not meta.get("verified_server"):
        meta["custom_core"] = True
    port = number(props.get("server-port"), 25565, 1, 65535)
    meta["port"] = number(meta.get("port"), port, 1, 65535)
    if not isinstance(meta.get("offline_mode"), bool):
        meta["offline_mode"] = props.get("online-mode", "true").lower() == "false"
    for key, default, lo, hi in (("mem_gb", 4, 1, 64), ("auto_backup_mins", 0, 0, 1440),
                                  ("backup_keep_count", 5, 1, 50)):
        meta[key] = number(meta.get(key), default, lo, hi)
    for key in ("props", "gamerules", "verified_server"):
        if key in meta and not isinstance(meta[key], dict):
            meta.pop(key)
    return meta


def archive(world, target, progress=None):
    import mc_quick_server as core
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.parent.is_symlink() or target.parent.is_junction():
        raise ValueError("备份目录不能是链接")
    files = []
    def fail(exc):
        raise exc
    for root, dirs, names in world.walk(on_error=fail):
        for name in dirs + names:
            f = root / name
            if f.is_symlink() or f.is_junction():
                raise ValueError("世界内包含链接，请先检查 " + name)
        files.extend(root / name for name in names if name.lower() != "session.lock")
    total = sum(f.stat().st_size for f in files)
    core.check_space(target.parent, total)
    partial = target.with_suffix(".part")
    done = 0
    try:
        with zipfile.ZipFile(partial, "x", zipfile.ZIP_DEFLATED) as out:
            for i, f in enumerate(files, 1):
                out.write(f, Path("world") / f.relative_to(world))
                done += f.stat().st_size
                if progress:
                    progress(i, len(files), done, total)
        with zipfile.ZipFile(partial) as check:
            if check.testzip() or "world/level.dat" not in check.namelist():
                raise ValueError("世界备份校验失败")
        partial.rename(target)
    finally:
        partial.unlink(missing_ok=True)


def replace_core(source, destination):
    previous = None
    if destination.exists() and source.resolve() != destination.resolve():
        import uuid
        backups = destination.parent / "backups" / "cores"
        backups.mkdir(parents=True, exist_ok=True)
        previous = backups / (uuid.uuid4().hex + ".jar")
        shutil.copy2(destination, previous)
    source.replace(destination)
    return previous
