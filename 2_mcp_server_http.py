from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, EmailStr, field_validator
from config import settings
import httpx
import logging
import re, os
from datetime import datetime

# ---------------- LOGGING ----------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("cal-mcp-http")

# ---------------- CONFIG ----------------
CAL_API_KEY = settings.CAL_API_KEY
CAL_BASE_URL = settings.CAL_BASE_URL
CAL_USERNAME = settings.CAL_USERNAME

# ---------------- MCP SERVER MANIFEST ----------------
mcp = FastMCP(
    name="Cal MCP",
    instructions="MCP server for Cal.com scheduling v1.0.0 — supports listing event types, checking availability, and managing bookings.",
    host="0.0.0.0",
    port=int(os.environ.get("PORT", 9000))
)

# ---------------- EXCEPTIONS ----------------
class CalAPIError(Exception):
    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        self.message = message
        super().__init__(f"Cal.com API error {status_code}: {message}")

# ---------------- VALIDATION MODELS ----------------
DATE_REGEX = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ISO8601_REGEX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

class BookingRequest(BaseModel):
    event_type_id: int
    start_time: str
    name: str
    email: EmailStr

    @field_validator("event_type_id")
    @classmethod
    def validate_event_type_id(cls, v):
        if v <= 0:
            raise ValueError("event_type_id must be a positive integer")
        return v

    @field_validator("start_time")
    @classmethod
    def validate_start_time(cls, v):
        if not ISO8601_REGEX.match(v):
            raise ValueError("start_time must be UTC ISO 8601 format e.g. '2026-04-23T15:00:00Z'")
        return v

    @field_validator("name")
    @classmethod
    def validate_name(cls, v):
        if not v.strip():
            raise ValueError("name cannot be empty")
        return v.strip()

class AvailabilityRequest(BaseModel):
    event_type_id: int
    date: str

    @field_validator("event_type_id")
    @classmethod
    def validate_event_type_id(cls, v):
        if v <= 0:
            raise ValueError("event_type_id must be a positive integer")
        return v

    @field_validator("date")
    @classmethod
    def validate_date(cls, v):
        if not DATE_REGEX.match(v):
            raise ValueError("date must be in YYYY-MM-DD format")
        try:
            datetime.strptime(v, "%Y-%m-%d")
        except ValueError:
            raise ValueError(f"'{v}' is not a valid calendar date")
        return v

class RescheduleRequest(BaseModel):
    booking_uid: str
    new_time: str

    @field_validator("booking_uid")
    @classmethod
    def validate_uid(cls, v):
        if not v.strip():
            raise ValueError("booking_uid cannot be empty")
        return v.strip()

    @field_validator("new_time")
    @classmethod
    def validate_new_time(cls, v):
        if not ISO8601_REGEX.match(v):
            raise ValueError("new_time must be UTC ISO 8601 format e.g. '2026-04-23T15:00:00Z'")
        return v

# ---------------- HELPERS ----------------
async def cal_get(endpoint: str, params: dict = None, api_version: str = "2024-08-13") -> dict:
    url = f"{CAL_BASE_URL}{endpoint}"
    logger.info(f"GET {url} | params={params} | api_version={api_version}")
    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(
                url,
                params=params or {},
                headers={
                    "Authorization": f"Bearer {CAL_API_KEY}",
                    "Content-Type": "application/json",
                    "cal-api-version": api_version
                }
            )
            logger.info(f"Response {response.status_code} from GET {url}")
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error on GET {url}: {e.response.status_code} — {e.response.text}")
        raise CalAPIError(e.response.status_code, e.response.text)
    except httpx.RequestError as e:
        logger.error(f"Request error on GET {url}: {e}")
        raise CalAPIError(0, f"Network error: {str(e)}")

async def cal_post(endpoint: str, data: dict = None, api_version: str = "2024-08-13") -> dict:
    url = f"{CAL_BASE_URL}{endpoint}"
    logger.info(f"POST {url} | data={data} | api_version={api_version}")
    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                url,
                json=data or {},
                headers={
                    "Authorization": f"Bearer {CAL_API_KEY}",
                    "Content-Type": "application/json",
                    "cal-api-version": api_version
                }
            )
            logger.info(f"Response {response.status_code} from POST {url}")
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP error on POST {url}: {e.response.status_code} — {e.response.text}")
        raise CalAPIError(e.response.status_code, e.response.text)
    except httpx.RequestError as e:
        logger.error(f"Request error on POST {url}: {e}")
        raise CalAPIError(0, f"Network error: {str(e)}")

