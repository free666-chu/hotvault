from __future__ import annotations

import threading

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from . import pipeline, store

TZ_NAME = "Asia/Shanghai"


def validate_cron(cron: str) -> str:
    cron = " ".join((cron or "").split())
    if len(cron.split()) != 5:
        raise ValueError("cron 表达式需要 5 个字段（分 时 日 月 周），例如 0 8 * * *")
    try:
        CronTrigger.from_crontab(cron, timezone=TZ_NAME)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"cron 表达式不合法: {e}") from e
    return cron


class SchedulerManager:
    def __init__(self):
        self.sched = BackgroundScheduler(timezone=TZ_NAME, job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 300})
        self.started = False
        self._lock = threading.RLock()

    def start(self):
        with self._lock:
            self.reload()
            if not self.started:
                self.sched.start()
                self.started = True

    def _run_schedule(self, schedule_id: str):
        schedules = store.load_schedules()
        sch = next((s for s in schedules if s["id"] == schedule_id), None)
        if not sch or not sch.get("enabled"):
            return
        try:
            tid = pipeline.trigger_schedule(sch)
            sch["last_run"] = store.iso()
            sch["last_result"] = f"已触发任务 {tid}" if tid else "未触发（目标为空）"
        except Exception as e:  # noqa: BLE001
            sch["last_run"] = store.iso()
            sch["last_result"] = f"触发失败: {str(e)[:120]}"
        store.save_schedules(schedules)

    def reload(self):
        with self._lock:
            try:
                self.sched.remove_all_jobs()
            except Exception:
                pass
            for s in store.load_schedules():
                if not s.get("enabled"):
                    continue
                try:
                    trig = CronTrigger.from_crontab(s["cron"], timezone=TZ_NAME)
                    self.sched.add_job(self._run_schedule, trig, args=[s["id"]], id=s["id"],
                                       name=s.get("name", s["id"]), replace_existing=True)
                except Exception:
                    continue

    def next_run(self, schedule_id: str) -> str:
        try:
            job = self.sched.get_job(schedule_id)
            if job and job.next_run_time:
                return job.next_run_time.astimezone(store.TZ).isoformat(timespec="seconds")
        except Exception:
            pass
        return ""

    def jobs_snapshot(self) -> list:
        out = []
        for s in store.load_schedules():
            d = dict(s)
            d["next_run"] = self.next_run(s["id"])
            out.append(d)
        return out


manager = SchedulerManager()