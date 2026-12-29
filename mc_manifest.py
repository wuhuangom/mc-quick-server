"""Manifest fetching and local fallback for the WebView launcher."""
import json
import concurrent.futures
import mc_quick_server as core


def entries(data):
    versions = data.get("versions") if isinstance(data, dict) else None
    if not isinstance(versions, list):
        return []
    return [v for v in versions if isinstance(v, dict) and isinstance(v.get("id"), str)
            and v["id"] and isinstance(v.get("url"), str) and v["url"].startswith("https://")]


def cache_file(mode):
    suffix = mode if mode in ("official", "mirror") else "auto"
    return core.user_config_path().with_name("manifest-" + suffix + ".json")


def cached(mode):
    try:
        return entries(json.loads(cache_file(mode).read_text(encoding="utf8")))
    except (ValueError, OSError):
        return []


def fetch(mode, sources):
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(sources))
    try:
        futures = {pool.submit(core.http_get_json, url, timeout=10): name for url, name in sources}
        for future in concurrent.futures.as_completed(futures):
            try:
                versions = entries(future.result())
            except Exception:
                continue
            if versions:
                try:
                    core.atomic_text(cache_file(mode), json.dumps(dict(versions=versions)))
                except OSError:
                    pass
                return versions, futures[future]
        raise RuntimeError("在线版本列表不可用，已保留缓存，可继续使用本地存档")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
