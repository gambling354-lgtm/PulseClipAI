"""Keep OBS discovery running without replacing a manually reviewed studio."""
def review_hold(protect,manual_review,studio_visible):
    return bool(protect and manual_review and studio_visible)

def can_dispatch(*,worker,active_job,paused,modal,protect,manual_review,studio_visible):
    return not (worker or active_job or paused or modal or review_hold(protect,manual_review,studio_visible))
