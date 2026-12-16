"""Last observed executor stage. No time-based completion estimates."""
import time


STAGES = {
    "execute": "主线程执行",
    "backup": "备份与校验",
    "cad_open": "原生 CAD 导入",
    "batch_run": "原生 Batch Mesh",
    "volume_mesh": "原生体网格生成",
    "volume_map": "原生映射网格生成",
    "readback": "回读操作结果",
    "verify_model": "核对模型状态",
}


def mark(state, stage):
    """Publish one immutable snapshot. Only the claiming thread writes it."""
    active = getattr(state, "task_progress", None)
    if isinstance(active, tuple) and len(active) == 3:
        state.task_progress = (active[0], stage, time.time_ns() // 1_000_000)


def observed(state, task_id):
    active = getattr(state, "task_progress", None)
    if isinstance(active, tuple) and len(active) == 3 and active[0] == task_id:
        return {"stage": active[1], "entered_at_ms": active[2]}
    return None


def valid(value):
    return (isinstance(value, dict) and set(value) == {"stage", "entered_at_ms"}
            and isinstance(value["stage"], str) and value["stage"] in STAGES
            and type(value["entered_at_ms"]) is int and 0 < value["entered_at_ms"] < 2**63)
