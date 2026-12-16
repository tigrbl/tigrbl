from tigrbl_containers import WEBM_CLUSTER, webm_checkpoint

assert webm_checkpoint(WEBM_CLUSTER, keyframe=True)
assert not webm_checkpoint(WEBM_CLUSTER, keyframe=False)
