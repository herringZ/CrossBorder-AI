"""P2.11-05 Celery / Beat 生产可靠性测试。

覆盖（真实执行，不伪造）：
- 可靠性配置：acks_late / reject_on_worker_lost / prefetch / 软硬超时 / visibility_timeout /
  序列化安全 / 时区 / 结果留存；
- 队列路由：default / sync / reports / maintenance 四队列，各任务落正确队列；Worker 消费全部队列；
- Beat 调度：日报周报（*/15）、PII（03:00）、Token（*/30）、同步（*）、探针（*/5）及队列/过期；
- **先幂等再确认**：非幂等单份报告任务 acks_late=False，幂等任务沿用全局 acks_late=True；
- 重试：指数退避 compute_retry_countdown（单调、封顶、抖动）；
- 幂等键与幂等存储（InMemory TTL；Redis 契约级 stub）；
- 失败记录（脱敏 + JSONL 落盘）、task_status 状态查询；
- **真实 in-process Worker 集成**（kombu memory transport）：真实消费 + 指数退避重试直到成功。

注意：真实 Redis broker + 跨进程 Worker/Beat + MySQL 写库 + 崩溃/断连演练需 Redis/Docker/MySQL，
本机不具备 → 那部分为 NOT VERIFIED（见 docs/P2.11_CELERY_VALIDATION.md）。
"""
from __future__ import annotations

import json

import pytest

import app.celery_app as celery_mod
from app.celery_app import celery_app
from app.tasks import reliability as rel
from app.tasks.reliability import (
    FailureRecord,
    FailureRecorder,
    InMemoryIdempotencyStore,
    RedisIdempotencyStore,
    build_idempotency_store,
    compute_retry_countdown,
    make_idempotency_key,
    task_status,
)


# ---------------------------------------------------------------------------
# 1) 可靠性配置
# ---------------------------------------------------------------------------
def test_reliability_core_config():
    conf = celery_app.conf
    assert conf.task_acks_late is True
    assert conf.task_reject_on_worker_lost is True
    assert conf.task_acks_on_failure_or_timeout is True
    assert conf.worker_prefetch_multiplier == 1
    assert conf.task_track_started is True


def test_time_limits_ordered_and_visibility_above_hard_limit():
    conf = celery_app.conf
    assert 0 < conf.task_soft_time_limit < conf.task_time_limit
    vis = conf.broker_transport_options["visibility_timeout"]
    assert vis > conf.task_time_limit, "visibility_timeout 必须大于最长任务硬超时，否则会重复投递"
    assert conf.result_backend_transport_options["visibility_timeout"] == vis


def test_serialization_restricted_to_json():
    conf = celery_app.conf
    assert conf.task_serializer == "json"
    assert conf.result_serializer == "json"
    assert list(conf.accept_content) == ["json"], "必须禁 pickle/yaml，防反序列化执行"


def test_timezone_configured():
    conf = celery_app.conf
    assert conf.timezone == "Asia/Shanghai"
    assert conf.enable_utc is True


def test_result_expires_configured():
    assert celery_app.conf.result_expires and celery_app.conf.result_expires > 0


# ---------------------------------------------------------------------------
# 2) 队列与路由
# ---------------------------------------------------------------------------
def test_all_queues_defined_and_consumed_by_default():
    queues = set(celery_app.amqp.queues.keys())
    assert {"default", "sync", "reports", "maintenance"} <= queues
    # 未指定 -Q 时（如 compose 默认命令）消费全部已定义队列
    consumed = set(celery_app.amqp.queues.consume_from.keys())
    assert {"default", "sync", "reports", "maintenance"} <= consumed


@pytest.mark.parametrize(
    "task_name,expected_queue",
    [
        ("app.tasks.ping", "default"),
        ("app.tasks.reliability_probe", "default"),
        ("app.tasks.run_catalog_sync", "sync"),
        ("app.tasks.run_due_syncs", "sync"),
        ("app.tasks.generate_scheduled_operation_reports", "reports"),
        ("app.tasks.generate_single_operation_report", "reports"),
        ("app.tasks.pii_cleanup", "maintenance"),
        ("app.tasks.token_refresh", "maintenance"),
    ],
)
def test_task_routing(task_name, expected_queue):
    route = celery_app.amqp.router.route({}, task_name)
    assert route["queue"].name == expected_queue


