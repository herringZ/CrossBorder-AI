"""测试用 FakeRedis（契约级替身；真实 Redis = NOT VERIFIED）。

仅实现本项目用到的 Redis 命令与 Lua 脚本语义（不做通用 Redis 仿真）：
- 基本：get / set(nx,px,ex) / incr / incrby / decrby / expire / pexpire / ttl / exists / delete
- ZSET：zadd / zremrangebyscore / zcard / zrange
- Lua（按脚本内唯一标记分派）：``REA:sliding_window`` / ``REA:fixed_window`` /
  ``REA:quota_reserve`` / ``REA:quota_settle`` / ``REA:quota_rollback``

注意：这是**契约级**替身，用于验证后端调用的命令/语义与我们的 Lua 逻辑；
它不证明真实 Redis 的分布式原子性（真实多实例真跑 = NOT VERIFIED）。
"""
from __future__ import annotations

import threading


class FakeRedis:  # noqa: D401
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.zsets: dict[str, dict[str, float]] = {}
        self._ttls: dict[str, float] = {}
        self.lock = threading.RLock()

    # ---- 基本命令 ----
    def get(self, key):
        with self.lock:
            return self.data.get(key)

    def set(self, key, value, nx=False, px=None, ex=None):  # noqa: A003
        with self.lock:
            if nx and key in self.data:
                return None
            self.data[key] = str(value)
            return True

    def incr(self, key):
        return self.incrby(key, 1)

    def incrby(self, key, amount):
        with self.lock:
            current = int(self.data.get(key, 0) or 0)
            current += int(amount)
            self.data[key] = str(current)
            return current

    def decrby(self, key, amount):
        return self.incrby(key, -int(amount))

    def expire(self, key, secs):
        return True

    def pexpire(self, key, ms):
        return True

    def ttl(self, key):
        # 简化：只要键存在就返回一个正存活时长（不做过期推进）
        with self.lock:
            return 60 if key in self.data else -2

    def pttl(self, key):
        return self.ttl(key) * 1000

    def exists(self, key):
        with self.lock:
            return 1 if key in self.data else 0

    def delete(self, key):
        with self.lock:
            existed = key in self.data
            self.data.pop(key, None)
            return 1 if existed else 0

    # ---- ZSET ----
    def zadd(self, key, mapping):
        with self.lock:
            z = self.zsets.setdefault(key, {})
            for member, score in mapping.items():
                z[str(member)] = float(score)
            return len(mapping)

    def zremrangebyscore(self, key, min_score, max_score, *args):  # noqa: A002
        with self.lock:
            z = self.zsets.get(key, {})
            removed = [m for m, s in z.items() if float(min_score) <= s <= float(max_score)]
            for m in removed:
                del z[m]
            return len(removed)

    def zcard(self, key):
        with self.lock:
            return len(self.zsets.get(key, {}))

    def zrange(self, key, start, end, *args):
        with self.lock:
            items = sorted(self.zsets.get(key, {}).items(), key=lambda kv: kv[1])
            members = [m for m, _ in items]
            # 简化索引（支持 0,0）
            if end == -1:
                sel = members[start:]
            else:
                sel = members[start : end + 1]
            if args and str(args[0]).upper() == "WITHSCORES":
                out = []
                for m in sel:
                    out.append(m)
                    out.append(self.zsets[key][m])
                return out
            return sel

    # ---- Lua 分派 ----
    def eval(self, script, numkeys, *keys_and_args):
        keys = list(keys_and_args[: int(numkeys)])
        argv = list(keys_and_args[int(numkeys):])
        script = str(script)
        if "REA:sliding_window" in script:
            return self._lua_sliding(keys, argv)
        if "REA:fixed_window" in script:
            return self._lua_fixed(keys, argv)
        if "REA:quota_reserve" in script:
            return self._lua_quota_reserve(keys, argv)
        if "REA:quota_settle" in script:
            return self._lua_quota_settle(keys, argv)
        if "REA:quota_rollback" in script:
            return self._lua_quota_rollback(keys, argv)
        raise NotImplementedError(f"FakeRedis 不支持的脚本: {script[:40]!r}")

    def _lua_sliding(self, keys, argv):
        key = keys[0]
        now = int(argv[0])
        window = int(argv[1])
        limit = int(argv[2])
        member = str(argv[3])
        with self.lock:
            z = self.zsets.setdefault(key, {})
            for m, s in list(z.items()):
                if s <= now - window:
                    del z[m]
            count = len(z)
            allowed = 0
            if count < limit:
                z[member] = now
                count += 1
                allowed = 1
            oldest = int(min(z.values())) if z else now
            return [allowed, count, oldest]

    def _lua_fixed(self, keys, argv):
        key = keys[0]
        window = int(argv[0])
        with self.lock:
            current = self.incrby(key, 1)
            ttl = window if current == 1 else 60
            return [current, ttl]

    def _lua_quota_reserve(self, keys, argv):
        kd, km, kr = keys
        est = int(argv[0]); _ttl = int(argv[1]); dl = int(argv[2]); ml = int(argv[3])
        with self.lock:
            used_day = int(self.data.get(kd, 0) or 0)
            used_month = int(self.data.get(km, 0) or 0)
            if self.data.get(kr) is not None:
                return [2, used_day, used_month]
            if dl != -1 and used_day + est > dl:
                return [0, used_day, used_month]
            if ml != -1 and used_month + est > ml:
                return [0, used_day, used_month]
            self.data[kd] = str(used_day + est)
            self.data[km] = str(used_month + est)
            self.data[kr] = str(est)
            return [1, used_day + est, used_month + est]

    def _lua_quota_settle(self, keys, argv):
        kd, km, kr = keys
        actual = int(argv[0])
        with self.lock:
            resv = self.data.get(kr)
            if resv is None:
                return [0, 0]
            delta = actual - int(resv)
            self.data[kd] = str(int(self.data.get(kd, 0) or 0) + delta)
            self.data[km] = str(int(self.data.get(km, 0) or 0) + delta)
            del self.data[kr]
            return [1, delta]

    def _lua_quota_rollback(self, keys, argv):
        kd, km, kr = keys
        with self.lock:
            resv = self.data.get(kr)
            if resv is None:
                return [0, 0]
            est = int(resv)
            self.data[kd] = str(int(self.data.get(kd, 0) or 0) - est)
            self.data[km] = str(int(self.data.get(km, 0) or 0) - est)
            del self.data[kr]
            return [1, est]
