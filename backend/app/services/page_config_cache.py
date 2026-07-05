import json
from typing import Optional
from app.core.redis_client import get_redis

def get_cached_modules(page_key: str, include_inactive: bool) -> Optional[dict]:
    try:
        redis = get_redis()
        if not redis:
            return None
        key = f"page_config:modules:{page_key}:{include_inactive}"
        val = redis.get(key)
        if val:
            return json.loads(val)
    except Exception:
        pass
    return None

def set_cached_modules(page_key: str, include_inactive: bool, data: dict) -> None:
    try:
        redis = get_redis()
        if not redis:
            return
        key = f"page_config:modules:{page_key}:{include_inactive}"
        redis.set(key, json.dumps(data), ex=3600)
    except Exception:
        pass

def invalidate_modules_cache(page_key: str) -> None:
    try:
        redis = get_redis()
        if not redis:
            return
        redis.delete(f"page_config:modules:{page_key}:True")
        redis.delete(f"page_config:modules:{page_key}:False")
    except Exception:
        pass

def get_cached_states(page_key: str, user_id: str) -> Optional[dict]:
    try:
        redis = get_redis()
        if not redis:
            return None
        key = f"page_config:states:{page_key}:{user_id}"
        val = redis.get(key)
        if val:
            return json.loads(val)
    except Exception:
        pass
    return None

def set_cached_states(page_key: str, user_id: str, data: dict) -> None:
    try:
        redis = get_redis()
        if not redis:
            return
        key = f"page_config:states:{page_key}:{user_id}"
        redis.set(key, json.dumps(data), ex=3600)
    except Exception:
        pass

def invalidate_states_cache(page_key: str, user_id: str) -> None:
    try:
        redis = get_redis()
        if not redis:
            return
        redis.delete(f"page_config:states:{page_key}:{user_id}")
    except Exception:
        pass
