# Prometheus provider

Reads metrics from the Prometheus of the cluster. Read only. A shared library, not an AppDaemon app.

(`providers/metrics` is the other direction: it offers AppDaemon's own metrics to Prometheus.)

## `PrometheusQueryClient(base_url, timeout_s=10)`

```python
client = PrometheusQueryClient(url)
series = await client.recent_samples('pve_up{id=~"node/.+"}', 900)
series[0].labels    # {"id": "node/pve04", ...}
series[0].samples   # ((1798172173.6, 0.0), (1798172233.6, 0.0)), oldest first
```

`recent_samples` returns every raw sample of the last seconds with the time it was collected at. A normal query for "the value now" returns an old value for up to five minutes after the data has stopped, without saying so.

- No matching series: an empty list.
- No connection, timeout, a status other than 200, a redirect, an incomplete answer (`warnings`) or an unexpected shape: `PrometheusQueryError`. Its text never contains the address.

The app passes the address from an environment variable (`prometheus_url_env: PROMETHEUS_HEALTH_URL`, resolved with `providers.secrets.optional_health_url`). There is no authentication.

## Used by

- `health_checks/checker_apps/proxmox_host_checker`

## Dependencies

- `aiohttp`, `providers.secrets` (`redact_url`)
