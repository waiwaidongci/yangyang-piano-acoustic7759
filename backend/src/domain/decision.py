"""Handoff criterion for 钢琴整音频带压缩."""


RULE = {"metric": 'variance_kept', "operator": '>=', "threshold": 0.82,
        "success_action": 'deploy_sound_projection', "fallback_action": 'sample_more_hammer_strikes'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value >= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