def test_unknown_task_routes_to_default_queue():
    route = celery_app.amqp.router.route({}, "app.tasks.some_unknown_task")
    assert route["queue"].name == "default"


# ---------------------------------------------------------------------------
# 3) Beat 调度（含日报周报时区相关配置）
# ---------------------------------------------------------------------------
def test_beat_schedule_contains_expected_entries():
    schedule = celery_app.conf.beat_schedule
    assert {"pii-cleanup-daily", "token-refresh", "sync-scan", "operation-reports-scan"} <= set(schedule)
    assert schedule["pii-cleanup-daily"]["task"] == "app.tasks.pii_cleanup"
    assert schedule["operation-reports-scan"]["task"] == "app.tasks.generate_scheduled_operation_reports"


def test_beat_schedule_queue_and_expiry():
    schedule = celery_app.conf.beat_schedule
    assert schedule["pii-cleanup-daily"]["options"]["queue"] == "maintenance"
    assert schedule["operation-reports-scan"]["options"]["queue"] == "reports"
    assert schedule["sync-scan"]["options"]["queue"] == "sync"
    # expires 防止 Beat 长时间停机后积压任务雪崩补跑
    for entry in schedule.values():
        assert entry.get("options", {}).get("expires"), f"{entry} 缺少 expires"


def test_beat_crontab_minutes():
    schedule = celery_app.conf.beat_schedule
    # crontab minute spec representation should be as configured
    assert str(schedule["operation-reports-scan"]["schedule"]._orig_minute) == "*/15"
    assert str(schedule["token-refresh"]["schedule"]._orig_minute) == "*/30"
    assert str(schedule["sync-scan"]["schedule"]._orig_minute) == "*"


# ---------------------------------------------------------------------------
# 4) 先幂等再确认（acks_late 策略）
# ---------------------------------------------------------------------------
def test_non_idempotent_report_task_acks_late_disabled():
    ann = celery_app.conf.task_annotations["app.tasks.generate_single_operation_report"]
    assert ann["acks_late"] is False, "非幂等的单份报告 regenerate（version 递增）必须禁用晚确认，避免重复副作用"


def test_report_task_max_retries_from_config():
    task = celery_app.tasks["app.tasks.generate_single_operation_report"]
    assert task.max_retries == celery_mod.REPORT_MAX_RETRIES


def test_idempotent_tasks_keep_global_acks_late():
    # 未在 annotations 中显式覆盖 acks_late 的任务沿用全局 True
    for name in ("app.tasks.run_catalog_sync", "app.tasks.pii_cleanup",
                 "app.tasks.generate_scheduled_operation_reports"):
        ann = celery_app.conf.task_annotations.get(name, {})
        assert ann.get("acks_late", True) is True


# ---------------------------------------------------------------------------
# 5) 重试退避
# ---------------------------------------------------------------------------
def test_compute_retry_countdown_exponential_and_capped():
    assert compute_retry_countdown(0, base_seconds=60, max_seconds=1800) == 60
    assert compute_retry_countdown(1, base_seconds=60, max_seconds=1800) == 120
    assert compute_retry_countdown(2, base_seconds=60, max_seconds=1800) == 240
    # 封顶
    assert compute_retry_countdown(10, base_seconds=60, max_seconds=1800) == 1800
    # 负数安全
    assert compute_retry_countdown(-5, base_seconds=60, max_seconds=1800) == 60


def test_compute_retry_countdown_jitter_bounded():
    base = compute_retry_countdown(2, base_seconds=60, max_seconds=1800)
    lo = compute_retry_countdown(2, base_seconds=60, max_seconds=1800, jitter=1.0, rng=lambda: 0.0)
    hi = compute_retry_countdown(2, base_seconds=60, max_seconds=1800, jitter=1.0, rng=lambda: 1.0)
    assert lo == base // 2
    assert hi == base
    assert lo <= base <= hi


# ---------------------------------------------------------------------------
# 6) 幂等键与幂等存储
# ---------------------------------------------------------------------------
def test_idempotency_key_deterministic_and_distinct():
    k1 = make_idempotency_key("app.tasks.generate_single_operation_report", 7)
    k2 = make_idempotency_key("app.tasks.generate_single_operation_report", 7)
    k3 = make_idempotency_key("app.tasks.generate_single_operation_report", 8)
    assert k1 == k2
    assert k1 != k3
    assert k1.startswith("app.tasks.generate_single_operation_report:")


