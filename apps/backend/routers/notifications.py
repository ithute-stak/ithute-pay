"""External device registration is unavailable without a local device provider."""
from fastapi import APIRouter, Depends
from core.access_control import get_current_active_user

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("/status")
def notification_status(user=Depends(get_current_active_user)):
    return {"enabled": False, "device_registration": False, "in_app": True}
