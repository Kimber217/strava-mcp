"""
Strava MCP Server
=================
An MCP server that connects to the Strava API, letting you query your
activities, stats, and performance data through any MCP-compatible client.

Setup:
  1. Go to https://www.strava.com/settings/api and create an app
  2. Get your Client ID and Client Secret
  3. Obtain a refresh token (see README.md)
  4. Set environment variables:
       STRAVA_CLIENT_ID=your_client_id
       STRAVA_CLIENT_SECRET=your_client_secret
       STRAVA_REFRESH_TOKEN=your_refresh_token
  5. Run: python strava_mcp.py
"""

import json
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

import httpx
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

STRAVA_API_BASE = "https://www.strava.com/api/v3"
STRAVA_TOKEN_URL = "https://www.strava.com/oauth/token"
DEFAULT_PER_PAGE = 20
MAX_PER_PAGE = 100

# ---------------------------------------------------------------------------
# Auth / HTTP helpers
# ---------------------------------------------------------------------------

_token_cache: Dict[str, Any] = {}


async def _get_access_token(client: httpx.AsyncClient) -> str:
    """Get a valid access token, refreshing if necessary."""
    now = int(time.time())

    if _token_cache.get("access_token") and _token_cache.get("expires_at", 0) > now + 60:
        return _token_cache["access_token"]

    client_id = os.environ.get("STRAVA_CLIENT_ID", "")
    client_secret = os.environ.get("STRAVA_CLIENT_SECRET", "")
    refresh_token = _token_cache.get("refresh_token") or os.environ.get("STRAVA_REFRESH_TOKEN", "")

    if not all([client_id, client_secret, refresh_token]):
        raise RuntimeError(
            "Missing Strava credentials. Set STRAVA_CLIENT_ID, "
            "STRAVA_CLIENT_SECRET, and STRAVA_REFRESH_TOKEN environment variables."
        )

    resp = await client.post(
        STRAVA_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
    )
    resp.raise_for_status()
    data = resp.json()

    _token_cache["access_token"] = data["access_token"]
    _token_cache["expires_at"] = data["expires_at"]
    _token_cache["refresh_token"] = data.get("refresh_token", refresh_token)

    return data["access_token"]


async def _api_get(client: httpx.AsyncClient, path: str, params: Optional[Dict] = None) -> Any:
    """Make an authenticated GET request to the Strava API."""
    token = await _get_access_token(client)
    resp = await client.get(
        f"{STRAVA_API_BASE}{path}",
        headers={"Authorization": f"Bearer {token}"},
        params=params or {},
    )
    resp.raise_for_status()
    return resp.json()


def _handle_api_error(e: Exception) -> str:
    """Consistent error formatting."""
    if isinstance(e, httpx.HTTPStatusError):
        status = e.response.status_code
        if status == 401:
            return "Error: Authentication failed. Check your Strava credentials and refresh token."
        if status == 403:
            return "Error: Permission denied. Your token may lack the required scope."
        if status == 404:
            return "Error: Resource not found. Check the ID and try again."
        if status == 429:
            return "Error: Strava rate limit hit. Wait a few minutes and retry."
        return f"Error: Strava API returned status {status}."
    if isinstance(e, httpx.TimeoutException):
        return "Error: Request timed out. Try again."
    if isinstance(e, RuntimeError):
        return f"Error: {e}"
    return f"Error: {type(e).__name__}: {e}"


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------


def _meters_to_miles(m: float) -> float:
    return round(m / 1609.344, 2)


def _meters_to_feet(m: float) -> float:
    return round(m * 3.28084, 1)


def _seconds_to_hms(s: int) -> str:
    h, remainder = divmod(s, 3600)
    m, sec = divmod(remainder, 60)
    if h:
        return f"{h}h {m}m {sec}s"
    return f"{m}m {sec}s"


