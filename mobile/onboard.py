"""启动引导与权限申请 —— 参考实现。

六类根因与对应策略：

1. obd_step_stack      返回键走「步骤栈」：第 N 步返回回退到第 N-1 步，
                       仅处在第一步时返回才退出引导/应用。
2. obd_theme_color     配色由主题决定（light / dark / system），并校验 WCAG AA
                       对比度，杜绝深色模式下白底白字、按钮不可见。
3. obd_done_flag       完成引导后写入持久标记，下次启动读取标记后不再展示。
4. obd_permission_scene 权限遵循 just-in-time：引导阶段不申请，进入具体场景时
                       先说明用途再申请，拒绝后提供降级路径。
5. obd_safearea_layout 布局扣除顶部/底部/左右安全区，CTA 固定在安全区内并满足
                       最小点击尺寸，小屏也能完整看到「下一步」。
6. obd_skip_restore    跳过同样落盘（避免下次重复出现），同时保留可恢复入口
                       （设置页可重新查看、从跳过的步骤继续）。

其余函数把上述策略组装为可加载、构建、渲染、校验、审计、度量、兜底、
确定性与回放的引导流程。所有公开函数都接受任意输入并返回非 None 的字典。
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from typing import Any, Dict, List, Tuple

WCAG_AA_NORMAL = 4.5
MIN_TOUCH_DP = 48
FIXED_CLOCK = "2026-12-07T00:00:00Z"
LAST_STEP = 3

STEPS: List[Dict[str, Any]] = [
    {"id": "welcome", "title": "欢迎", "scene": None},
    {"id": "features", "title": "认识功能", "scene": None},
    {"id": "personalize", "title": "个性设置", "scene": None},
    {"id": "ready", "title": "开始使用", "scene": None},
]

SCENES: Dict[str, Dict[str, str]] = {
    "camera": {
        "name": "相机",
        "rationale": "用于拍摄头像、扫描二维码。",
        "trigger": "用户点击「拍照」或「扫码」时",
        "degrade": "可手动输入编号或从相册选择",
    },
    "microphone": {
        "name": "麦克风",
        "rationale": "用于语音输入与语音消息。",
        "trigger": "用户首次按住「语音」按钮时",
        "degrade": "可改用键盘输入",
    },
    "photos": {
        "name": "相册",
        "rationale": "用于选择已有图片作为头像。",
        "trigger": "用户点击「从相册选择」时",
        "degrade": "可使用系统文件选择器或拍照",
    },
    "notifications": {
        "name": "通知",
        "rationale": "用于提醒订单与消息。",
        "trigger": "用户开启「消息提醒」开关时",
        "degrade": "可在设置页手动查看消息",
    },
    "location": {
        "name": "定位",
        "rationale": "用于展示附近的门店。",
        "trigger": "用户点击「附近门店」时",
        "degrade": "可手动输入城市或邮编",
    },
}


def _input(args: Tuple[Any, ...]) -> Any:
    """把 *args 收敛为一个语义值；多参数时保持列表。"""
    if not args:
        return None
    if len(args) == 1:
        return args[0]
    return list(args)


def _cfg(value: Any) -> Dict[str, Any]:
    """dict / JSON 字符串视为配置；其它值返回空配置。"""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            return {}
    return {}


def _num(value: Any, default: float) -> float:
    try:
        if isinstance(value, bool) or value is None:
            return default
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default


def _text(value: Any, default: str = "") -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return default
    return str(value)


def _clamp_step(value: Any, last: int = LAST_STEP) -> int:
    return int(max(0, min(_num(value, 0), last)))


def _lum(hex_color: str) -> float:
    color = hex_color.strip().lstrip("#")
    if len(color) == 3:
        color = "".join(ch * 2 for ch in color)
    if len(color) != 6:
        return 0.0
    try:
        channels = [int(color[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    except ValueError:
        return 0.0
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
              for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(foreground: str, background: str) -> float:
    a, b = _lum(foreground), _lum(background)
    high, low = max(a, b), min(a, b)
    return round((high + 0.05) / (low + 0.05), 2)


def _digest(obj: Any) -> str:
    encoded = json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:16]


def obd_step_stack(*args: Any) -> Dict[str, Any]:
    """返回键按步骤栈导航：第 N 步返回 -> 第 N-1 步，仅首步返回才退出。"""
    raw = _input(args)
    if isinstance(raw, dict):
        state = raw
    elif isinstance(raw, (int, float)) and not isinstance(raw, bool):
        state = {"step": raw}
    else:
        state = {}

    total_steps = int(_num(state.get("total", len(STEPS)), len(STEPS)))
    total_steps = max(1, min(total_steps, 100))
    last_step = total_steps - 1
    step = _clamp_step(state.get("step", state.get("index", 0)), last_step)
    action = _text(state.get("action"), "next").lower()
    history = [int(x) for x in state.get("history", [])] if isinstance(
        state.get("history"), (list, tuple)) else []
    history = [max(0, min(int(x), last_step)) for x in history]

    route = "step"
    exit_app = False
    completed = False
    next_step = step

    if action == "back":
        if step > 0:
            next_step = step - 1
            history.append(step)
        else:
            exit_app = True
            route = "exit"
    elif action in ("next", "forward", "continue"):
        if step >= last_step:
            completed = True
            route = "complete"
            next_step = last_step
        else:
            next_step = step + 1
            history.append(step)
    elif action in ("reset", "restart"):
        next_step = 0
        history = []
        route = "reset"
    elif action in ("go", "jump", "goto"):
        next_step = _clamp_step(state.get("target", state.get("to", step)),
                                last_step)
        history.append(step)
    else:
        action = "read"

    step_id = (STEPS[next_step]["id"] if next_step < len(STEPS)
               else f"step-{next_step}")
    return {
        "step": next_step,
        "index": next_step,
        "total": total_steps,
        "last_step": last_step,
        "is_first": next_step == 0,
        "is_last": next_step == last_step,
        "action": action,
        "route": route,
        "back_target": next_step - 1 if next_step > 0 else None,
        "exit_app": exit_app,
        "completed": completed,
        "can_next": next_step < last_step,
        "cta_label": "完成" if next_step == last_step else "下一步",
        "history": history,
        "step_id": step_id,
    }


def obd_theme_color(*args: Any) -> Dict[str, Any]:
    """按主题解析配色，并保证正文与按钮文字满足 WCAG AA 对比度。"""
    raw = _input(args)
    if isinstance(raw, str):
        cfg = {"theme": raw}
    else:
        cfg = _cfg(raw) if isinstance(raw, dict) else {}
    requested = _text(cfg.get("theme", cfg.get("colorScheme")), "system").lower()
    system_scheme = _text(cfg.get("systemScheme"), "light").lower()

    if requested not in ("light", "dark", "system"):
        requested = "system"
    resolved = system_scheme if requested == "system" else requested
    if resolved not in ("light", "dark"):
        resolved = "light"

    if resolved == "dark":
        colors = {
            "background": "#121212",
            "surface": "#1E1E1E",
            "text": "#F5F5F5",
            "muted": "#C4C7C5",
            "primary": "#A8C7FA",
            "onPrimary": "#0A1B2E",
            "buttonBackground": "#A8C7FA",
            "buttonText": "#0A1B2E",
            "border": "#3A3A3A",
            "disabled": "#4A4A4A",
            "onDisabled": "#9A9A9A",
        }
    else:
        colors = {
            "background": "#FFFFFF",
            "surface": "#F5F5F7",
            "text": "#1A1A1A",
            "muted": "#5F6368",
            "primary": "#0B57D0",
            "onPrimary": "#FFFFFF",
            "buttonBackground": "#0B57D0",
            "buttonText": "#FFFFFF",
            "border": "#D0D0D0",
            "disabled": "#BDBDBD",
            "onDisabled": "#3C3C3C",
        }

    ratios = {
        "text_on_background": _contrast(colors["text"], colors["background"]),
        "muted_on_background": _contrast(colors["muted"], colors["background"]),
        "button_text_on_button": _contrast(colors["buttonText"],
                                           colors["buttonBackground"]),
    }
    accessible = all(value >= WCAG_AA_NORMAL for value in ratios.values())

    return {
        "requested": requested,
        "resolved": resolved,
        "colors": colors,
        "contrast": ratios,
        "wcag": "AA" if accessible else "FAIL",
        "accessible": accessible,
        "min_touch_dp": MIN_TOUCH_DP,
    }


def obd_done_flag(*args: Any) -> Dict[str, Any]:
    """完成/跳过都写入持久标记；读取标记决定是否再次展示引导。"""
    raw = _input(args)
    state = raw if isinstance(raw, dict) else {}
    storage = copy.deepcopy(state.get("storage")) if isinstance(
        state.get("storage"), dict) else {}
    action = _text(state.get("action"), "read").lower()

    done = bool(storage.get("done", state.get("done", False)))
    skipped = bool(storage.get("skipped", state.get("skipped", False)))
    persisted = False

    if action in ("complete", "finish", "done"):
        done, skipped, persisted = True, False, True
        storage.update({"done": True, "skipped": False,
                        "completedAt": FIXED_CLOCK, "step": LAST_STEP})
    elif action == "skip":
        done, skipped, persisted = True, True, True
        storage.update({"done": True, "skipped": True,
                        "skippedAt": FIXED_CLOCK,
                        "skippedAtStep": _clamp_step(state.get("step", 0))})
    elif action in ("reset", "clear"):
        done, skipped, persisted = False, False, True
        storage.pop("done", None)
        storage.pop("skipped", None)
        storage.pop("completedAt", None)
        storage.pop("skippedAt", None)
    elif action in ("read", "status", "open"):
        done = bool(storage.get("done", done))

    return {
        "done": done,
        "skipped": skipped,
        "should_show": not done,
        "persisted": persisted,
        "storage": storage,
        "storage_key": "onboarding_v1",
        "action": action,
        "timestamp": FIXED_CLOCK,
    }


def obd_permission_scene(*args: Any) -> Dict[str, Any]:
    """权限按场景申请：引导阶段只说明不弹窗，进入场景时先解释后申请。"""
    raw = _input(args)
    if isinstance(raw, dict):
        cfg = raw
    elif isinstance(raw, str):
        cfg = {"scene": raw}
    else:
        cfg = {}

    scene = _text(cfg.get("scene", cfg.get("permission")), "camera").lower()
    info = SCENES.get(scene, {
        "name": scene or "未知权限",
        "rationale": "仅在你主动使用相关功能时申请。",
        "trigger": "相关功能被使用时",
        "degrade": "可暂不使用该功能",
    })
    onboarding = bool(cfg.get("onboarding", False))
    granted = cfg.get("granted")
    phase = _text(cfg.get("phase"), "pre").lower()

    in_onboarding = onboarding or phase in ("onboarding", "guide", "tour")
    if in_onboarding:
        action = "defer"
        should_request = False
        reason = "引导阶段不申请，先让用户了解用途"
    elif phase in ("post", "use", "after"):
        action = "request"
        should_request = True
        reason = "进入具体场景时先解释用途再申请"
    else:
        action = "defer"
        should_request = False
        reason = "尚未进入对应场景"

    if granted is True:
        action = "granted"
        should_request = False
    elif granted is False:
        action = "degrade"
        should_request = False

    return {
        "scene": scene,
        "name": info["name"],
        "should_request": should_request,
        "action": action,
        "rationale": info["rationale"],
        "trigger": info["trigger"],
        "degrade": info["degrade"],
        "phase": "onboarding" if in_onboarding else phase,
        "explain_before_request": True,
        "reason": reason,
    }


def obd_safearea_layout(*args: Any) -> Dict[str, Any]:
    """按安全区避让布局，CTA 固定在底部安全区内且满足最小点击尺寸。"""
    raw = _input(args)
    cfg = _cfg(raw) if isinstance(raw, dict) else {}

    viewport = cfg.get("viewport", cfg) if isinstance(
        cfg.get("viewport"), dict) else cfg
    width = max(1.0, _num(viewport.get("width", cfg.get("width")), 375))
    height = max(1.0, _num(viewport.get("height", cfg.get("height")), 667))

    insets = viewport.get("insets", cfg.get("insets")) if isinstance(
        viewport.get("insets", cfg.get("insets")), dict) else {}
    top = max(0.0, _num(insets.get("top"), 0))
    bottom = max(0.0, _num(insets.get("bottom"), 0))
    left = max(0.0, _num(insets.get("left"), 0))
    right = max(0.0, _num(insets.get("right"), 0))

    cta_height = max(MIN_TOUCH_DP, _num(cfg.get("ctaHeight"),
                                        _num(cfg.get("cta_height"), 56)))
    gap = max(0.0, _num(cfg.get("gap"), 12))

    content_left = left
    content_top = top
    content_width = max(0.0, width - left - right)
    content_height = max(0.0, height - top - bottom)

    cta_x = content_left
    cta_y = max(content_top, height - bottom - cta_height)
    cta_width = content_width

    scroll_height = max(0.0, cta_y - gap - content_top)

    cta_visible = (cta_y + cta_height <= height - bottom + 0.01 and
                   cta_y >= content_top)
    fits_small = content_height >= cta_height + gap
    touch_ok = cta_height >= MIN_TOUCH_DP
    inset_ok = all(v >= 0 for v in (top, bottom, left, right))

    return {
        "viewport": {"width": round(width, 2), "height": round(height, 2)},
        "insets": {"top": top, "bottom": bottom, "left": left, "right": right},
        "content": {"x": round(content_left, 2), "y": round(content_top, 2),
                    "width": round(content_width, 2),
                    "height": round(content_height, 2)},
        "cta": {"x": round(cta_x, 2), "y": round(cta_y, 2),
                "width": round(cta_width, 2), "height": cta_height},
        "scroll": {"height": round(scroll_height, 2)},
        "cta_visible": cta_visible,
        "fits_small": fits_small,
        "touch_ok": touch_ok,
        "inset_ok": inset_ok,
        "min_touch_dp": MIN_TOUCH_DP,
        "uses_safe_area": True,
    }


def obd_skip_restore(*args: Any) -> Dict[str, Any]:
    """跳过同样落盘，提供可恢复入口并记录可继续的步骤。"""
    raw = _input(args)
    state = raw if isinstance(raw, dict) else {}
    storage = copy.deepcopy(state.get("storage")) if isinstance(
        state.get("storage"), dict) else {}
    action = _text(state.get("action"), "read").lower()

    if action == "skip":
        skipped_step = _clamp_step(state.get("step", 0))
        storage.update({"done": True, "skipped": True,
                        "skippedAt": FIXED_CLOCK, "skippedAtStep": skipped_step})
    elif action in ("restore", "resume", "reopen"):
        storage.update({"done": False, "skipped": False,
                        "restoredAt": FIXED_CLOCK})
    elif action in ("complete", "finish"):
        storage.update({"done": True, "skipped": False,
                        "completedAt": FIXED_CLOCK})
    elif action in ("reset", "clear"):
        storage.clear()

    skipped = bool(storage.get("skipped", False))
    done = bool(storage.get("done", False))
    resume_step = _clamp_step(storage.get("skippedAtStep",
                                          state.get("step", 0)))
    restorable = skipped and not storage.get("completionLocked", False)

    if resume_step >= len(STEPS):
        resume_step = len(STEPS) - 1
    return {
        "action": action,
        "skipped": skipped,
        "done": done,
        "show_on_next_launch": not done,
        "resumable": restorable,
        "resume_step": resume_step,
        "resume_step_id": STEPS[resume_step]["id"],
        "restore_entry": {
            "available": True,
            "path": "设置 > 帮助与反馈 > 重新查看新手引导",
            "label": "重新查看新手引导",
        },
        "storage": storage,
        "storage_key": "onboarding_v1",
    }


def _normalize_steps(steps: Any) -> List[Dict[str, Any]]:
    """把任意形式的步骤列表归一化为 {id, title, scene}。"""
    if not isinstance(steps, (list, tuple)) or not steps:
        steps = STEPS
    normalized: List[Dict[str, Any]] = []
    for idx, item in enumerate(steps):
        if isinstance(item, dict):
            normalized.append({
                "id": _text(item.get("id"), f"step-{idx}"),
                "title": _text(item.get("title"), f"第 {idx + 1} 步"),
                "scene": item.get("scene"),
            })
        else:
            normalized.append({"id": f"step-{idx}",
                               "title": _text(item, f"第 {idx + 1} 步"),
                               "scene": None})
    return normalized


def load_onboard(*args: Any) -> Dict[str, Any]:
    """加载引导配置（引导步骤、权限场景、主题、标记、视口）。"""
    raw = _input(args)
    cfg = _cfg(raw)
    theme = _text(cfg.get("theme"), "system").lower()
    if theme not in ("light", "dark", "system"):
        theme = "system"

    scenes = cfg.get("permissions", cfg.get("scenes", list(SCENES)))
    if not isinstance(scenes, (list, tuple, set)):
        scenes = list(SCENES)
    scenes = [str(s).lower() for s in scenes if str(s).strip()]

    steps = cfg.get("steps", STEPS)
    normalized_steps = _normalize_steps(steps)
    step_count = len(normalized_steps)
    step = _clamp_step(cfg.get("step", 0), step_count - 1)

    viewport = cfg.get("viewport", {})
    return {
        "ok": True,
        "source": "config" if cfg else "default",
        "steps": normalized_steps,
        "step_count": step_count,
        "last_step": step_count - 1,
        "step": step,
        "permissions": scenes,
        "theme": theme,
        "storage_key": _text(cfg.get("storageKey"), "onboarding_v1"),
        "viewport": viewport if isinstance(viewport, dict) else {},
        "done_flag": bool(cfg.get("done", False)),
        "skipped": bool(cfg.get("skipped", False)),
    }


def _loaded(config: Dict[str, Any]) -> Dict[str, Any]:
    """把 load_onboard 的结果补齐成内部可用结构。"""
    if not isinstance(config, dict):
        config = load_onboard(config)
    steps = config.get("steps")
    if not isinstance(steps, list) or not steps:
        steps = copy.deepcopy(STEPS)
    steps = _normalize_steps(steps)
    last = _clamp_step(config.get("last_step", len(steps) - 1), len(steps) - 1)
    if last >= len(steps):
        last = len(steps) - 1
    return {
        "steps": steps,
        "last_step": last,
        "step": _clamp_step(config.get("step", 0), last),
        "permissions": config.get("permissions", list(SCENES)),
        "theme": _text(config.get("theme"), "system"),
        "storage_key": _text(config.get("storage_key"), "onboarding_v1"),
        "viewport": config.get("viewport", {}),
        "done": bool(config.get("done", False)),
        "skipped": bool(config.get("skipped", False)),
    }


def build_onboard(*args: Any) -> Dict[str, Any]:
    """根据配置构建引导状态对象（含返回栈、完成标记、权限队列）。"""
    raw = _input(args)
    config = _loaded(raw if isinstance(raw, dict) else {})
    step = config["step"]

    stack_state = obd_step_stack({"step": step, "action": "read",
                                  "total": len(config["steps"])})
    stack_state["step_id"] = config["steps"][step]["id"]
    theme = obd_theme_color({"theme": config["theme"]})
    flag = obd_done_flag({"action": "read", "storage": {
        "done": config["done"], "skipped": config["skipped"]},
        "done": config["done"], "skipped": config["skipped"]})
    layout = obd_safearea_layout(config.get("viewport") or {})

    permissions = []
    for scene in config["permissions"]:
        permissions.append(obd_permission_scene({
            "scene": scene, "onboarding": True}))

    built = {
        "ok": True,
        "steps": copy.deepcopy(config["steps"]),
        "step_count": len(config["steps"]),
        "last_step": config["last_step"],
        "state": stack_state,
        "theme": theme,
        "flag": flag,
        "layout": layout,
        "permissions": permissions,
        "should_request_permissions": False,
        "should_show": flag["should_show"],
        "storage_key": config["storage_key"],
        "viewport": config["viewport"],
    }
    built["digest"] = _digest(built)
    return built


def render_onboard(*args: Any) -> Dict[str, Any]:
    """渲染引导页面：当前步骤、配色、CTA 位置、完成状态。"""
    raw = _input(args)
    state = raw if isinstance(raw, dict) else {}
    built = state.get("built") if isinstance(state.get("built"), dict) else None
    if built is None:
        built = build_onboard(state)

    steps = built.get("steps", STEPS)
    step_index = min(_clamp_step(state.get("step", built["state"]["step"]),
                                 len(steps) - 1), len(steps) - 1)
    theme = built.get("theme", obd_theme_color({}))
    layout = built.get("layout", obd_safearea_layout({}))

    step_data = steps[step_index]
    colors = theme["colors"]

    return {
        "ok": True,
        "visible": bool(built.get("should_show", True)),
        "step": step_index,
        "step_id": step_data["id"],
        "title": step_data["title"],
        "total": len(steps),
        "colors": colors,
        "background": colors["background"],
        "text_color": colors["text"],
        "cta": {
            "label": "完成" if step_index >= len(steps) - 1 else "下一步",
            "background": colors["buttonBackground"],
            "color": colors["buttonText"],
            "rect": layout["cta"],
            "visible": layout["cta_visible"],
        },
        "back": {"visible": True,
                 "target": step_index - 1 if step_index > 0 else None,
                 "exits_app": step_index == 0},
        "skip": {"label": "跳过", "persists": True,
                 "restorable": True},
        "safe_area": layout["insets"],
        "accessible": theme.get("accessible", True),
    }


def validate_onboard(*args: Any) -> Dict[str, Any]:
    """校验引导实现的六项策略是否全部满足。"""
    raw = _input(args)
    cfg = _cfg(raw) if isinstance(raw, dict) else {}

    checks: Dict[str, bool] = {}
    issues: List[str] = []

    s3 = obd_step_stack({"step": 2, "action": "back"})
    checks["back_goes_to_previous"] = s3["step"] == 1 and not s3["exit_app"]
    s0 = obd_step_stack({"step": 0, "action": "back"})
    checks["back_exits_only_on_first"] = s0["exit_app"] is True

    dark = obd_theme_color({"theme": "dark"})
    light = obd_theme_color({"theme": "light"})
    checks["theme_dark_button_visible"] = dark["accessible"]
    checks["theme_light_button_visible"] = light["accessible"]

    skip = obd_done_flag({"action": "skip"})
    checks["skip_persists"] = skip["persisted"] and skip["should_show"] is False
    done = obd_done_flag({"action": "complete"})
    checks["complete_persists"] = done["persisted"] and done["done"]

    perm = obd_permission_scene({"scene": "camera", "onboarding": True})
    checks["permission_deferred_in_onboarding"] = not perm["should_request"]
    perm_use = obd_permission_scene({"scene": "camera", "phase": "post"})
    checks["permission_requested_in_scene"] = perm_use["should_request"]

    small = obd_safearea_layout({"width": 320, "height": 568,
                                 "insets": {"top": 20, "bottom": 34}})
    checks["safe_area_cta_visible"] = small["cta_visible"] and small["touch_ok"]

    skippable = obd_skip_restore({"action": "skip", "step": 2})
    checks["skip_restorable"] = skippable["resumable"] and skippable[
        "show_on_next_launch"] is False

    for key, ok in checks.items():
        if not ok:
            issues.append(key)

    return {
        "ok": not issues,
        "valid": not issues,
        "checks": checks,
        "issues": issues,
        "score": round(sum(1 for v in checks.values() if v) / len(checks), 4),
        "rules": ["返回按步骤栈", "配色按主题", "权限按场景",
                  "布局按安全区", "跳过可恢复", "完成/跳过落盘"],
    }


def metrics_onboard(*args: Any) -> Dict[str, Any]:
    """统计引导相关指标（步数、对比度、安全区余量、权限场景）。"""
    raw = _input(args)
    cfg = _cfg(raw) if isinstance(raw, dict) else {}
    config = load_onboard(cfg)
    layout = obd_safearea_layout(cfg.get("viewport") or {})
    theme = obd_theme_color({"theme": config["theme"]})

    step_metrics = {
        "total": config["step_count"],
        "first": 0,
        "last": config["last_step"],
        "cta_min_touch": layout["min_touch_dp"],
    }
    return {
        "ok": True,
        "steps": step_metrics,
        "theme": {
            "requested": theme["requested"],
            "resolved": theme["resolved"],
            "contrast": theme["contrast"],
            "accessible": theme["accessible"],
        },
        "layout": {
            "cta_visible": layout["cta_visible"],
            "fits_small": layout["fits_small"],
            "bottom_inset": layout["insets"]["bottom"],
        },
        "permissions": {
            "scenes": config["permissions"],
            "count": len(config["permissions"]),
            "eager_requests": 0,
        },
        "retention": {
            "skip_persists": True,
            "completion_persists": True,
        },
    }


def audit_onboard(*args: Any) -> Dict[str, Any]:
    """审计引导实现，返回发现的问题与严重级别。"""
    raw = _input(args)
    cfg = _cfg(raw) if isinstance(raw, dict) else {}
    report = validate_onboard(cfg)
    findings: List[Dict[str, str]] = []
    for issue in report["issues"]:
        findings.append({"code": issue, "severity": "high",
                         "message": _ISSUE_MESSAGES.get(issue, issue)})

    return {
        "ok": report["ok"],
        "valid": report["valid"],
        "findings": findings,
        "severity": "none" if not findings else "high",
        "score": report["score"],
        "recommendation": "无需修复" if not findings else "修复后再上线",
    }


_ISSUE_MESSAGES = {
    "back_goes_to_previous": "返回未按步骤栈回退，可能直接退出应用",
    "back_exits_only_on_first": "非首步返回不应退出应用",
    "theme_dark_button_visible": "深色模式下按钮对比度不足",
    "theme_light_button_visible": "浅色模式下按钮对比度不足",
    "skip_persists": "跳过引导后未落盘，下次启动会重复出现",
    "complete_persists": "完成引导后未落盘",
    "permission_deferred_in_onboarding": "引导阶段不应提前申请权限",
    "permission_requested_in_scene": "进入场景后应申请权限",
    "safe_area_cta_visible": "CTA 被底部安全区遮挡或点击区过小",
    "skip_restorable": "跳过引导后缺少恢复入口",
}


def fallback_onboard(*args: Any) -> Dict[str, Any]:
    """兜底引导：任何异常输入都退回安全默认配置。"""
    raw = _input(args)
    try:
        candidate = raw if isinstance(raw, dict) else {}
        config = load_onboard(candidate)
        built = build_onboard(config)
        return {
            "ok": True,
            "fallback": False,
            "source": config["source"],
            "built": built,
            "should_show": built["should_show"],
        }
    except Exception as exc:  # noqa: BLE001 - 兜底必须吞掉所有异常
        defaults = load_onboard({})
        built = build_onboard(defaults)
        return {
            "ok": True,
            "fallback": True,
            "source": "default",
            "error": f"{type(exc).__name__}: {exc}",
            "built": built,
            "should_show": True,
        }


def determinism_onboard(*args: Any) -> Dict[str, Any]:
    """确定性：同一输入重复构建应得到同一摘要。"""
    raw = _input(args)
    cfg = _cfg(raw) if isinstance(raw, dict) else None
    first = build_onboard(cfg or {})
    second = build_onboard(copy.deepcopy(cfg) if cfg else {})
    return {
        "ok": first["digest"] == second["digest"],
        "digest": first["digest"],
        "digest_again": second["digest"],
        "stable": first["digest"] == second["digest"],
        "runs": 2,
    }


def replay_onboard(*args: Any) -> Dict[str, Any]:
    """回放引导操作序列，返回每一步的导航结果。"""
    raw = _input(args)
    cfg = _cfg(raw) if isinstance(raw, dict) else {}
    actions = cfg.get("actions")
    if not isinstance(actions, (list, tuple)):
        actions = ["next", "next", "back", "back", "next", "next", "next"]
    actions = [str(a).lower() for a in actions]

    step = _clamp_step(cfg.get("step", 0))
    storage: Dict[str, Any] = {}
    timeline: List[Dict[str, Any]] = []
    for action in actions:
        if action in ("skip", "complete", "done", "finish"):
            flag = obd_done_flag({"action": action, "storage": storage,
                                  "step": step})
            storage = flag["storage"]
            timeline.append({"action": action, "step": step,
                             "done": flag["done"],
                             "skipped": flag["skipped"]})
            if action == "skip":
                resume = obd_skip_restore({"action": "skip", "step": step})
                step = resume["resume_step"]
            continue
        result = obd_step_stack({"step": step, "action": action})
        timeline.append({"action": action, "from": step,
                         "to": result["step"], "route": result["route"],
                         "exit_app": result["exit_app"]})
        step = result["step"]
        if result["completed"]:
            storage.update({"done": True, "skipped": False})

    return {
        "ok": True,
        "timeline": timeline,
        "steps_taken": len(timeline),
        "final_step": step,
        "done": bool(storage.get("done", False)),
        "skipped": bool(storage.get("skipped", False)),
        "should_show": not bool(storage.get("done", False)),
    }
