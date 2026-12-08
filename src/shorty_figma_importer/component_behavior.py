"""Optional component-owned entrypoint planning; never infer event behavior."""
import re

KINDS = {'navigation', 'carousel', 'tabs', 'accordion', 'dialog'}


def plan_behavior(component: str, kind: str, reason: str) -> dict:
    """Record reliable project classification without emitting an empty runtime.

    Executable behavior still requires its own evidenced implementation and
    frontend review. This function neither generates nor approves JavaScript.
    """
    if not re.fullmatch(r'[a-z][a-z0-9]*(?:-[a-z0-9]+)*', component) or kind not in KINDS or not reason.strip():
        raise ValueError('Invalid explicit component behavior classification')
    return {'component': component, 'kind': kind, 'entrypoint': f'components/{component}/{component}.js',
            'status': 'unspecified', 'runtimeEmitted': False, 'reason': reason}