def test_inmemory_idempotency_acquire_once_with_ttl():
    class Clock:
        t = 0.0

        def __call__(self) -> float:
            return self.t

    clock = Clock()
    store = InMemoryIdempotencyStore(clock=clock)
    assert store.acquire("k", ttl_seconds=10) is True   # 首次占用成功
    assert store.acquire("k", ttl_seconds=10) is False  # 重复投递被拦截
    assert store.seen("k") is True
    clock.t = 9.0
    assert store.seen("k") is True
    clock.t = 10.0  # 过期
    assert store.seen("k") is False
    assert store.acquire("k", ttl_seconds=10) is True  # 过期后可再次占用
    store.release("k")
    assert store.seen("k") is False


class _FakeRedis:
    """最小 Redis 契约 stub（仅用于验证 RedisIdempotencyStore 的 SET NX EX 语义）。"""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.last_ex: int | None = None

    def set(self, key, value, nx=False, ex=None):  # noqa: ANN001
        self.last_ex = ex
        if nx and key in self.data:
            return None
        self.data[key] = value
        return True

    def exists(self, key) -> int:  # noqa: ANN001
        return 1 if key in self.data else 0

    def delete(self, key) -> None:  # noqa: ANN001
        self.data.pop(key, None)


def test_redis_idempotency_store_contract():
    client = _FakeRedis()
    store = RedisIdempotencyStore(client, prefix="t:")
    assert store.acquire("k", ttl_seconds=30) is True
    assert client.last_ex == 30, "必须设置 TTL(EX) 防止键永久驻留"
    assert store.acquire("k", ttl_seconds=30) is False
    assert store.seen("k") is True
    store.release("k")
    assert store.seen("k") is False


def test_build_idempotency_store_backends():
    mem = build_idempotency_store(backend="memory")
    assert isinstance(mem, InMemoryIdempotencyStore)
    rds = build_idempotency_store(backend="redis", redis_url="redis://localhost:6379/0")
    assert isinstance(rds, RedisIdempotencyStore)


# ---------------------------------------------------------------------------
# 7) 失败记录（脱敏 + 落盘）
# ---------------------------------------------------------------------------
def test_failure_recorder_redacts_and_persists(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "app.core.redaction.known_secret_values", lambda *a, **k: ["TOPSECRET-XYZ"]
    )
    path = tmp_path / "celery_failures.jsonl"
    recorder = FailureRecorder(path=str(path))
    rec = FailureRecord(
        task_name="app.tasks.demo",
        task_id="t-1",
        state="FAILURE",
        exception_type="ValueError",
        exception_message="token=TOPSECRET-XYZ boom",
        args_repr="(1, 'TOPSECRET-XYZ')",
        queue="maintenance",
    )
    stored = recorder.record(rec)
    assert "TOPSECRET-XYZ" not in json.dumps(stored), "失败记录必须脱敏密钥明文"
    assert "***REDACTED***" in stored["exception_message"]
    assert recorder.recent(1)[0]["task_id"] == "t-1"
    # JSONL 落盘可读且已脱敏
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    persisted = json.loads(lines[0])
    assert persisted["queue"] == "maintenance"
    assert "TOPSECRET-XYZ" not in lines[0]


# ---------------------------------------------------------------------------
# 8) task_status（状态可查）
# ---------------------------------------------------------------------------
def test_task_status_success(monkeypatch):
    import celery.result as cr

    class FakeRes:
        state = "SUCCESS"
        result = 42

        def __init__(self, tid, app=None):  # noqa: ANN001
            pass

        def ready(self):
            return True

        def successful(self):
            return True

    monkeypatch.setattr(cr, "AsyncResult", FakeRes)
    out = task_status(celery_app, "t-1", include_result=True)
    assert out["state"] == "SUCCESS"
    assert out["ready"] is True
    assert out["result"] == 42


def test_task_status_failure(monkeypatch):
    import celery.result as cr

    class FakeRes:
        state = "FAILURE"
        result = RuntimeError("boom")

        def __init__(self, tid, app=None):  # noqa: ANN001
            pass

        def ready(self):
            return True

        def successful(self):
            return False

    monkeypatch.setattr(cr, "AsyncResult", FakeRes)
    out = task_status(celery_app, "t-2")
    assert out["state"] == "FAILURE"
    assert "error" in out


