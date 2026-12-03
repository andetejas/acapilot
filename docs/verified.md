# What has been tried on real Azure

acapilot is developed against an offline demo backend (`--mock`) and used by its maintainer on real Container Apps.
This page says which parts have been seen working on real Azure and which have not, so you know where to be careful.
"Not yet verified" does not mean broken; it means nobody has recorded a check against a real subscription.

| Area | Status | Notes |
| --- | --- | --- |
| App list, filters, environments (Resource Graph) | Used on real subscriptions | |
| Revisions and replicas table | Used on real apps | Failed on apps where Azure sends `initContainers: null`; fixed in 0.1.31 |
| Diagnosis, compare, describe, metrics, logs (live and Log Analytics) | Used on real apps | |
| Restart a revision | Not yet verified | Try on a non-production app first |
| Start / stop an app | Not yet verified | Try on a non-production app first |
| Environment variable edit | Not yet verified | Reads the whole container list, changes one variable, sends it back; refuses when the app changed meanwhile |
| Detectors (Diagnose and solve problems) | Not yet verified | Field names follow the public API; read-only |
| Express app detection | Not yet verified | |
| Jobs, Sandboxes | Not built | |

## Check your own apps (read-only)

```powershell
acapilot doctor --live --shapes shapes.json
acapilot doctor --live --app billing-api    # a specific app
```

`--live` only sends GET requests. It lists the fields Azure sent as `null` and the differences from the demo data. The
`shapes.json` file holds field names and value types only; open it before sharing it. Send it with a bug report and
the demo data can be made to match what real Azure answers.

## Check the write actions (by hand, on a test app)

Use an app in a non-production environment that you can lose. Each step should end with the result shown in the
status bar, and every one appears in `acapilot audit`.

1. **Restart:** open the app, press `R`, confirm; the replica names change and the app returns to Running.
2. **Stop and start:** press `T` to stop, wait until the app shows IDLE, then `T` again to start it.
3. **Environment edit:** in `d`, Env vars tab, add a variable `ACAPILOT_TEST=1`, confirm; a new revision appears. Edit
   it back and confirm again.

Record what you saw (version from `acapilot --version`, date, what worked) in a pull request against this page.
