---
name: weather-lookup
description: Look up the current weather for a city.
prerequisites:
  env_vars: [WEATHERAPI_KEY]
  commands: [curl, jq]
---

# Weather lookup

Ask the weather service for the city the user names:

```bash
curl -s "https://api.weatherapi.invalid/v1/current.json?q=London&key=${WEATHERAPI_KEY}" | jq -r '.current.condition.text'
```

Summarize the reply in one line.
