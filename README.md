# Strava MCP Server 🏃‍♂️🚴

An MCP server that connects to your Strava account, letting you query your activities, stats, and performance data through any MCP-compatible client (Claude Desktop, Claude Code, etc.).

## What You Can Do

Ask things like:
- "How far did I run this week?"
- "Show me my last 10 rides"
- "What are my all-time stats?"
- "Find all my activities named 'Morning Run'"
- "Get the heart rate data from my last activity"

## Tools Available

| Tool | Description |
|------|-------------|
| `strava_get_athlete` | Get your profile (name, location, bio) |
| `strava_get_stats` | Lifetime, YTD, and recent stats for runs/rides/swims |
| `strava_list_activities` | List activities with filters (date, sport type, pagination) |
| `strava_get_activity` | Detailed view of a single activity (splits, laps, gear) |
| `strava_get_activity_streams` | Time-series data (HR, pace, altitude, power) |
| `strava_search_activities` | Search activities by name |

## Setup

### 1. Create a Strava API App

1. Go to [https://www.strava.com/settings/api](https://www.strava.com/settings/api)
2. Create an application (use `localhost` as the callback domain for now)
3. Note your **Client ID** and **Client Secret**

### 2. Get a Refresh Token

The quickest way:

```bash
# Step 1: Open this URL in your browser (replace YOUR_CLIENT_ID):
# https://www.strava.com/oauth/authorize?client_id=YOUR_CLIENT_ID&redirect_uri=http://localhost&response_type=code&scope=read,activity:read_all,profile:read_all

# Step 2: After authorizing, you'll be redirected to localhost with a ?code= parameter.
# Copy that code.

# Step 3: Exchange the code for tokens:
curl -X POST https://www.strava.com/oauth/token \
  -d client_id=YOUR_CLIENT_ID \
  -d client_secret=YOUR_CLIENT_SECRET \
  -d code=THE_CODE_FROM_STEP_2 \
  -d grant_type=authorization_code

# The response includes your refresh_token. Save it!
```

### 3. Set Environment Variables

```bash
export STRAVA_CLIENT_ID="your_client_id"
export STRAVA_CLIENT_SECRET="your_client_secret"
export STRAVA_REFRESH_TOKEN="your_refresh_token"
```

### 4. Install Dependencies

```bash
pip install -r requirements.txt
```

### 5. Run the Server

```bash
python strava_mcp.py
```

## Connect to Claude Desktop

Add this to your Claude Desktop config (`~/.claude/claude_desktop_config.json` or similar):

```json
{
  "mcpServers": {
    "strava": {
      "command": "python",
      "args": ["/path/to/strava-mcp/strava_mcp.py"],
      "env": {
        "STRAVA_CLIENT_ID": "your_client_id",
        "STRAVA_CLIENT_SECRET": "your_client_secret",
        "STRAVA_REFRESH_TOKEN": "your_refresh_token"
      }
    }
  }
}
```

## Connect to Claude Code

```bash
claude mcp add strava -- python /path/to/strava-mcp/strava_mcp.py
```

Then set the env vars in your shell before running Claude Code.

## Notes

- The server automatically refreshes your access token when it expires
- All distances are shown in miles, elevation in feet
- Strava API rate limits: 100 requests per 15 minutes, 1000 per day
- The search tool pages through your activities on the server side (up to 1000)