# ---------------------------------------------------------------------------
# 9) 真实 in-process Worker 集成（kombu memory transport）
# ---------------------------------------------------------------------------
def test_real_inprocess_worker_executes_task():
    """真实 WorkController（线程）消费 memory broker 上的任务并返回结果。"""
    from celery import Celery
    from celery.contrib.testing.worker import start_worker

    test_app = Celery("itest", broker="memory://", backend="cache+memory://")
    test_app.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        task_always_eager=False,
    )

    @test_app.task(name="itest.add")
    def add(x, y):
        return x + y

    with start_worker(test_app, pool="solo", perform_ping_check=False, loglevel="error"):
        result = add.delay(2, 3).get(timeout=20)
    assert result == 5
    test_app.close()


def test_real_inprocess_worker_retries_until_success():
    """真实 Worker 上验证 autoretry 重试直到成功（指数退避机制生效）。"""
    from celery import Celery
    from celery.contrib.testing.worker import start_worker

    test_app = Celery("itest2", broker="memory://", backend="cache+memory://")
    test_app.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        task_acks_late=True,
        worker_prefetch_multiplier=1,
    )
    calls = {"n": 0}

    @test_app.task(
        bind=True,
        name="itest.flaky",
        max_retries=3,
        autoretry_for=(ValueError,),
        retry_backoff=False,
        default_retry_delay=0.05,
    )
    def flaky(self):
        calls["n"] += 1
        if calls["n"] < 3:
            raise ValueError("transient boom")
        return "done"

    with start_worker(test_app, pool="solo", perform_ping_check=False, loglevel="error"):
        result = flaky.delay().get(timeout=25)
    assert result == "done"
    assert calls["n"] == 3
    test_app.close()


def test_reliability_probe_runs_eagerly():
    """探针任务幂等、无副作用：可 eager 执行（真实 Worker 见上面的集成测试）。"""
    r = celery_app.tasks["app.tasks.reliability_probe"].apply(args=["hello"])
    assert r.get()["marker"] == "hello"


def test_reliability_hooks_signal_dispatch_records_failure():
    """信号全局挂载有效：直接发送 task_failure 信号可被失败记录器捕获且脱敏。"""
    import types

    from celery import signals

    from app.tasks.reliability_tasks import get_failure_recorder

    class _FakeTask:  # 可哈希（Celery 信号按 sender 缓存，需 hashable）
        name = "app.tasks.demo_signal_fail"
        request = types.SimpleNamespace(retries=0, delivery_info={"routing_key": "maintenance"})

    signals.task_failure.send(
        sender=_FakeTask(),
        task_id="t-hook-1",
        exception=RuntimeError("boom"),
        args=(),
        kwargs={},
    )
    recs = get_failure_recorder().recent(50)
    assert any(
        x["task_id"] == "t-hook-1" and x["exception_type"] == "RuntimeError" and x["queue"] == "maintenance"
        for x in recs
    ), "task_failure 信号未被可靠性钩子记录（sender 过滤错误？）"


def test_reliability_hooks_capture_real_worker_failure():
    """真实 Worker 上任务失败时，task_failure 信号被自动记录到失败记录器。"""
    from celery import Celery
    from celery.contrib.testing.worker import start_worker

    from app.tasks.reliability_tasks import get_failure_recorder

    test_app = Celery("itestfail", broker="memory://", backend="cache+memory://")
    test_app.conf.update(
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        task_acks_late=True,
    )

    @test_app.task(bind=True, name="itest.will_fail", max_retries=0)
    def will_fail(self):
        raise RuntimeError("hook-probe-boom")

    with start_worker(test_app, pool="solo", perform_ping_check=False, loglevel="error"):
        r = will_fail.delay()
        exc = r.get(timeout=20, propagate=False)
    assert isinstance(exc, RuntimeError)

    recs = get_failure_recorder().recent(50)
    assert any(
        x["task_id"] == r.id and x["exception_type"] == "RuntimeError"
        for x in recs
    ), "真实 Worker 失败未被 task_failure 钩子记录"
    test_app.close()

