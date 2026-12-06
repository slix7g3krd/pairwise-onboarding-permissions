import pytest
import mobile.onboard as mod

CASES = [
    ("obd_step_stack", (1,)),
    ("obd_theme_color", (1,)),
    ("obd_done_flag", (1,)),
    ("obd_permission_scene", (1,)),
    ("obd_safearea_layout", (1,)),
    ("obd_skip_restore", (1,)),
    ("load_onboard", (1,)),
    ("build_onboard", (1,)),
    ("render_onboard", (1,)),
    ("validate_onboard", (1,)),
    ("metrics_onboard", (1,)),
    ("audit_onboard", (1,)),
    ("fallback_onboard", (1,)),
    ("determinism_onboard", (1,)),
    ("replay_onboard", (1,)),
]

@pytest.mark.parametrize("fn_name,args", CASES)
def test_contract(fn_name, args):
    fn = getattr(mod, fn_name)
    assert fn(*args) is not None