def handle_error(e: Exception, context: str) -> dict:
    """Converts exceptions into structured error dicts returned to Claude."""
    if isinstance(e, CalAPIError):
        logger.error(f"[{context}] CalAPIError {e.status_code}: {e.message}")
        return {"error": True, "status_code": e.status_code, "message": e.message}
    if isinstance(e, ValueError):
        logger.error(f"[{context}] Validation error: {e}")
        return {"error": True, "status_code": 400, "message": str(e)}
    logger.exception(f"[{context}] Unexpected error: {e}")
    return {"error": True, "status_code": 500, "message": "An unexpected error occurred"}

# ---------------- TOOLS ----------------

@mcp.tool(
    name="list_event_types",
    description="List all available Cal.com event types for the configured user."
)
async def list_event_types() -> dict:
    logger.info("Tool called: list_event_types")
    try:
        return await cal_get(
            "/event-types",
            {"username": CAL_USERNAME},
            api_version="2024-06-14"   # ← correct version for this endpoint
        )
    except Exception as e:
        return handle_error(e, "list_event_types")

@mcp.tool(
    name="get_availability",
    description="Get available time slots for a given event type ID and date. date must be YYYY-MM-DD."
)
async def get_availability(event_type_id: int, date: str) -> dict:
    logger.info(f"Tool called: get_availability | event_type_id={event_type_id}, date={date}")
    try:
        req = AvailabilityRequest(event_type_id=event_type_id, date=date)
        return await cal_get(
            "/slots",
            {
                "eventTypeId": req.event_type_id,
                "start": req.date,
                "end": req.date,
                "timeZone": "Asia/Karachi"
            },
            api_version="2024-09-04"
        )
    except Exception as e:
        return handle_error(e, "get_availability")

@mcp.tool(
    name="create_booking",
    description="Create a Cal.com booking. start_time must be UTC ISO 8601 e.g. '2026-04-23T15:00:00Z'."
)
async def create_booking(event_type_id: int, start_time: str, name: str, email: str) -> dict:
    logger.info(f"Tool called: create_booking | event_type_id={event_type_id}, start_time={start_time}, email={email}")
    try:
        req = BookingRequest(event_type_id=event_type_id, start_time=start_time, name=name, email=email)
        return await cal_post(
            "/bookings",
            {
                "eventTypeId": req.event_type_id,
                "start": req.start_time,
                "attendee": {
                    "name": req.name,
                    "email": req.email,
                    "timeZone": "Asia/Karachi"
                }
            }
        )
    except Exception as e:
        return handle_error(e, "create_booking")

@mcp.tool(
    name="cancel_booking",
    description="Cancel an existing Cal.com booking by its UID string."
)
async def cancel_booking(booking_uid: str) -> dict:
    logger.info(f"Tool called: cancel_booking | booking_uid={booking_uid}")
    try:
        if not booking_uid or not booking_uid.strip():
            raise ValueError("booking_uid cannot be empty")
        return await cal_post(
            f"/bookings/{booking_uid.strip()}/cancel",
            data={"cancellationReason": "Cancelled by user"}
        )
    except Exception as e:
        return handle_error(e, "cancel_booking")

@mcp.tool(
    name="list_bookings",
    description="List Cal.com bookings"
)
async def list_bookings() -> dict:
    return await cal_get("/bookings")

@mcp.tool(
    name="reschedule_booking",
    description="Reschedule an existing Cal.com booking. new_time must be UTC ISO 8601 e.g. '2026-04-23T15:00:00Z'."
)
async def reschedule_booking(booking_uid: str, new_time: str) -> dict:
    logger.info(f"Tool called: reschedule_booking | booking_uid={booking_uid}, new_time={new_time}")
    try:
        req = RescheduleRequest(booking_uid=booking_uid, new_time=new_time)
        return await cal_post(
            f"/bookings/{req.booking_uid}/reschedule",
            {
                "start": req.new_time,
                "reschedulingReason": "Rescheduled by user"
            }
        )
    except Exception as e:
        return handle_error(e, "reschedule_booking")

if __name__ == "__main__":
    logger.info("Starting Cal MCP server (streamable HTTP) on port 9000...")
    mcp.run(transport="streamable-http")