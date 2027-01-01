# App Start Checker

Tells which AppDaemon apps have not finished starting, or gave up. Mostly they wait for their files on `/media`.

An app that needs a file there waits for it and then starts by itself (`providers/late_start.py`). Until then it does nothing: the photo frame keeps its picture, the Vestaboard gets no text, the countdown card does not react. Without this checker only the app's own log says so.

| Status | When |
|---|---|
| ok | No app waits, or none for 10 minutes yet |
| warning | At least one app has not finished starting for 10 minutes. The detail names all of them. Mostly `/media` does not answer, and they start by themselves up to about a minute after it does. When `/media` is well, Home Assistant is very slow, for the first requests of an app belong to its start |
| critical | An app gave up, because its saved file or its start had an error that waiting does not cure. The detail names it, and its traceback is in the AppDaemon log. It starts again only with AppDaemon, or after the next lost connection to Home Assistant |

The checker reads a list that `LateStart` keeps in memory, and asks AppDaemon which of these apps were stopped: those are left out. It makes no file call, so it runs while `/media` hangs. It repairs nothing. An app that does not use `LateStart` is not on the list, and an app whose `initialize()` raises is not either.

An app that AppDaemon starts again while it waits counts from its first start. A restart of AppDaemon itself begins at zero.

## Who sees it

A warning is on the health card and in Alertmanager (`AppStartUnhealthy`), and does not go to the phone. A critical goes to the phone after the usual 5 minutes. `alert_for_overrides` of the controller sends the warning without a second wait.

## Configuration

```yaml
app_start_checker:
  module: health_checks.checker_apps.app_start_checker.app_start_checker
  class: AppStartChecker
  checker_id: app_start
  checker_name: App Start
  check_interval_s: 60   # default 60
  warn_after_s: 600      # default 600
```

## Dependencies

- `providers.late_start.not_started`
- `health_check_controller`, by events only

No manual setup. It creates nothing in Home Assistant except its part of `sensor.health_check_status`.
