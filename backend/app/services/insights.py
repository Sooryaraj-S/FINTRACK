from typing import Any


def insight_status() -> dict[str, Any]:
    return {
        "configured": False,
        "provider": None,
        "insights": [],
        "message": "AI insights are not configured. Connect a provider before requesting generated analysis.",
    }