def _format_pace(moving_time_s: int, distance_m: float) -> str:
    """Pace in min/mile."""
    if distance_m == 0:
        return "N/A"
    miles = distance_m / 1609.344
    pace_s = moving_time_s / miles
    mins = int(pace_s // 60)
    secs = int(pace_s % 60)
    return f"{mins}:{secs:02d}/mi"


def _format_activity_summary(a: Dict) -> str:
    """Format a single activity into a readable summary."""
    name = a.get("name", "Untitled")
    sport = a.get("sport_type", a.get("type", "Unknown"))
    date = a.get("start_date_local", "")[:10]
    distance = _meters_to_miles(a.get("distance", 0))
    moving = _seconds_to_hms(a.get("moving_time", 0))
    elev = _meters_to_feet(a.get("total_elevation_gain", 0))
    pace = _format_pace(a.get("moving_time", 0), a.get("distance", 0))

    lines = [
        f"### {name}",
        f"- **Sport**: {sport}",
        f"- **Date**: {date}",
        f"- **Distance**: {distance} mi",
        f"- **Moving time**: {moving}",
        f"- **Elevation gain**: {elev} ft",
    ]

    if a.get("distance", 0) > 0 and sport.lower() in ("run", "trail run", "walk", "hike"):
        lines.append(f"- **Pace**: {pace}")

    if a.get("average_heartrate"):
        lines.append(f"- **Avg HR**: {a['average_heartrate']} bpm")
    if a.get("max_heartrate"):
        lines.append(f"- **Max HR**: {a['max_heartrate']} bpm")
    if a.get("average_watts"):
        lines.append(f"- **Avg power**: {a['average_watts']} W")
    if a.get("suffer_score"):
        lines.append(f"- **Suffer score**: {a['suffer_score']}")

    return "\n".join(lines)


def _format_stats(stats: Dict) -> str:
    """Format athlete stats into readable markdown."""
    sections = []
    for period_key, label in [
        ("recent_run_totals", "Recent Runs (4 weeks)"),
        ("recent_ride_totals", "Recent Rides (4 weeks)"),
        ("ytd_run_totals", "Year-to-Date Runs"),
        ("ytd_ride_totals", "Year-to-Date Rides"),
        ("all_run_totals", "All-Time Runs"),
        ("all_ride_totals", "All-Time Rides"),
    ]:
        data = stats.get(period_key, {})
        count = data.get("count", 0)
        if count == 0:
            continue
        dist = _meters_to_miles(data.get("distance", 0))
        moving = _seconds_to_hms(data.get("moving_time", 0))
        elev = _meters_to_feet(data.get("elevation_gain", 0))
        sections.append(
            f"### {label}\n"
            f"- **Count**: {count}\n"
            f"- **Distance**: {dist} mi\n"
            f"- **Moving time**: {moving}\n"
            f"- **Elevation gain**: {elev} ft"
        )
    return "\n\n".join(sections) if sections else "No stats available."


# ---------------------------------------------------------------------------
# Lifespan — shared HTTP client
# ---------------------------------------------------------------------------


@asynccontextmanager
async def app_lifespan():
    async with httpx.AsyncClient(timeout=30) as client:
        yield {"client": client}


# ---------------------------------------------------------------------------
# MCP Server
# ---------------------------------------------------------------------------

mcp = FastMCP("strava_mcp", lifespan=app_lifespan)


# ---- Input models ----

class ActivitySportType(str, Enum):
    ALL = "all"
    RUN = "Run"
    RIDE = "Ride"
    SWIM = "Swim"
    WALK = "Walk"
    HIKE = "Hike"
    TRAIL_RUN = "TrailRun"
    VIRTUAL_RIDE = "VirtualRide"
    VIRTUAL_RUN = "VirtualRun"
    WEIGHT_TRAINING = "WeightTraining"
    YOGA = "Yoga"


class ListActivitiesInput(BaseModel):
    """Input for listing athlete activities."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    per_page: int = Field(
        default=DEFAULT_PER_PAGE,
        description="Number of activities to return (1-100)",
        ge=1,
        le=MAX_PER_PAGE,
    )
    page: int = Field(default=1, description="Page number for pagination", ge=1)
    after: Optional[str] = Field(
        default=None,
        description="Only activities after this date (YYYY-MM-DD format)",
    )
    before: Optional[str] = Field(
        default=None,
        description="Only activities before this date (YYYY-MM-DD format)",
    )
    sport_type: ActivitySportType = Field(
        default=ActivitySportType.ALL,
        description="Filter by sport type",
    )


class GetActivityInput(BaseModel):
    """Input for getting a single activity."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    activity_id: int = Field(..., description="The Strava activity ID", gt=0)


class GetStreamsInput(BaseModel):
    """Input for getting activity stream data (time-series)."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    activity_id: int = Field(..., description="The Strava activity ID", gt=0)
    stream_types: List[str] = Field(
        default_factory=lambda: ["time", "distance", "heartrate", "altitude"],
        description="Stream types to fetch. Options: time, distance, latlng, altitude, heartrate, cadence, watts, temp, moving, grade_smooth, velocity_smooth",
    )


class SearchActivitiesInput(BaseModel):
    """Input for searching activities by name."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    query: str = Field(..., description="Text to search for in activity names", min_length=1)
    max_results: int = Field(default=10, description="Max results to return", ge=1, le=50)


# ---- Tools ----


@mcp.tool(
    name="strava_get_athlete",
    annotations={
        "title": "Get Athlete Profile",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def strava_get_athlete(ctx=None) -> str:
    """Get the authenticated athlete's profile including name, location, and bio.

    Returns:
        str: Markdown-formatted athlete profile
    """
    try:
        client = ctx.request_context.lifespan_state["client"]
        data = await _api_get(client, "/athlete")
        lines = [
            f"## {data.get('firstname', '')} {data.get('lastname', '')}",
            f"- **Username**: {data.get('username', 'N/A')}",
            f"- **City**: {data.get('city', 'N/A')}, {data.get('state', '')}, {data.get('country', '')}",
            f"- **Bio**: {data.get('bio', 'N/A') or 'N/A'}",
            f"- **Weight**: {data.get('weight', 'N/A')} kg",
            f"- **Follower count**: {data.get('follower_count', 0)}",
            f"- **Friend count**: {data.get('friend_count', 0)}",
        ]
        return "\n".join(lines)
    except Exception as e:
        return _handle_api_error(e)


@mcp.tool(
    name="strava_get_stats",
    annotations={
        "title": "Get Athlete Stats",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def strava_get_stats(ctx=None) -> str:
    """Get the authenticated athlete's lifetime, year-to-date, and recent (4-week) stats
    for running, riding, and swimming.

    Returns:
        str: Markdown-formatted stats summary with distance, time, and elevation
    """
    try:
        client = ctx.request_context.lifespan_state["client"]
        athlete = await _api_get(client, "/athlete")
        athlete_id = athlete["id"]
        stats = await _api_get(client, f"/athletes/{athlete_id}/stats")
        return f"## Stats for {athlete.get('firstname', '')} {athlete.get('lastname', '')}\n\n{_format_stats(stats)}"
    except Exception as e:
        return _handle_api_error(e)


@mcp.tool(
    name="strava_list_activities",
    annotations={
        "title": "List Activities",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def strava_list_activities(params: ListActivitiesInput, ctx=None) -> str:
    """List the athlete's recent activities with distance, time, pace, and heart rate.

    Supports filtering by date range and sport type, with pagination.

    Args:
        params (ListActivitiesInput): Filters including date range, sport type, and pagination.

    Returns:
        str: Markdown-formatted list of activity summaries
    """
    try:
        client = ctx.request_context.lifespan_state["client"]
        api_params: Dict[str, Any] = {
            "per_page": params.per_page,
            "page": params.page,
        }

        if params.after:
            dt = datetime.strptime(params.after, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            api_params["after"] = int(dt.timestamp())
        if params.before:
            dt = datetime.strptime(params.before, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            api_params["before"] = int(dt.timestamp())

        activities = await _api_get(client, "/athlete/activities", api_params)

        if params.sport_type != ActivitySportType.ALL:
            activities = [
                a for a in activities
                if a.get("sport_type") == params.sport_type.value
            ]

        if not activities:
            return "No activities found matching your criteria."

        summaries = [_format_activity_summary(a) for a in activities]
        header = f"## Activities (page {params.page}, showing {len(activities)})\n"
        return header + "\n\n---\n\n".join(summaries)
    except Exception as e:
        return _handle_api_error(e)


@mcp.tool(
    name="strava_get_activity",
    annotations={
        "title": "Get Activity Details",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def strava_get_activity(params: GetActivityInput, ctx=None) -> str:
    """Get detailed information about a specific activity including splits, gear, and description.

    Args:
        params (GetActivityInput): Contains the activity_id to look up.

    Returns:
        str: Markdown-formatted detailed activity view
    """
    try:
        client = ctx.request_context.lifespan_state["client"]
        a = await _api_get(client, f"/activities/{params.activity_id}")

        lines = [_format_activity_summary(a)]

        if a.get("description"):
            lines.append(f"- **Description**: {a['description']}")
        if a.get("gear", {}).get("name"):
            lines.append(f"- **Gear**: {a['gear']['name']}")
        if a.get("calories"):
            lines.append(f"- **Calories**: {a['calories']}")
        if a.get("average_speed"):
            mph = round(a["average_speed"] * 2.23694, 1)
            lines.append(f"- **Avg speed**: {mph} mph")
        if a.get("max_speed"):
            mph = round(a["max_speed"] * 2.23694, 1)
            lines.append(f"- **Max speed**: {mph} mph")

        # Splits (mile splits for runs)
        splits = a.get("splits_standard", [])
        if splits:
            lines.append("\n#### Mile Splits")
            for i, s in enumerate(splits, 1):
                pace = _format_pace(s.get("moving_time", 0), s.get("distance", 0))
                hr = f", {s['average_heartrate']:.0f} bpm" if s.get("average_heartrate") else ""
                lines.append(f"- Mile {i}: {pace}{hr}")

        # Laps
        laps = a.get("laps", [])
        if laps and len(laps) > 1:
            lines.append("\n#### Laps")
            for i, lap in enumerate(laps, 1):
                dist = _meters_to_miles(lap.get("distance", 0))
                t = _seconds_to_hms(lap.get("moving_time", 0))
                lines.append(f"- Lap {i}: {dist} mi in {t}")

        return "\n".join(lines)
    except Exception as e:
        return _handle_api_error(e)


@mcp.tool(
    name="strava_get_activity_streams",
    annotations={
        "title": "Get Activity Streams",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def strava_get_activity_streams(params: GetStreamsInput, ctx=None) -> str:
    """Get time-series stream data for an activity (heart rate, pace, altitude, etc.).

    Returns sampled data points — useful for analyzing effort over time.

    Args:
        params (GetStreamsInput): Contains activity_id and which stream types to fetch.

    Returns:
        str: JSON with stream arrays keyed by type
    """
    try:
        client = ctx.request_context.lifespan_state["client"]
        keys = ",".join(params.stream_types)
        data = await _api_get(
            client,
            f"/activities/{params.activity_id}/streams",
            {"keys": keys, "key_by_type": "true"},
        )

        result = {}
        if isinstance(data, list):
            for stream in data:
                result[stream["type"]] = {
                    "data": stream["data"],
                    "series_type": stream.get("series_type", ""),
                    "original_size": stream.get("original_size", len(stream["data"])),
                }
        elif isinstance(data, dict):
            result = data

        summary = f"## Streams for activity {params.activity_id}\n"
        summary += f"Streams returned: {', '.join(result.keys())}\n"
        for stype, sdata in result.items():
            points = sdata.get("data", sdata) if isinstance(sdata, dict) else sdata
            if isinstance(points, list) and len(points) > 0:
                summary += f"- **{stype}**: {len(points)} data points"
                if all(isinstance(p, (int, float)) for p in points):
                    summary += f" (min={min(points)}, max={max(points)}, avg={sum(points)/len(points):.1f})"
                summary += "\n"

        summary += f"\n```json\n{json.dumps({k: {'sample': (v.get('data', [])[:5] if isinstance(v, dict) else v[:5]), 'total_points': len(v.get('data', v) if isinstance(v, dict) else v)} for k, v in result.items()}, indent=2)}\n```"
        return summary
    except Exception as e:
        return _handle_api_error(e)


@mcp.tool(
    name="strava_search_activities",
    annotations={
        "title": "Search Activities by Name",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def strava_search_activities(params: SearchActivitiesInput, ctx=None) -> str:
    """Search through your activities by name. Fetches recent activities and filters by
    the search query (case-insensitive substring match).

    Args:
        params (SearchActivitiesInput): Contains the search query and max results.

    Returns:
        str: Markdown-formatted matching activities
    """
    try:
        client = ctx.request_context.lifespan_state["client"]
        query_lower = params.query.lower()
        matches = []
        page = 1

        while len(matches) < params.max_results and page <= 10:
            activities = await _api_get(
                client, "/athlete/activities", {"per_page": 100, "page": page}
            )
            if not activities:
                break
            for a in activities:
                if query_lower in (a.get("name", "")).lower():
                    matches.append(a)
                    if len(matches) >= params.max_results:
                        break
            page += 1

        if not matches:
            return f'No activities found matching "{params.query}".'

        summaries = [_format_activity_summary(a) for a in matches]
        return f'## Search results for "{params.query}" ({len(matches)} found)\n\n' + "\n\n---\n\n".join(summaries)
    except Exception as e:
        return _handle_api_error(e)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    mcp.run()
